"""Minimumvoorraad (2.30.0, minimums.py): het minimum naast de verkoop in een gewone en een drukke week, en overnemen."""

from datetime import datetime, timedelta

import pytest
from conftest import stel_csrf_token_in as _csrf
from test_secties_rechten import _login, _maak_vrijwilliger

import minimums
import voorspelling
from gegevenscontrole import controleer

NU = datetime.now().replace(hour=13, minute=0, second=0, microsecond=0)


def _product(db, naam, minimum=0, categorie="Fris", voorraad=50, inkoop=0.5, actief=1):
    pid = db.execute(
        """INSERT INTO producten (naam, categorie, eenheid, voorraad, min_voorraad, verkoopprijs, inkoopprijs, actief)
           VALUES (?, ?, 'Fles', ?, ?, 2, ?, ?)""",
        (naam, categorie, voorraad, minimum, inkoop, actief),
    ).lastrowid
    db.commit()
    return pid


def _tellingen(db, per_week, weken=10):
    """Elke week een telling; per_week: {product_id: (verkocht per week, geteld)} (of een functie van het weeknummer)."""
    for i in range(weken + 1):
        moment = NU - timedelta(weeks=weken - i, days=1)
        tid = db.execute("INSERT INTO tellingen (datum, naam) VALUES (?, 'Test')", (moment.strftime("%Y-%m-%d %H:%M"),)).lastrowid
        for pid, waarde in per_week.items():
            verkocht, geteld = waarde(i) if callable(waarde) else waarde
            if verkocht is None:
                continue
            verkocht = verkocht if i else 0
            db.execute("""INSERT INTO telling_regels (telling_id, product_id, voorraad_voor, geteld_aantal, verkocht, verkoopprijs)
                          VALUES (?, ?, ?, ?, ?, 2)""", (tid, pid, verkocht + geteld, geteld, verkocht))
    db.commit()


@pytest.fixture
def seizoen(db):
    db.execute("UPDATE producten SET actief = 0")
    ids = {
        "te_hoog": _product(db, "Fanta Proef", 48),
        "te_laag": _product(db, "Bozu Proef", 10),
        "klopt": _product(db, "Cola Proef", 22),
        "zonder": _product(db, "Wijn Proef", 0),
        "nooit": _product(db, "Sinas Proef", 6, voorraad=0),
        "nieuw": _product(db, "Nieuw Proef", 12),
        "keuken": _product(db, "Kroket Proef", 12, categorie="Keuken"),
        "inactief": _product(db, "Oud Proef", 12, actief=0),
    }
    _tellingen(db, {
        ids["te_hoog"]: lambda i: (2 + i % 2, 40),
        ids["te_laag"]: lambda i: (28 + 4 * (i % 3), 0 if i in (4, 7) else 12),
        ids["klopt"]: lambda i: (11 + i % 4, 10),
        ids["zonder"]: lambda i: (1 + i % 2, 3),
        ids["nooit"]: (0, 0),
        ids["nieuw"]: lambda i: (4, 10) if i >= 9 else (None, None),
        ids["keuken"]: (0, 0),
    })
    return ids


def _groepen(uitkomst):
    return {naam: {r["id"]: r for r in uitkomst[naam]} for naam in ("laag", "hoog", "geen", "nooit", "weinig", "klopt")}


def test_elk_product_in_de_juiste_groep(db, seizoen):
    uitkomst = minimums.overzicht(db)
    groepen = _groepen(uitkomst)

    assert set(groepen["laag"]) == {seizoen["te_laag"]} and set(groepen["hoog"]) == {seizoen["te_hoog"]}
    assert set(groepen["geen"]) == {seizoen["zonder"]} and set(groepen["nooit"]) == {seizoen["nooit"]}
    assert set(groepen["weinig"]) == {seizoen["nieuw"]} and set(groepen["klopt"]) == {seizoen["klopt"]}

    laag = groepen["laag"][seizoen["te_laag"]]
    assert 25 < laag["gewoon"] < 40 and laag["gewoon"] < laag["druk"] <= laag["voorstel"] < 80
    assert laag["op"] == 2 and laag["voorstel"] % 5 == 0
    hoog = groepen["hoog"][seizoen["te_hoog"]]
    assert 1.5 < hoog["gewoon"] < 3.5 and 3 <= hoog["voorstel"] <= 8
    assert uitkomst["waarde_eraf"] == pytest.approx((48 - hoog["voorstel"]) * 0.5)
    assert uitkomst["waarde_erbij"] == pytest.approx((laag["voorstel"] - 10) * 0.5)


