"""2.29.0: de vierde manier van rekenen van de prognose, met een bedrag per soort dag (voorspelling/dagbedrag.py). De
kantine in deze tests is verzonnen (test_prognose_228._kantine): woensdag training, zaterdag alleen bij een wedstrijd."""

import random
from datetime import date, datetime, timedelta

from test_prognose_228 import _kantine, _keuze, _rijen, _u, NU, WOENSDAG, ZATERDAG

import voorspelling
from voorspelling import basis, dagbedrag, model

WO = {"open": True, "wedstrijden": 0, "training": True, "weekend": False}
ZA = {"open": True, "wedstrijden": 1, "training": False, "weekend": True}


def _dag(**kenmerken):
    return basis.dagsoorten({"open": True, "wedstrijden": 0, "training": False, **kenmerken})


# ---------- Wat voor dag is het? ----------


def test_een_dag_telt_op_uit_wat_er_te_doen_is():
    assert _dag(training=True) == {"trainingsavond": 1.0}
    assert _dag(wedstrijden=1, weekend=True) == {"weekendwedstrijd": 1.0}
    assert _dag(wedstrijden=3, weekend=True) == {"weekendwedstrijd": 1.0, "extra": 2.0}
    assert _dag(wedstrijden=9, weekend=True)["extra"] == 3.0  # een toernooi met negen wedstrijden is geen negen keer zo druk
    assert _dag(wedstrijden=3) == {"avondwedstrijd": 1.0}  # drie keer 7-tegen-7 op één vrijdagavond blijft één avond
    assert _dag(wedstrijden=2, weekend=True, evenementen=1) == {"weekendwedstrijd": 1.0, "extra": 1.0, "feest": 1.0}
    assert _dag(rustig=True) == {"activiteit": 1.0}
    assert _dag() == {"gewone_dag": 1.0}
    assert basis.dagsoorten({"open": False, "wedstrijden": 2, "weekend": True}) == {}


def test_een_periode_telt_de_dagen_per_soort(db):
    _kantine(db)
    rij = next(r for r in _rijen(db) if r["b"]["T"] > 0.9 and r["b"]["M"] < 0.1)  # van maandag tot donderdag
    assert rij["b"]["K"] == {"trainingsavond": rij["b"]["T"]}
    weekend = next(r for r in _rijen(db) if r["b"]["M"] >= 1.2)  # een zaterdag met twee wedstrijden
    assert abs(weekend["b"]["K"]["weekendwedstrijd"] - 1.0) < 1e-9 and abs(weekend["b"]["K"]["extra"] - 1.0) < 1e-9


# ---------- De bedragen leren ----------


def _reeks(bedragen, aantal=14, ruis=0.0, zaad=1):
    """[(einde, dagen, omzet)]: om en om een trainingsavond en een zaterdag met één of twee wedstrijden. bedragen(nummer) geeft
    {soort dag: bedrag} voor die periode."""
    rnd, uit, moment = random.Random(zaad), [], datetime(2026, 9, 3, 14, 0)
    for i in range(aantal):
        dagen = {"trainingsavond": 1.0} if i % 2 == 0 else {"weekendwedstrijd": 1.0, "extra": float(i % 4 == 3)}
        omzet = sum(bedragen(i)[k] * a for k, a in dagen.items())
        uit.append((moment, dagen, omzet * (1 + rnd.uniform(-ruis, ruis))))
        moment += timedelta(days=3 if i % 2 == 0 else 4)
    return uit


def test_de_bedragen_worden_geleerd():
    echt = {"trainingsavond": 120, "weekendwedstrijd": 600, "extra": 250}
    b = dagbedrag.leer_bedragen(_reeks(lambda i: echt))
    for soort in ("trainingsavond", "weekendwedstrijd"):
        assert abs(b[soort] - echt[soort]) < 0.15 * echt[soort], soort
    # Een tweede wedstrijd kwam maar drie keer voor en leert langzamer; de dag als geheel klopt dan al wel.
    assert abs(b["weekendwedstrijd"] + b["extra"] - 850) < 0.2 * 850
    later = dagbedrag.leer_bedragen(_reeks(lambda i: echt, aantal=40))
    assert abs(later["extra"] - 250) < abs(b["extra"] - 250) and abs(later["extra"] - 250) < 60
    ruis = dagbedrag.leer_bedragen(_reeks(lambda i: echt, aantal=24, ruis=0.4))
    assert abs(ruis["trainingsavond"] - 120) < 45 and abs(ruis["weekendwedstrijd"] - 600) < 220


