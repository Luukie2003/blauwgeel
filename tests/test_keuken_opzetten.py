"""De keuken opzetten en opnieuw beginnen (2.30.0, keuken_opzetten.py): de geschiedenis weg, de producten blijven."""

import backup
import pytest
from conftest import stel_csrf_token_in as _csrf
from test_keuken_module import _keuken, _voorraad
from test_secties_rechten import _login, _maak_vrijwilliger

import keuken_opzetten
from derving import DERVING_REDENEN
from gegevenscontrole import controleer
from keukenbeheer import boek_keuken_in, keuken_in_gebruik, muteer_keuken, verwerk_keuken_telling


@pytest.fixture(autouse=True)
def zonder_echte_backup(monkeypatch):
    """Geen kopie van de database op deze computer; onthoudt wel of er een gemaakt zou zijn."""
    gemaakt = []
    monkeypatch.setattr(backup, "maak_backup_met_naam", lambda naam: gemaakt.append(naam) or naam)
    return gemaakt


def _gewoon(db, naam="Cola Proef", voorraad=10):
    pid = db.execute(
        "INSERT INTO producten (naam, categorie, eenheid, voorraad, verkoopprijs, actief) VALUES (?, 'Fris', 'Fles', ?, 2, 1)",
        (naam, voorraad),
    ).lastrowid
    db.commit()
    return pid


def _oude_telling(db, regels):
    tid = db.execute("INSERT INTO tellingen (datum, naam) VALUES ('2026-09-30 12:00', 'Test')").lastrowid
    for pid, verkocht in regels:
        db.execute(
            """INSERT INTO telling_regels (telling_id, product_id, voorraad_voor, geteld_aantal, verkocht, verkoopprijs)
               VALUES (?, ?, ?, 0, ?, 2)""", (tid, pid, verkocht, verkocht))
    db.commit()
    return tid


def _vol(db):
    """Een keuken met van alles: geteld, ingeboekt, weggegooid, op de boodschappenlijst en in oude tellingen."""
    frikandel, patat, cola = _keuken(db), _keuken(db, "Patat Proef", 0), _gewoon(db)
    db.execute("INSERT INTO frituurvet_vervangingen (datum, naam) VALUES ('2026-12-14 17:06', 'Test')")
    db.execute("INSERT INTO boodschappen (tekst, aangemaakt_op) VALUES ('Pleisters', '2026-10-31 16:32')")
    db.execute("INSERT INTO mutaties (product_id, type, aantal, datum) VALUES (?, 'in', 10, '2026-10-01 10:00')", (cola,))
    _oude_telling(db, [(frikandel, 0), (patat, 0), (cola, 5)])
    _oude_telling(db, [(frikandel, 3), (cola, 0)])
    boek_keuken_in(db, {frikandel: {"product": 1}}, "Kok", "2026-10-10 10:00")
    muteer_keuken(db, frikandel, "derving", 2, "Kok", reden=next(iter(DERVING_REDENEN)))
    verwerk_keuken_telling(db, {frikandel: 10, patat: 0}, "Kok", "2026-10-11 20:00")
    return frikandel, patat, cola


def _aantal(db, sql, *waarden):
    return db.execute(sql, waarden).fetchone()[0]


def test_opnieuw_beginnen_haalt_alleen_de_geschiedenis_van_de_keuken_weg(db):
    frikandel, patat, cola = _vol(db)
    voor = dict(db.execute("SELECT * FROM producten WHERE id = ?", (frikandel,)).fetchone())

    weg = keuken_opzetten.begin_opnieuw(db)

    assert weg["tellingen"] == 1 and weg["boekingen"] >= 3 and weg["boodschappen"] >= 1
    assert (weg["oude_regels"], weg["oude_tellingen"], weg["blijft_regels"]) == (2, 1, 1)
    assert [(v["naam"], v["voorraad"]) for v in weg["voorraad"]] == [("Frikandel Proef", 10)]
    assert not keuken_in_gebruik(db)
    assert _aantal(db, "SELECT COUNT(*) FROM keuken_telling_regels") == 0
    assert _aantal(db, "SELECT COUNT(*) FROM mutaties WHERE product_id IN (?, ?)", frikandel, patat) == 0
    # Het product blijft, met alles wat erbij hoort; alleen de voorraad is 0.
    na = dict(db.execute("SELECT * FROM producten WHERE id = ?", (frikandel,)).fetchone())
    assert na == dict(voor, voorraad=0)
    # Wat niet van de keuken is, verandert niet; het frituurvet ook niet.
    assert _voorraad(db, cola) == 10 and _aantal(db, "SELECT COUNT(*) FROM mutaties WHERE product_id = ?", cola) == 1
    assert _aantal(db, "SELECT COUNT(*) FROM telling_regels WHERE product_id = ?", cola) == 2
    assert _aantal(db, "SELECT COUNT(*) FROM boodschappen WHERE tekst = 'Pleisters'") == 1
    assert _aantal(db, "SELECT COUNT(*) FROM frituurvet_vervangingen") == 1
    # Waar in een oude telling van de kantine wel iets verkocht is, blijft staan: de omzet van toen blijft gelijk.
    assert [r[0] for r in db.execute("SELECT verkocht FROM telling_regels WHERE product_id = ?", (frikandel,))] == [3]
    assert keuken_opzetten.wat_gaat_weg(db)["iets"] is False


