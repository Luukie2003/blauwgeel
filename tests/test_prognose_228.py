"""2.28.0: de prognose met de woensdag apart en een eigen patroon per soort product, de keuze tussen de berekeningen via
de terugtoets, het bewaren van de terugtoets per telling, wat het model wist en de terugkoppeling na een telling."""

import random
from datetime import date, datetime, timedelta

from conftest import stel_csrf_token_in as _csrf

import voorspelling
from voorspelling import basis, model

NU = datetime(2026, 10, 15, 20, 0)
EERSTE = datetime(2026, 8, 3, 10, 0)  # een maandag; daarna om en om donderdag en maandag
WOENSDAG = {"Bier": 3, "Voorgemixte": 0}  # per product op een woensdag (training)
ZATERDAG = {"Bier": 20, "Voorgemixte": 25}  # per product op een zaterdag met een thuiswedstrijd


VRIJDAG = {"Bier": 2, "Voorgemixte": 1}  # per product op een vrijdag met 18+1 (zie _kantine: vrijdagteam)


def _kantine(db, weken=10, evenement=None, vrijdagteam=False):
    """Een kantine die alleen op woensdag (training) en op zaterdag met een thuiswedstrijd open is, met bier dat ook op
    woensdag een beetje gaat en Bozu (Voorgemixte) dat alleen op zaterdag gaat. Om en om op maandag en donderdag geteld.
    vrijdagteam: daarbij om de week een rustige vrijdag met 18+1 (7-tegen-7), zoals bij jullie."""
    db.execute("UPDATE instellingen SET verkoopdagen = '2', verkoopdagen_wedstrijd = ? WHERE id = 1",
               ("4,5" if vrijdagteam else "5",))
    pids = {}
    for soort in ("Bier", "Voorgemixte"):
        for i in range(3):
            pids[db.execute(
                "INSERT INTO producten (naam, categorie, eenheid, voorraad, min_voorraad, verkoopprijs, actief) "
                "VALUES (?, ?, 'Blik', 500, 0, 2.5, 1)", (f"{soort} {i}", soort)
            ).lastrowid] = soort
    zaterdag = EERSTE.date() + timedelta(days=5)
    for w in range(weken + 1):
        dag = zaterdag + timedelta(weeks=w)
        db.execute("INSERT INTO wedstrijden (team, datum, omschrijving, thuis, afgelast) VALUES ('Team A', ?, 'Team A - X', 1, 0)",
                   (dag.isoformat(),))
        if w % 2:
            db.execute("INSERT INTO wedstrijden (team, datum, omschrijving, thuis, afgelast) VALUES ('Team B', ?, 'Team B - Y', 1, 0)",
                       (dag.isoformat(),))
        if vrijdagteam and w % 2 == 0:
            db.execute("INSERT INTO wedstrijden (team, datum, omschrijving, thuis, afgelast) VALUES ('18+1', ?, '18+1 - Z', 1, 0)",
                       ((dag - timedelta(days=1)).isoformat(),))
    if evenement:
        db.execute("INSERT INTO evenementen (datum, naam, soort, aangemaakt_op) VALUES (?, ?, 'druk', '2026-08-01 10:00')", evenement)
    momenten, moment = [], EERSTE
    while len(momenten) < 2 * weken:
        momenten.append(moment)
        moment += timedelta(days=3 if moment.weekday() == 0 else 4)
    vorige = None
    for moment in momenten:
        tid = db.execute("INSERT INTO tellingen (datum, naam) VALUES (?, 't')", (moment.strftime("%Y-%m-%d %H:%M"),)).lastrowid
        for pid, soort in pids.items():
            verkocht = 0
            if vorige is not None:
                dag = vorige.date()
                while dag < moment.date():
                    if dag.weekday() == 2:
                        verkocht += WOENSDAG[soort]
                    elif dag.weekday() == 5:
                        verkocht += ZATERDAG[soort]
                    elif dag.weekday() == 4 and vrijdagteam and ((dag + timedelta(days=1)) - (EERSTE.date() + timedelta(days=5))).days // 7 % 2 == 0:
                        verkocht += VRIJDAG[soort]
                    dag += timedelta(days=1)
            db.execute(
                "INSERT INTO telling_regels (telling_id, product_id, voorraad_voor, geteld_aantal, verkocht, correctie, verkoopprijs) "
                "VALUES (?, ?, 500, ?, ?, 0, 2.5)", (tid, pid, 500 - verkocht, verkocht))
        vorige = moment
    db.commit()
    return pids