def test_een_bedrag_schuift_mee_als_het_rustiger_wordt():
    eerst = {"trainingsavond": 300, "weekendwedstrijd": 800, "extra": 200}
    reeks = _reeks(lambda i: dict(eerst, trainingsavond=300 if i < 10 else 70), aantal=20)
    voor = dagbedrag.leer_bedragen(reeks[:10])
    na = dagbedrag.leer_bedragen(reeks)
    assert voor["trainingsavond"] > 250 and na["trainingsavond"] < 110
    assert abs(na["weekendwedstrijd"] - 800) < 120  # de zaterdag blijft wat hij was


def test_een_verkeerde_start_is_snel_vergeten(monkeypatch):
    echt = {"trainingsavond": 120, "weekendwedstrijd": 600, "extra": 250}
    start = dagbedrag.START_VERHOUDING
    for verhouding in ({"trainingsavond": 3.0}, {"weekendwedstrijd": 0.2}, {"extra": 2.0, "trainingsavond": 0.05},
                       {"trainingsavond": 3.0, "weekendwedstrijd": 0.2}):
        monkeypatch.setattr(dagbedrag, "START_VERHOUDING", dict(start, **verhouding))
        b = dagbedrag.leer_bedragen(_reeks(lambda i: echt))
        assert abs(b["trainingsavond"] - 120) < 25 and abs(b["weekendwedstrijd"] - 600) < 130, verhouding


def test_een_uitzonderlijke_telling_gooit_niet_alles_om():
    echt = {"trainingsavond": 120, "weekendwedstrijd": 600, "extra": 250}
    reeks = _reeks(lambda i: echt, aantal=15)
    einde, dagen, _omzet = reeks[-1]
    assert dagen == {"trainingsavond": 1.0}
    nul = dagbedrag.leer_bedragen([*reeks[:-1], (einde, dagen, 0.0)])
    feest = dagbedrag.leer_bedragen([*reeks[:-1], (einde, dagen, 1500.0)])  # een feest dat niemand heeft opgeschreven
    gek = dagbedrag.leer_bedragen([*reeks[:-1], (einde, dagen, 50000.0)])
    assert 60 < nul["trainingsavond"] < 120 < feest["trainingsavond"] <= gek["trainingsavond"] < 240


def test_een_soort_dag_die_nog_nooit_voorkwam_beweegt_met_de_rest_mee():
    laag = dagbedrag.leer_bedragen(_reeks(lambda i: {"trainingsavond": 60, "weekendwedstrijd": 300, "extra": 100}))
    hoog = dagbedrag.leer_bedragen(_reeks(lambda i: {"trainingsavond": 240, "weekendwedstrijd": 1200, "extra": 400}))
    assert 3.5 < hoog["feest"] / laag["feest"] < 4.5
    assert dagbedrag.leer_bedragen([]) is None


# ---------- De verdeling over de producten ----------


def _prijzen(rijen):
    return {r["pid"]: r["prijs"] for r in rijen}


def test_alle_producten_samen_zijn_het_bedrag_van_de_dag(db):
    _kantine(db)
    rijen = _rijen(db)
    e = dagbedrag.leer(rijen)
    soort = {r["pid"]: r["soort"] for r in rijen}
    for dag, bedrag in ((WO, e["bedragen"]["trainingsavond"]), (ZA, e["bedragen"]["weekendwedstrijd"])):
        samen = sum(snel * _prijzen(rijen)[pid] * basis.dag_drukte(dag, e, soort[pid]) for pid, snel in e["snelheid"].items())
        assert abs(samen - bedrag) < 0.01 * bedrag
    woensdag = sum(WOENSDAG[s] * 3 * 2.5 for s in WOENSDAG)  # drie producten per soort, € 2,50 per stuk
    zaterdag = sum(ZATERDAG[s] * 3 * 2.5 for s in ZATERDAG)
    assert abs(e["bedragen"]["trainingsavond"] - woensdag) < 0.35 * woensdag
    assert abs(e["bedragen"]["weekendwedstrijd"] - zaterdag) < 0.2 * zaterdag