def test_de_knop_staat_bij_instellingen_met_wat_er_weggaat(ingelogde_client, db, zonder_echte_backup):
    frikandel, _patat, _cola = _vol(db)
    tekst = ingelogde_client.get("/keuken/instellingen").data.decode()
    assert "Keuken opnieuw beginnen" in tekst and "1 keukentelling, met de omzet ervan" in tekst
    assert "10 stuks Frikandel Proef" in tekst and "2 regels met keukenproducten in 1 oude telling" in tekst

    antwoord = ingelogde_client.post("/keuken/opnieuw-beginnen", data={"csrf_token": _csrf(ingelogde_client)}, follow_redirects=True)

    tekst = antwoord.data.decode()
    assert "De geschiedenis van de keuken is weg" in tekst and "De keuken is nog niet opgezet" in tekst
    assert len(zonder_echte_backup) == 1 and zonder_echte_backup[0].startswith("voorraad-voor-keuken-")
    assert _voorraad(db, frikandel) == 0
    regel = db.execute("SELECT * FROM logboek WHERE endpoint = 'keuken_opnieuw_beginnen'").fetchone()
    assert "1 keukentellingen" in regel["omschrijving"] and zonder_echte_backup[0] in regel["omschrijving"]
    # Nog een keer: er is niets meer, dus ook geen tweede back-up.
    ingelogde_client.post("/keuken/opnieuw-beginnen", data={"csrf_token": _csrf(ingelogde_client)})
    assert len(zonder_echte_backup) == 1
    assert "geen geschiedenis van de keuken meer" in ingelogde_client.get("/keuken/instellingen").data.decode()


def test_zonder_backup_gebeurt_er_niets(ingelogde_client, db, monkeypatch):
    frikandel, _patat, _cola = _vol(db)

    def mislukt(naam):
        raise OSError("schijf vol")

    monkeypatch.setattr(backup, "maak_backup_met_naam", mislukt)
    tekst = ingelogde_client.post("/keuken/opnieuw-beginnen", data={"csrf_token": _csrf(ingelogde_client)},
                                  follow_redirects=True).data.decode()
    assert "er is niets weggehaald" in tekst
    assert _voorraad(db, frikandel) == 10 and keuken_in_gebruik(db)


def test_de_naam_van_de_kopie_is_terug_te_zetten():
    from routes.instellingen import BACKUP_BESTANDSNAAM

    assert BACKUP_BESTANDSNAAM.match("voorraad-voor-keuken-20261216-203000.db")
    assert BACKUP_BESTANDSNAAM.match("voorraad-voor-herstel-20261216-203000.db")
    assert not BACKUP_BESTANDSNAAM.match("voorraad-voor-iets-20261216-203000.db")


def test_een_vrijwilliger_mag_niet_opnieuw_beginnen_of_opzetten(client, db):
    frikandel, _patat, _cola = _vol(db)
    _maak_vrijwilliger(db, "kok", "keuken")
    _login(client, "kok")
    assert "Keuken opnieuw beginnen" not in client.get("/keuken/instellingen").data.decode()
    client.post("/keuken/opnieuw-beginnen", data={"csrf_token": _csrf(client)})
    assert _voorraad(db, frikandel) == 10
    assert client.get("/keuken/opzetten").status_code == 302