def _rijen(db, nu=NU):
    rijen, _ = model.lees_rijen(db, nu)
    kalender = basis.lees_kalender(db, min(r["start"] for r in rijen).date() - timedelta(days=2), nu.date() + timedelta(days=2))
    model._voeg_blootstelling_toe(rijen, kalender, nu)
    return rijen


# ---------- De drukte van een dag ----------


def test_een_dag_is_nooit_minder_dan_niets_en_dicht_is_nul():
    effecten = dict(basis.PRIOR, training=-0.95, weer=0.5)
    regen_op_woensdag = {"open": True, "wedstrijden": 0, "training": True, "weer": -1}
    assert basis.dag_drukte(regen_op_woensdag, effecten) == 0.0
    assert basis.dag_drukte({"open": False, "wedstrijden": 2}, effecten) == 0.0
    zaterdag = {"open": True, "wedstrijden": 1, "training": False, "weer": 0}
    met_soort = dict(effecten, **{basis.soort_sleutel("Bier", "wedstrijd"): 0.5})
    assert basis.dag_drukte(zaterdag, met_soort, "Bier") == basis.dag_drukte(zaterdag, effecten) + 0.5


def test_het_patroon_per_soort_rekent_hetzelfde_bij_een_proefwaarde_als_in_het_geheel():
    rnd = random.Random(4)
    rijen = []
    for p in range(6):
        for i in range(8):
            b = {"D": rnd.uniform(0.5, 3), "M": rnd.choice([0, 1, 1.25]), "T": rnd.choice([0, 1]), "S": rnd.choice([-1, 0, 1]),
                 "E": 0.0, "R": 0.0, "G": {}}
            rijen.append({"pid": p, "w": rnd.uniform(0.2, 1), "V": rnd.randint(0, 40), "b": b, "soort": "Bier" if p % 2 else "Fris"})
    doel = model._Doel(rijen, 0.15, per_soort=True)
    effecten = dict(basis.PRIOR, **{basis.soort_sleutel("Bier", "training"): -0.2, basis.soort_sleutel("Fris", "wedstrijd"): 0.4})
    for naam in (basis.soort_sleutel("Bier", "training"), "training", basis.soort_sleutel("Fris", "wedstrijd")):
        for waarde in (-0.5, 0.0, 0.7):
            assert abs(doel.langs(effecten, naam)(waarde) - doel.score(dict(effecten, **{naam: waarde}))) < 1e-9


# ---------- Leren ----------


def test_per_soort_leert_dat_bozu_op_woensdag_niet_gaat(db):
    _kantine(db)
    effecten, _k, _informatie = model.pas_model_aan(_rijen(db), ruim=True, per_soort=True)
    bier, bozu = basis.soort_sleutel("Bier", "training"), basis.soort_sleutel("Voorgemixte", "training")
    assert effecten[bozu] < effecten[bier]
    woensdag = {"open": True, "wedstrijden": 0, "training": True}
    assert basis.dag_drukte(woensdag, effecten, "Voorgemixte") < 0.25 * basis.dag_drukte(woensdag, effecten, "Bier")


def test_met_de_ruime_grenzen_mag_de_woensdag_rustiger_zijn_dan_een_gewone_dag(db):
    _kantine(db)
    gewoon, _, _ = model.pas_model_aan(_rijen(db))
    ruim, _, _ = model.pas_model_aan(_rijen(db), ruim=True)
    assert gewoon["training"] >= 0.0
    assert ruim["training"] < 0.0