def test_bozu_gaat_niet_op_een_trainingsavond_en_bier_wel(db):
    _kantine(db)
    e = dagbedrag.leer(_rijen(db))
    aandeel = {s: basis.dag_drukte(WO, e, s) / basis.dag_drukte(ZA, e, s) for s in ("Bier", "Voorgemixte")}
    assert aandeel["Voorgemixte"] < 0.4 * aandeel["Bier"]
    # Een soort product die de tellingen niet kennen, krijgt de drukte van alles samen.
    assert basis.dag_drukte(ZA, e, "Nieuw") == basis.dag_drukte(ZA, e)


def test_de_drukte_van_een_periode_is_de_som_van_de_dagen(db):
    _kantine(db)
    e = dagbedrag.leer(_rijen(db))
    van = datetime(2026, 10, 12, 12, 0)
    kalender = basis.lees_kalender(db, van.date(), van.date() + timedelta(days=8))
    samen = sum(basis.dag_drukte(kalender[van.date() + timedelta(days=i)], e, "Bier") for i in range(7))
    assert abs(basis.drukte(basis.blootstelling(van, van + timedelta(days=7), kalender), e, "Bier") - samen) < 1e-9


def _product_erbij(db, naam, verkocht, voorraad=None):
    """Een product in alle tellingen: verkocht(nummer) en voorraad_voor(nummer) per telling. Geeft het id."""
    pid = db.execute("INSERT INTO producten (naam, categorie, eenheid, voorraad, min_voorraad, verkoopprijs, actief) "
                     "VALUES (?, 'Bier', 'Fles', 0, 0, 2.5, 1)", (naam,)).lastrowid
    for i, t in enumerate(db.execute("SELECT id FROM tellingen ORDER BY datum").fetchall()):
        v = verkocht(i)
        voor = voorraad(i) if voorraad else 50
        db.execute("INSERT INTO telling_regels (telling_id, product_id, voorraad_voor, geteld_aantal, verkocht, correctie, "
                   "verkoopprijs) VALUES (?, ?, ?, ?, ?, 0, 2.5)", (t["id"], pid, voor, max(0, voor - v), v))
    db.commit()
    return pid


def test_een_fles_in_een_stille_week_is_nog_geen_vaste_klant(db):
    _kantine(db)
    laatste = len(db.execute("SELECT id FROM tellingen").fetchall()) - 1
    pid = db.execute("INSERT INTO producten (naam, categorie, eenheid, voorraad, min_voorraad, verkoopprijs, actief) "
                     "VALUES ('Nieuw', 'Bier', 'Fles', 0, 0, 2.5, 1)").lastrowid
    tellingen = db.execute("SELECT id FROM tellingen ORDER BY datum").fetchall()
    for t, (voor, verkocht) in zip(tellingen[laatste - 1:], ((10, 0), (10, 1))):  # pas twee keer geteld, één verkocht
        db.execute("INSERT INTO telling_regels (telling_id, product_id, voorraad_voor, geteld_aantal, verkocht, correctie, "
                   "verkoopprijs) VALUES (?, ?, ?, ?, ?, 0, 2.5)", (t["id"], pid, voor, voor - verkocht, verkocht))
    db.commit()
    e = dagbedrag.leer(_rijen(db))
    assert 0 < e["snelheid"][pid] <= 1.0


def test_op_zijn_is_niet_hetzelfde_als_niet_gevraagd(db):
    """Een product dat net op is houdt zijn verwachting; blijft het weken weg, dan zakt die vanzelf."""
    _kantine(db)
    n = len(db.execute("SELECT id FROM tellingen").fetchall())
    altijd = _product_erbij(db, "Altijd", lambda i: 6)
    net_op = _product_erbij(db, "Net op", lambda i: 6 if i < n - 4 else 0, lambda i: 50 if i < n - 4 else 0)
    lang_weg = _product_erbij(db, "Lang weg", lambda i: 6 if i < 5 else 0, lambda i: 50 if i < 5 else 0)
    niet_gevraagd = _product_erbij(db, "Niet gevraagd", lambda i: 6 if i < n - 4 else 0)  # het lag er wel
    snel = dagbedrag.leer(_rijen(db))["snelheid"]
    assert snel[net_op] > 0.9 * snel[altijd]
    assert snel[niet_gevraagd] < 0.75 * snel[altijd]
    assert snel[lang_weg] < 0.5 * snel[altijd]