def test_gegevenscontrole_en_kerncijfers_wachten_tot_de_keuken_is_opgezet(ingelogde_client, db):
    pid = _keuken(db, inkoop=0, factor=1)
    db.execute("UPDATE producten SET min_voorraad = 0 WHERE id = ?", (pid,))
    db.commit()

    def namen(sleutel):
        return {r["id"] for c in controleer(db)["controles"] if c["sleutel"] == sleutel for r in c["regels"]}

    assert controleer(db)["keuken_wacht"] == _aantal(db, "SELECT COUNT(*) FROM producten WHERE categorie = 'Keuken' AND actief = 1")
    for sleutel in ("geen_inkoopprijs", "geen_minimum", "besteleenheid_zonder_aantal"):
        assert pid not in namen(sleutel), sleutel
    assert "De keuken is nog niet opgezet" in ingelogde_client.get("/producten/gegevenscontrole").data.decode()
    tekst = ingelogde_client.get("/keuken").data.decode()
    assert "De keuken is nog niet opgezet" in tekst and "Zonder verkoop- of inkoopprijs" not in tekst
    # Zonder verkoopprijs staat hij voor € 0 op de tv: dat blijft wel een punt.
    db.execute("UPDATE producten SET verkoopprijs = 0 WHERE id = ?", (pid,))
    db.commit()
    assert pid in namen("geen_verkoopprijs")

    verwerk_keuken_telling(db, {pid: 12}, "Kok", "2026-10-11 20:00", begintelling=True)
    assert controleer(db)["keuken_wacht"] == 0
    for sleutel in ("geen_inkoopprijs", "geen_minimum", "besteleenheid_zonder_aantal"):
        assert pid in namen(sleutel), sleutel
    tekst = ingelogde_client.get("/keuken").data.decode()
    assert "De keuken is nog niet opgezet" not in tekst and "Zonder verkoop- of inkoopprijs" in tekst


def test_opzetten_per_product_en_dan_een_begintelling(ingelogde_client, db):
    pid = _keuken(db, inkoop=0, factor=1, voorraad=0)
    db.execute("UPDATE producten SET min_voorraad = 0, besteleenheid = NULL WHERE id = ?", (pid,))
    met_barcode = _keuken(db, "Kroket Proef", 0, factor=1, inkoop=0)
    db.execute("""INSERT INTO artikelen (product_id, naam, ean, aantal_per_verpakking, inkoopprijs, aangemaakt_op)
                  VALUES (?, 'AH Kroketten', '8710400000006', 20, 9.0, '2026-10-01 10:00')""", (met_barcode,))
    db.commit()
    tekst = ingelogde_client.get("/keuken/opzetten").data.decode()
    assert "Begintelling doen" in tekst and "AH Kroketten: 20 stuks" in tekst
    assert f'name="aantal_{pid}"' in tekst and f'name="aantal_{met_barcode}"' not in tekst  # de verpakking komt van de barcode

    ingelogde_client.post("/keuken/opzetten", data={
        "csrf_token": _csrf(ingelogde_client), f"verpakking_{pid}": "zak", f"aantal_{pid}": "20", f"inkoop_{pid}": "12,50",
        f"minimum_{pid}": "40", f"minimum_{met_barcode}": "20"})
    p = db.execute("SELECT * FROM producten WHERE id = ?", (pid,)).fetchone()
    assert (p["besteleenheid"], p["besteleenheid_factor"], p["inkoopprijs"], p["min_voorraad"]) == ("Zak", 20, 12.5, 40)
    assert _aantal(db, "SELECT COUNT(*) FROM prijs_geschiedenis WHERE product_id = ? AND veld = 'inkoopprijs'", pid) == 1
    assert _aantal(db, "SELECT min_voorraad FROM producten WHERE id = ?", met_barcode) == 20
    assert next(o for o in keuken_opzetten.opzet(db) if o["id"] == pid)["klaar"]

    # Nog een keer opslaan zonder iets te veranderen doet niets, en één in een verpakking kan niet.
    logregels = _aantal(db, "SELECT COUNT(*) FROM logboek WHERE endpoint = 'keuken_opzetten_pagina'")
    ingelogde_client.post("/keuken/opzetten", data={"csrf_token": _csrf(ingelogde_client), f"verpakking_{pid}": "Zak", f"aantal_{pid}": "20",
                                                    f"inkoop_{pid}": "12,50", f"minimum_{pid}": "40"})
    assert _aantal(db, "SELECT COUNT(*) FROM logboek WHERE endpoint = 'keuken_opzetten_pagina'") == logregels == 1
    tekst = ingelogde_client.post("/keuken/opzetten", data={"csrf_token": _csrf(ingelogde_client), f"verpakking_{pid}": "Zak",
                                                            f"aantal_{pid}": "1"}, follow_redirects=True).data.decode()
    assert "Niet bewaard: Frikandel Proef: vul in hoeveel" in tekst
    assert _aantal(db, "SELECT besteleenheid_factor FROM producten WHERE id = ?", pid) == 20