def test_met_de_ruime_grenzen_mag_een_team_rustige_thuiswedstrijden_hebben(db):
    _kantine(db, vrijdagteam=True)
    sleutel = basis.team_sleutel("18+1")
    gewoon, _, _ = model.pas_model_aan(_rijen(db))
    ruim, _, _ = model.pas_model_aan(_rijen(db), ruim=True)
    assert gewoon[sleutel] >= basis.TEAM_GRENZEN[0]  # de gewone grens: hooguit 30% rustiger
    assert ruim[sleutel] < -0.5
    vrijdag = {"open": True, "wedstrijden": 1, "training": False, "teams": (sleutel,)}
    zaterdag = {"open": True, "wedstrijden": 1, "training": False, "teams": (basis.team_sleutel("Team A"),)}
    assert basis.dag_drukte(vrijdag, ruim) < 0.5 * basis.dag_drukte(zaterdag, ruim)


def test_met_een_rustig_vrijdagteam_kiest_de_prognose_de_ruime_grenzen(db):
    _kantine(db, vrijdagteam=True)
    m = voorspelling.maak_prognose(db, dagen=7, nu=NU)["model"]
    assert m["berekening"] in ("ruim", "per_soort")
    gewoon, gekozen = m["vergelijking"]["gewoon"], m["vergelijking"][m["berekening"]]
    assert gekozen["fout_product"] <= gewoon["fout_product"] - voorspelling.PRODUCT_WINST
    assert gekozen["mape_model"] <= gewoon["mape_model"] + voorspelling.OMZET_RUIMTE


# ---------- De keuze ----------


def _keuze(monkeypatch, uitslagen):
    """_kies_berekening met vaste uitkomsten van de terugtoets, in de volgorde gewoon, ruim, per_soort en (sinds 2.29.0)
    dagbedrag; wat er niet bij staat, is niet getoetst."""
    reeks = iter([*uitslagen, *[None] * (len(basis.BEREKENINGEN) - len(uitslagen))])
    monkeypatch.setattr(voorspelling, "toets_tellingen", lambda rijen, nu, leer, aantal=8: [])
    monkeypatch.setattr(voorspelling, "vat_toets_samen", lambda getoetst: next(reeks))
    return voorspelling._kies_berekening([], NU)["gekozen"]


def _u(product, omzet):
    return {"fout_product": product, "mape_model": omzet, "mape_naief": 1.0, "aantal": 8, "gemiddeld_model": omzet, "verbetering": 0}


def test_de_keuze_neemt_de_eenvoudigste_tenzij_een_andere_per_product_echt_beter_is(monkeypatch):
    # _u(per product, omzet). Sinds 2.28.3 telt de fout per product (minstens 5 punten beter); de omzet mag hooguit 3
    # punten slechter.
    assert _keuze(monkeypatch, [_u(0.93, 0.50), _u(0.90, 0.59), _u(0.86, 0.52)]) == "per_soort"  # de echte cijfers van 1 december
    assert _keuze(monkeypatch, [_u(0.93, 0.50), _u(0.87, 0.51), _u(0.84, 0.50)]) == "ruim"  # per soort maar 3 punten beter dan ruim
    assert _keuze(monkeypatch, [_u(0.93, 0.50), _u(0.80, 0.55), _u(0.70, 0.60)]) == "gewoon"  # de omzet veel slechter
    assert _keuze(monkeypatch, [_u(0.93, 0.50), _u(0.90, 0.30), _u(0.89, 0.25)]) == "gewoon"  # per product niet duidelijk beter
    assert _keuze(monkeypatch, [None, None, None]) == "gewoon"  # te weinig tellingen


def test_de_prognose_zegt_welke_berekening_ze_gebruikt(db):
    _kantine(db)
    m = voorspelling.maak_prognose(db, dagen=7, nu=NU)["model"]
    assert m["berekening"] in basis.BEREKENINGEN and m["berekening_naam"] == basis.BEREKENING_NAMEN[m["berekening"]]
    assert set(m["vergelijking"]) == set(basis.BEREKENINGEN)
    assert m["berekening"] != "gewoon"  # bij deze kantine is de woensdag echt veel rustiger
    gewoon, gekozen = m["vergelijking"]["gewoon"], m["vergelijking"][m["berekening"]]
    assert gekozen["fout_product"] <= gewoon["fout_product"] - voorspelling.PRODUCT_WINST
    assert gewoon["per_telling"] and set(gewoon["per_telling"]) == set(gekozen["per_telling"])  # dezelfde tellingen