def test_een_telling_van_een_paar_producten_telt_niet_als_een_dag(db):
    _kantine(db)
    voor = dagbedrag.leer(_rijen(db))["bedragen"]
    pid = db.execute("SELECT MIN(id) AS id FROM producten").fetchone()["id"]
    tid = db.execute("INSERT INTO tellingen (datum, naam) VALUES ('2026-10-12 21:00', 't')").lastrowid
    db.execute("INSERT INTO telling_regels (telling_id, product_id, voorraad_voor, geteld_aantal, verkocht, correctie, verkoopprijs) "
               "VALUES (?, ?, 500, 499, 1, 0, 2.5)", (tid, pid))
    db.commit()
    na = dagbedrag.leer(_rijen(db))["bedragen"]
    assert abs(na["weekendwedstrijd"] - voor["weekendwedstrijd"]) < 1e-6 * voor["weekendwedstrijd"]


def test_met_te_weinig_tellingen_rekent_het_gewoon(db):
    _kantine(db, weken=1)
    rijen = _rijen(db, EERSTE_WEEK)
    assert dagbedrag.leer(rijen) is None
    effecten, _k, _informatie = model.pas_model_aan(rijen, dagbedrag=True)
    assert effecten == model.pas_model_aan(rijen)[0] and "dagen" not in effecten


EERSTE_WEEK = datetime(2026, 8, 14, 20, 0)


# ---------- De keuze en de prognose ----------


def test_de_keuze_neemt_een_bedrag_per_soort_dag_als_dat_duidelijk_beter_is(monkeypatch):
    # De echte cijfers van 16 december 2026: _u(per product, omzet), in de volgorde gewoon, ruim, per_soort, dagbedrag.
    assert _keuze(monkeypatch, [_u(0.95, 0.62), _u(0.99, 0.79), _u(0.91, 0.63), _u(0.67, 0.41)]) == "dagbedrag"
    assert _keuze(monkeypatch, [_u(0.95, 0.62), _u(0.99, 0.79), _u(0.91, 0.63), _u(0.92, 0.41)]) == "gewoon"  # maar 3 punten
    assert _keuze(monkeypatch, [_u(0.95, 0.62), _u(0.99, 0.79), _u(0.91, 0.63), _u(0.67, 0.80)]) == "gewoon"  # omzet slechter
    assert _keuze(monkeypatch, [_u(0.95, 0.62), _u(0.99, 0.79), _u(0.80, 0.60), _u(0.78, 0.55)]) == "per_soort"


def test_wat_er_niet_lag_is_geen_fout_van_de_prognose(db):
    _kantine(db)
    n = len(db.execute("SELECT id FROM tellingen").fetchall())
    _product_erbij(db, "Op", lambda i: 30 if i < n - 3 else 0, lambda i: 50 if i < n - 3 else 0)
    rijen = _rijen(db)
    toets = model.toets_tellingen(rijen, NU)
    for r in rijen:  # alsof het er wel lag en niemand het wilde
        r["leeg"] = False
    anders = model.toets_tellingen(rijen, NU)
    assert [t["werkelijk"] for t in toets] == [t["werkelijk"] for t in anders]
    assert toets[-1]["voorspeld"] < anders[-1]["voorspeld"] and toets[-1]["fout_product"] < anders[-1]["fout_product"]
    assert toets[0]["fout_product"] == anders[0]["fout_product"]  # toen lag het er nog
    assert all(p["naam"] != "Op" for p in voorspelling.terugblik(db, NU)[0]["producten"])


def _kies_dagbedrag(monkeypatch):
    echt = voorspelling._kies_berekening
    monkeypatch.setattr(voorspelling, "_kies_berekening", lambda *a, **k: dict(echt(*a, **k), gekozen="dagbedrag"))