def test_weken_dat_de_kantine_dicht_was_tellen_niet_mee(db, seizoen):
    voor = minimums.overzicht(db)
    maandag = NU.date() - timedelta(days=NU.weekday())
    # De laatste vier weken dicht: dan gaat het over minder weken, maar de verkoop per week wordt er niet lager van.
    for i in range(28):
        db.execute("INSERT INTO verkoop_uitzonderingen (datum, open) VALUES (?, 0)", ((maandag - timedelta(days=28 - i)).isoformat(),))
    db.commit()
    na = minimums.overzicht(db)
    assert na["weken"] == voor["weken"] - 4
    eerst, dan = (_groepen(u)["laag"][seizoen["te_laag"]]["gewoon"] for u in (voor, na))
    assert dan >= eerst * 0.9


def test_een_week_met_een_feest_telt_niet_mee(db, seizoen):
    """Wat een feest extra nodig heeft, bestel je apart (Feesten): anders wordt het minimum zo hoog als een feestweek."""
    voor = minimums.overzicht(db)
    maandag = NU.date() - timedelta(days=NU.weekday())
    for weken_terug in (2, 5):
        zaterdag = maandag - timedelta(weeks=weken_terug) + timedelta(days=5)
        db.execute("INSERT INTO evenementen (datum, naam, soort, aangemaakt_op) VALUES (?, 'Feest', 'druk', 'x')", (zaterdag.isoformat(),))
    db.commit()
    na = minimums.overzicht(db)
    assert na["weken"] == voor["weken"] - 2
    eerst, dan = (_groepen(u)["laag"][seizoen["te_laag"]]["druk"] for u in (voor, na))
    assert dan <= eerst * 1.1


def test_afronden_en_wanneer_het_niet_klopt():
    assert [minimums.afgerond(n) for n in (0, 7, 19, 20, 21, 33, 91)] == [0, 7, 19, 20, 25, 35, 95]
    assert minimums._status(6, 9, 1) == "laag"
    assert minimums._status(1, 2, 100) == "laag"  # een fust te weinig is meteen droog
    assert minimums._status(38, 40, 1) == "klopt"
    assert minimums._status(4, 2, 0.5) == "klopt"  # twee repen te veel: niet de moeite
    assert minimums._status(2, 1, 98) == "hoog"  # een heel fust te veel wel
    assert minimums._status(24, 6, 0.5) == "hoog"


def test_overnemen_op_de_pagina(ingelogde_client, db, seizoen):
    assert "Het voorstel wordt berekend" in ingelogde_client.get("/producten/minimumvoorraad").data.decode()
    tekst = ingelogde_client.get("/producten/minimumvoorraad/resultaat").data.decode()
    for kop in ("Te laag", "Te hoog", "Zonder minimum", "Ligt er nooit", "Nog te weinig geteld of verkocht"):
        assert kop in tekst, kop
    assert "Kroket Proef" not in tekst and "Oud Proef" not in tekst

    antwoord = ingelogde_client.post("/producten/minimumvoorraad", data={
        "csrf_token": _csrf(ingelogde_client),
        "kies": [str(seizoen["te_hoog"]), str(seizoen["te_laag"])],
        f"nieuw_{seizoen['te_hoog']}": "6", f"nieuw_{seizoen['te_laag']}": "50",
        f"nieuw_{seizoen['zonder']}": "3",  # niet aangevinkt: verandert niet
        "inactief": [str(seizoen["nooit"])],
    }, follow_redirects=True).data.decode()
    assert "2 minimums aangepast en 1 product op inactief gezet" in antwoord
    stand = {r["id"]: (r["min_voorraad"], r["actief"]) for r in db.execute("SELECT id, min_voorraad, actief FROM producten")}
    assert stand[seizoen["te_hoog"]] == (6, 1) and stand[seizoen["te_laag"]] == (50, 1)
    assert stand[seizoen["zonder"]] == (0, 1) and stand[seizoen["nooit"]] == (6, 0)
    regels = [r["omschrijving"] for r in db.execute("SELECT omschrijving FROM logboek WHERE endpoint = 'producten_minimumvoorraad'")]
    assert regels == ["Fanta Proef 48 → 6, Bozu Proef 10 → 50, Sinas Proef op inactief"]
    # De tweede keer klopt het.
    groepen = _groepen(minimums.overzicht(db))
    assert seizoen["te_hoog"] in groepen["klopt"] and seizoen["te_laag"] in groepen["klopt"]