def test_prognose_en_verkoop_laat_de_manieren_naast_elkaar_zien(ingelogde_client, db):
    _kantine(db)
    html = ingelogde_client.get("/prognose/terugblik/resultaat").data.decode()
    assert "Vier manieren van rekenen" in html and "gebruikt</span>" in html and "Een bedrag per soort dag" in html
    assert "Omzet meestal ernaast" in html and "Per product meestal ernaast" in html
    assert "Voorspeld met de andere manieren:" in html and "&amp;euro;" not in html


# ---------- Bewaren ----------


def _tel_leren(monkeypatch):
    aantal = {"n": 0}
    echt = voorspelling.pas_model_aan

    def geteld(*a, **k):
        aantal["n"] += 1
        return echt(*a, **k)

    monkeypatch.setattr(voorspelling, "pas_model_aan", geteld)
    return aantal


def test_een_getoetste_telling_hoeft_niet_opnieuw(db, monkeypatch):
    _kantine(db)
    aantal = _tel_leren(monkeypatch)
    voorspelling._kies_berekening(_rijen(db), NU)
    eerste = aantal["n"]
    assert eerste > 0
    voorspelling._kies_berekening(_rijen(db), NU)
    assert aantal["n"] == eerste  # alles al getoetst


def test_een_nieuwe_telling_toetst_alleen_wat_nieuw_is(db, monkeypatch):
    _kantine(db, weken=10)
    aantal = _tel_leren(monkeypatch)
    voorspelling._kies_berekening(_rijen(db, NU - timedelta(days=4)), NU - timedelta(days=4))
    voor = aantal["n"]
    voorspelling._kies_berekening(_rijen(db), NU)
    assert aantal["n"] - voor <= len(basis.BEREKENINGEN)  # per berekening hooguit de nieuwe telling


def test_de_terugtoets_wordt_ook_op_schijf_bewaard(db, monkeypatch, tmp_path):
    monkeypatch.setattr(voorspelling, "CACHE_AAN", True)
    monkeypatch.setattr(voorspelling, "SCHIJF_AAN", True)
    _kantine(db)
    voorspelling._kies_berekening(_rijen(db), NU, tmp_path)
    assert (tmp_path / voorspelling._TOETS_BESTAND).exists()
    voorspelling.wis_bewaarde_resultaten()  # een ander serverproces: geheugen leeg
    aantal = _tel_leren(monkeypatch)
    voorspelling._kies_berekening(_rijen(db), NU, tmp_path)
    assert aantal["n"] == 0


# ---------- De prognose zelf ----------


def test_de_omzet_per_dag_telt_op_tot_de_omzet_van_de_prognose(db):
    _kantine(db)
    prognose = voorspelling.maak_prognose(db, dagen=7, nu=NU)
    per_dag = sum(d["omzet"] for d in prognose["dagen_overzicht"])
    assert abs(per_dag - prognose["totaal"]["omzet"]) <= 0.01 * prognose["totaal"]["omzet"]


def test_wat_een_dag_oplevert(db):
    _kantine(db)
    dw = voorspelling.maak_prognose(db, dagen=7, nu=NU)["model"]["dagwaarde"]
    assert dw["kolommen"][0].startswith("Woensdag") and len(dw["totaal"]) == 3
    soorten = {r["soort"]: r["waarden"] for r in dw["rijen"]}
    assert set(soorten) == {"Bier", "Voorgemixte"}
    woensdag, zaterdag, _twee = dw["totaal"]
    assert zaterdag > 3 * woensdag


# ---------- Terugblik en terugkoppeling ----------


def test_de_terugblik_vertelt_wat_het_model_van_de_dagen_wist(db):
    _kantine(db, evenement=("2026-09-25", "Jeugdtoernooi"))  # een vrijdag, anders dicht
    perioden = voorspelling.terugblik(db, NU)
    assert perioden
    alles = [w for p in perioden for d in p["dagen"] for w in d["wat"]]
    assert any(w.startswith("1 thuiswedstrijd") for w in alles) and any(w.startswith("2 thuiswedstrijden") for w in alles)
    assert "training" in alles and "Jeugdtoernooi (evenement)" in alles
    laatste = perioden[0]
    assert laatste["keuzedagen"][0]["iso"] == laatste["van"].date().isoformat()
    assert voorspelling.laatste_periode(db, NU)["tot"] == laatste["tot"]