def test_de_prognose_met_een_bedrag_per_soort_dag(db, monkeypatch):
    _kantine(db)
    _kies_dagbedrag(monkeypatch)
    p = voorspelling.maak_prognose(db, dagen=7, nu=NU)  # vanaf donderdag: zaterdag met één wedstrijd, woensdag training
    m = p["model"]
    assert m["berekening"] == "dagbedrag" and m["berekening_naam"] == "een bedrag per soort dag" and not m["effecten"]
    per_dag = {d["weekdag_kort"]: d["omzet"] for d in p["dagen_overzicht"] if d["open"]}
    assert set(per_dag) == {"wo", "za"} and per_dag["za"] > 5 * per_dag["wo"]
    assert abs(sum(per_dag.values()) - p["totaal"]["omzet"]) <= 0.01 * p["totaal"]["omzet"]
    assert p["totaal"]["laag"] < p["totaal"]["omzet"] < p["totaal"]["hoog"]
    regels = {d["sleutel"]: d for d in m["dagbedragen"]}
    assert regels["trainingsavond"]["status"] == "geleerd" and regels["feest"]["gezien"] == 0
    assert [d["gezien"] > 0 for d in m["dagbedragen"]] == sorted((d["gezien"] > 0 for d in m["dagbedragen"]), reverse=True)
    # Wat een dag oplevert, komt uit op hetzelfde bedrag.
    woensdag, zaterdag, twee = m["dagwaarde"]["totaal"]
    assert abs(woensdag - regels["trainingsavond"]["bedrag"]) < 0.02 * woensdag
    assert abs(zaterdag - regels["weekendwedstrijd"]["bedrag"]) < 0.02 * zaterdag
    assert abs(twee - zaterdag - regels["extra"]["bedrag"]) < 0.02 * twee


def test_de_rest_van_de_site_rekent_mee_met_een_bedrag_per_soort_dag(db, monkeypatch):
    """De verdeling van de omzet over de dagen, de verwachte verkoop sinds de telling en het winterstopplan gebruiken
    dezelfde vorm (snelheid maal drukte), dus die moeten ook met deze manier kloppen."""
    pids = _kantine(db)
    _kies_dagbedrag(monkeypatch)
    monkeypatch.setattr(voorspelling, "_LAATSTE_KEUZE", {voorspelling._db_pad(db): "dagbedrag"})
    data = voorspelling.verdeling(db, NU)
    geteld = db.execute("SELECT SUM(verkocht * verkoopprijs) AS omzet FROM telling_regels").fetchone()["omzet"]
    assert abs(sum(data["omzet"].values()) - geteld) < 0.01 * geteld  # de som klopt altijd met de tellingen
    assert data["drukte"][date(2026, 10, 3)] > 4 * data["drukte"][date(2026, 9, 30)]  # zaterdag tegen woensdag
    sinds = voorspelling.verwachte_verkoop_sinds_telling(db, NU + timedelta(days=3))
    assert set(sinds) == set(pids) and all(v["laag"] <= v["verwacht"] <= v["hoog"] for v in sinds.values())
    straks = voorspelling.verwacht_tussen(db, NU, NU + timedelta(days=7), NU)
    assert set(straks) == set(pids) and all(v["verwacht"] > 0 for v in straks.values())


def test_de_pagina_laat_de_bedragen_zien(ingelogde_client, db, monkeypatch):
    _kantine(db)
    _kies_dagbedrag(monkeypatch)
    html = ingelogde_client.get("/prognose/resultaat?dagen=7").data.decode()
    assert "Elke soort dag heeft een bedrag" in html and "Trainingsavond" in html
    assert "nog niet voorgekomen" in html and "Aanname</th>" not in html
    assert "van de vier manieren" in html


def test_de_pagina_laat_de_effecten_zien_bij_een_andere_manier(ingelogde_client, db, monkeypatch):
    _kantine(db)
    echt = voorspelling._kies_berekening
    monkeypatch.setattr(voorspelling, "_kies_berekening", lambda *a, **k: dict(echt(*a, **k), gekozen="gewoon"))
    html = ingelogde_client.get("/prognose/resultaat?dagen=7").data.decode()
    assert "Aanname</th>" in html and "Elke soort dag heeft een bedrag" not in html