def test_niets_gekozen_en_rare_getallen(ingelogde_client, db, seizoen):
    tekst = ingelogde_client.post("/producten/minimumvoorraad", data={"csrf_token": _csrf(ingelogde_client)},
                                  follow_redirects=True).data.decode()
    assert "Er is niets aangepast" in tekst
    ingelogde_client.post("/producten/minimumvoorraad", data={
        "csrf_token": _csrf(ingelogde_client), "kies": [str(seizoen["te_hoog"]), "x", "999999"],
        f"nieuw_{seizoen['te_hoog']}": "-5", "nieuw_x": "3", "nieuw_999999": "3"})
    assert db.execute("SELECT min_voorraad FROM producten WHERE id = ?", (seizoen["te_hoog"],)).fetchone()[0] == 48
    assert db.execute("SELECT COUNT(*) FROM logboek WHERE endpoint = 'producten_minimumvoorraad'").fetchone()[0] == 0


def test_een_product_met_voorraad_gaat_niet_op_inactief(db, seizoen):
    assert minimums.zet_inactief(db, [seizoen["te_hoog"], seizoen["nooit"]]) == ["Sinas Proef"]
    assert db.execute("SELECT actief FROM producten WHERE id = ?", (seizoen["te_hoog"],)).fetchone()[0] == 1


def test_het_logboek_houdt_elk_oud_getal_vast():
    from routes.logboek import MAX_OMSCHRIJVING
    from routes.producten.minimumvoorraad import _logregels

    delen = [f"Product met een lange naam {i} {i} → {i + 1}" for i in range(40)]
    regels = _logregels(delen)
    assert len(regels) > 1 and all(len(r) <= MAX_OMSCHRIJVING for r in regels)
    assert ", ".join(regels) == ", ".join(delen)
    assert _logregels([]) == []


def test_gegevenscontrole_noemt_alleen_te_laag_en_wacht_niet_op_het_model(db, seizoen, monkeypatch):
    def regels():
        return {r["id"] for c in controleer(db)["controles"] if c["sleutel"] == "minimum_te_laag" for r in c["regels"]}

    monkeypatch.setattr(voorspelling, "CACHE_AAN", True)
    voorspelling.wis_bewaarde_resultaten()
    assert regels() == set()  # het model staat nog niet klaar: dan rekent deze pagina het niet uit
    minimums.overzicht(db)
    assert regels() == {seizoen["te_laag"]}


def test_zonder_tellingen_een_nette_melding(ingelogde_client, db):
    assert minimums.overzicht(db) is None
    assert "nog te weinig tellingen" in ingelogde_client.get("/producten/minimumvoorraad/resultaat").data.decode()


def test_alleen_voor_beheerders(client, db):
    _maak_vrijwilliger(db, "vrijwilliger", "voorraad")
    _login(client, "vrijwilliger")
    assert client.get("/producten/minimumvoorraad").status_code == 302
    assert client.get("/producten/minimumvoorraad/resultaat").status_code == 302