def _periode(pct):
    van, tot = datetime(2026, 11, 24, 10, 0), datetime(2026, 11, 30, 10, 0)
    return {"van": van, "tot": tot, "voorspeld": 1000.0, "werkelijk": 1000.0 * (1 + pct / 100), "pct": pct,
            "dagen": [{"datum": date(2026, 11, 28), "label": "za 28-11", "open": True, "wat": ["2 thuiswedstrijden (2, 3)"]}],
            "keuzedagen": [{"iso": "2026-11-27", "label": "vrijdag 27-11"}, {"iso": "2026-11-28", "label": "zaterdag 28-11"}],
            "producten": []}


def test_na_een_telling_staat_op_het_overzicht_hoe_de_prognose_het_deed(ingelogde_client, db, monkeypatch):
    import routes.dashboard as dashboard

    db.execute("INSERT INTO tellingen (datum, naam) VALUES (?, 't')", (datetime.now().strftime("%Y-%m-%d %H:%M"),))
    db.commit()
    monkeypatch.setattr(dashboard, "laatste_periode", lambda db_: _periode(60))
    html = ingelogde_client.get("/dashboard/terugkoppeling").data.decode()
    assert "Na de telling van 30-11" in html and "+60%" in html and "za 28-11 2 thuiswedstrijden (2, 3)" in html
    assert "Was er iets bijzonders?" in html and 'name="terug" value="overzicht"' in html
    assert '<option value="2026-11-28" selected>' in html  # de zaterdag staat al klaar
    monkeypatch.setattr(dashboard, "laatste_periode", lambda db_: _periode(-55))
    html = ingelogde_client.get("/dashboard/terugkoppeling").data.decode()
    assert "Was er iets bijzonders?" not in html and "veel minder verkocht" in html
    monkeypatch.setattr(dashboard, "laatste_periode", lambda db_: _periode(5))
    assert "klopte aardig" in ingelogde_client.get("/dashboard/terugkoppeling").data.decode()
    monkeypatch.setattr(dashboard, "laatste_periode", lambda db_: dict(_periode(60), heeft_evenement=True))
    assert "Was er iets bijzonders?" not in ingelogde_client.get("/dashboard/terugkoppeling").data.decode()  # al ingevuld


def test_lang_na_een_telling_staat_er_niets(ingelogde_client, db, monkeypatch):
    import routes.dashboard as dashboard

    oud = (datetime.now() - timedelta(days=dashboard.TERUGKOPPELING_DAGEN + 2)).strftime("%Y-%m-%d %H:%M")
    db.execute("DELETE FROM tellingen")
    db.execute("INSERT INTO tellingen (datum, naam) VALUES (?, 't')", (oud,))
    db.commit()
    monkeypatch.setattr(dashboard, "laatste_periode", lambda db_: _periode(60))
    assert ingelogde_client.get("/dashboard/terugkoppeling").data.decode().strip() == ""


def test_iets_bijzonders_erbij_zetten_gaat_terug_naar_het_overzicht(ingelogde_client, db):
    csrf = _csrf(ingelogde_client)
    antwoord = ingelogde_client.post("/prognose/evenement", data={
        "csrf_token": csrf, "datum": "2026-11-28", "naam": "Sinterklaasfeest", "soort": "druk", "terug": "overzicht"})
    assert antwoord.status_code == 302 and antwoord.headers["Location"].endswith("/")
    assert db.execute("SELECT naam FROM evenementen WHERE datum = '2026-11-28'").fetchone()[0] == "Sinterklaasfeest"
    antwoord = ingelogde_client.post("/prognose/evenement", data={
        "csrf_token": csrf, "datum": "2026-11-21", "naam": "Feest", "soort": "druk", "terug": "ergens-anders"})
    assert antwoord.headers["Location"] == "/agenda#dag-2026-11-21"  # alleen de bekende plekken, anders de agenda
