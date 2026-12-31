"""Wat je wanneer moet doen op de kalender (2.35.0, agenda_doen.py): het laatste bestelmoment voor een feest en om na een stop weer
open te gaan, en de taken met een einddatum."""

import re
from datetime import date, datetime, timedelta

import pytest
from conftest import stel_csrf_token_in as _csrf
from test_feesten import _feest, _product
from test_secties_rechten import _login, _maak_vrijwilliger

import agenda_doen
import bestelvoorstel
import eigen_taken
import feesten
import sluitperiode
from activiteiten import bouw_agenda, bouw_maand
from helpers.tijd import vandaag_amsterdam

VANDAAG = vandaag_amsterdam()
NU = datetime(2026, 12, 21, 9)  # een maandag


@pytest.fixture(autouse=True)
def leeg(db):
    """Alleen de leveranciers en producten van de test zelf, en alleen op woensdag en bij een thuiswedstrijd open."""
    db.execute("UPDATE producten SET actief = 0")
    db.execute("UPDATE instellingen SET verkoopdagen = '2', verkoopdagen_wedstrijd = '5' WHERE id = 1")
    db.commit()


def _leverancier(db, naam="Groothandel", dag="1", voor="12:00", levertijd=2, categorie="Bier"):
    lev = db.execute("""INSERT INTO leveranciers (naam, actief, besteldagen, bestellen_voor, levertijd_dagen, aangemaakt_op)
                        VALUES (?, 1, ?, ?, ?, 'x')""", (naam, dag, voor, levertijd)).lastrowid
    _product(db, f"Proef van {naam}", leverancier=lev, categorie=categorie)
    return lev


def _winterstop(db, van, tot):
    db.executemany("INSERT INTO verkoop_uitzonderingen (datum, open, opmerking) VALUES (?, 0, 'Winterstop')",
                   [((van + timedelta(days=i)).isoformat(),) for i in range((tot - van).days + 1)])
    db.commit()


def _taak(db, titel, deadline, *mensen, soort="eigen", **velden):
    taak, fout = eigen_taken.maak_taak(db, titel, velden.pop("omschrijving", None), soort, deadline.isoformat(), list(mensen), False, "admin", **velden)
    assert not fout
    return taak


def _kort(doen):
    return {dag: [x["kort"] for x in items] for dag, items in sorted(doen.items())}


# ---------- Bestellen ----------


def test_het_laatste_bestelmoment_voor_een_feest(db):
    _leverancier(db)  # dinsdag voor 12.00 uur, twee dagen later binnen
    _leverancier(db, "Bierhuis", "3", None, 1)  # donderdag, de volgende dag binnen
    _leverancier(db, "Zonder vaste dag", "", None, 1)
    _leverancier(db, "Boodschappen", "3", None, 1, categorie="Keuken")
    _feest(db, "Bingo", date(2027, 1, 23), "20:00")  # een zaterdag
    doen = agenda_doen.te_doen(db, voorraad=True, beheerder=True, nu=NU)
    assert _kort(doen) == {"2027-01-19": ["Bingo"], "2027-01-21": ["Bingo"]}
    eerste, tweede = doen["2027-01-19"][0], doen["2027-01-21"][0]
    assert (eerste["soort"], eerste["tekst"], eerste["bij"]) == ("bestel", "Uiterlijk bestellen voor Bingo", "bij Groothandel (voor 12:00)")
    assert tweede["bij"] == "bij Bierhuis" and eerste["endpoint"] == "feest_detail" and eerste["anker"] == "bestellen"
    # Is dat moment voorbij, dan staat het er niet meer; en wie de voorraad niet doet, ziet geen bestellingen.
    assert _kort(agenda_doen.te_doen(db, voorraad=True, nu=datetime(2027, 1, 19, 12, 1))) == {"2027-01-21": ["Bingo"]}
    assert agenda_doen.te_doen(db, nu=NU) == {}


def test_twee_leveranciers_op_een_dag_is_een_karretje(db):
    _leverancier(db)
    _leverancier(db, "Bierhuis", "1", "17:00", 1)
    _feest(db, "Bingo", date(2027, 1, 23))
    doen = agenda_doen.te_doen(db, voorraad=True, nu=NU)
    assert [x["bij"] for x in doen["2027-01-19"]] == ["bij Groothandel (voor 12:00) en Bierhuis (voor 17:00)"] and len(doen) == 1
    assert doen["2027-01-19"][0]["endpoint"] == "bestellijst"  # de pagina van een feest is voor beheerders


def test_wat_al_geregeld_is_staat_er_niet_meer(db):
    _leverancier(db)
    feest = _feest(db, "Bingo", date(2027, 1, 23))
    feesten.zet_nodig(db, feest, "bestellen", False)
    assert agenda_doen.te_doen(db, voorraad=True, nu=NU) == {}
    feesten.zet_nodig(db, feesten.vind(db, feest["id"]), "bestellen", True)
    assert len(agenda_doen.te_doen(db, voorraad=True, nu=NU)) == 1
    db.execute("UPDATE evenementen SET besteld_op = '2026-12-20 10:00' WHERE id = ?", (feest["id"],))
    assert agenda_doen.te_doen(db, voorraad=True, nu=NU) == {}
    _feest(db, "Lunch", date(2027, 1, 30), soort="rustig")  # iets rustigs vraagt geen bestelling
    assert agenda_doen.te_doen(db, voorraad=True, nu=NU) == {}


def test_na_de_winterstop_ook_met_een_feest_ertussen(db):
    lev = _leverancier(db)
    _winterstop(db, date(2026, 12, 17), date(2027, 1, 12))
    borrel = _feest(db, "Nieuwjaarsborrel", date(2027, 1, 9))
    # Met de borrel erbij is er geen reeks van twee weken dicht: voor de bestellijst is dit geen stop, voor de kalender wel.
    assert [p["eerste_open"] for p in sluitperiode.perioden(db, NU.date(), met_feesten=False)] == [date(2027, 1, 13)]
    doen = agenda_doen.te_doen(db, voorraad=True, nu=NU)
    assert _kort(doen) == {"2027-01-05": ["Nieuwjaarsborrel", "na winterstop"]}
    herstart = doen["2027-01-05"][1]
    assert herstart["tekst"] == "Uiterlijk bestellen om na de winterstop weer open te gaan"
    assert herstart["bij"] == "bij Groothandel (voor 12:00), open vanaf woensdag 13 januari"
    # Wie na het vorige bestelmoment (dinsdag 29 december) besteld heeft, heeft dat voor de herstart gedaan.
    db.execute("DELETE FROM evenementen WHERE id = ?", (borrel["id"],))
    db.execute("INSERT INTO bestellingen (status, aangemaakt_op, leverancier_id) VALUES ('besteld', '2026-12-28 10:00', ?)", (lev,))
    assert len(agenda_doen.te_doen(db, voorraad=True, nu=datetime(2026, 12, 30, 9))) == 1
    db.execute("INSERT INTO bestellingen (status, aangemaakt_op, leverancier_id) VALUES ('besteld', '2026-12-30 10:00', ?)", (lev,))
    assert agenda_doen.te_doen(db, voorraad=True, nu=datetime(2026, 12, 30, 11)) == {}
    assert sluitperiode.herstarts(db, datetime(2027, 1, 14, 9), []) == []  # weer open: voorbij


def test_vlak_voor_de_datum_beginnen_met_zoeken_geeft_hetzelfde_moment():
    def vanaf_nu(lev, voor, nu):
        uit, vanaf = None, nu
        while (p := bestelvoorstel.bestelperiode(lev, vanaf)) is not None and p["levering"] <= voor:
            uit, vanaf = p["uiterst"], p["uiterst"] + timedelta(minutes=1)
        return uit

    for dagen in ("", "0", "1", "6", "0,3", "1,2,5"):
        for levertijd in (None, 0, 2, 9):
            lev = {"naam": "x", "besteldagen": dagen, "bestellen_voor": "12:00" if levertijd else None, "levertijd_dagen": levertijd}
            for verder in (-1, 0, 1, 5, 6, 7, 8, 13, 40, 170):
                voor = NU.date() + timedelta(days=verder)
                assert sluitperiode.laatste_bestelmoment(lev, voor, NU) == vanaf_nu(lev, voor, NU), (dagen, levertijd, verder)


# ---------- Taken ----------


@pytest.fixture
def mensen(db):
    for naam in ("bo", "cas"):
        _maak_vrijwilliger(db, naam, "voorraad")
    return {r["naam"]: r["id"] for r in db.execute("SELECT id, naam FROM gebruikers")}


def test_taken_met_een_einddatum(db, mensen):
    morgen, gisteren = VANDAAG + timedelta(days=1), VANDAAG - timedelta(days=1)
    _taak(db, "Koelkast schoonmaken", morgen, mensen["bo"], mensen["cas"], omschrijving="De grote")
    _taak(db, "Vlag ophangen", gisteren, mensen["cas"])
    checklist = _taak(db, "Sluiten", morgen, mensen["bo"], stappen="Licht uit\nDeur dicht")

    van_bo = agenda_doen.te_doen(db, mensen["bo"], voorraad=True)
    assert _kort(van_bo) == {morgen.isoformat(): ["Koelkast schoonmaken", "Sluiten"]}
    koelkast, sluiten = van_bo[morgen.isoformat()]
    assert (koelkast["soort"], koelkast["bij"], koelkast["te_laat"]) == ("taak", "De grote, samen met cas", False)
    assert koelkast["endpoint"] == "eigen_taak_openen" and koelkast["afronden"] == koelkast["kwargs"]["taak_id"]
    assert sluiten["kwargs"] == {"taak_id": checklist} and sluiten["afronden"] is None  # eerst de stappen
    te_laat = agenda_doen.te_doen(db, mensen["cas"])[gisteren.isoformat()][0]
    assert te_laat["te_laat"] and te_laat["bij"] == ""

    # Een beheerder ziet ook die van anderen, met wie het doet; afvinken doe je bij je eigen taken.
    van_admin = agenda_doen.te_doen(db, mensen["admin"], beheerder=True)
    assert van_admin[gisteren.isoformat()][0]["bij"] == "voor cas" and len(van_admin[morgen.isoformat()]) == 2
    assert van_admin[gisteren.isoformat()][0]["endpoint"] == "eigen_taken_pagina" and van_admin[gisteren.isoformat()][0]["afronden"] is None

    eigen_taken.rond_af(db, koelkast["afronden"], mensen["bo"], "bo")
    assert _kort(agenda_doen.te_doen(db, mensen["bo"])) == {morgen.isoformat(): ["Sluiten"]}


def test_een_terugkerende_taak_die_nog_niet_aan_de_beurt_is(db, mensen):
    straks = VANDAAG + timedelta(days=20)
    _taak(db, "Leidingen spoelen", straks, mensen["bo"], herhaling="2weken")
    assert db.execute("SELECT start_op FROM taken").fetchone()[0] > VANDAAG.isoformat()
    taak = agenda_doen.te_doen(db, mensen["bo"])[straks.isoformat()][0]
    assert taak["kort"] == "Leidingen spoelen" and taak["endpoint"] is None and taak["afronden"] is None


def test_staat_er_al_een_besteltaak_dan_niet_nog_een_karretje(db, mensen):
    _leverancier(db)
    feest = _feest(db, "Bingo", date(2027, 1, 23))
    besteldag = date(2027, 1, 19)
    feesten.zet_taak(db, feest["id"], "Bingo", date(2027, 1, 23), "Bestellen", agenda_doen.SOORT_BESTELLEN, besteldag, [mensen["bo"]], False, "admin")
    van_bo = agenda_doen.te_doen(db, mensen["bo"], voorraad=True, nu=NU)
    assert [(x["soort"], x["tekst"]) for x in van_bo[besteldag.isoformat()]] == [("bestel", "Bestellen")]
    assert _kort(agenda_doen.te_doen(db, mensen["cas"], voorraad=True, nu=NU)) == {besteldag.isoformat(): ["Bingo"]}  # die weet van niets


# ---------- Op de kalender ----------


def test_een_dag_waarop_je_iets_moet_doen_staat_op_de_kalender_en_in_de_lijst(db):
    _leverancier(db)
    _feest(db, "Bingo", date(2027, 1, 23))
    doen = agenda_doen.te_doen(db, voorraad=True, nu=NU)
    blad = bouw_maand(db, NU.date(), date(2027, 1, 1), doen)
    dag = next(d for w in blad["weken"] for d in w["dagen"] if d["datum"] == "2027-01-19")
    assert blad["doen"] == {"bestel"} and not dag["leeg"] and not dag["open"]
    assert dag["labels"] == [{"soort": "bestel", "tekst": "Bingo", "lang": "Uiterlijk bestellen voor Bingo", "bij": "bij Groothandel (voor 12:00)", "te_laat": False}]
    assert dag["voorlezen"].endswith("kantine dicht: te doen: Uiterlijk bestellen voor Bingo")
    lijst = {d["datum"] for w in bouw_agenda(db, date(2027, 1, 18), 7, doen=doen) for d in w["dagen"]}
    # De app vraagt er niet naar: daar blijft een lege dag weg.
    assert "2027-01-19" in lijst and "2027-01-19" not in {d["datum"] for w in bouw_agenda(db, date(2027, 1, 18), 7) for d in w["dagen"]}
    assert bouw_maand(db, NU.date(), date(2027, 1, 1))["doen"] == set()


def _dagkaart(html, dag):
    return " ".join(re.search(rf'<article class="ag-dag" id="dag-{dag.isoformat()}".*?</article>', html, re.S).group(0).split())


def test_op_de_pagina_vink_je_een_taak_meteen_af(client, db, mensen):
    dag = VANDAAG + timedelta(days=1)
    taak = _taak(db, "Koelkast schoonmaken", dag, mensen["bo"])
    _login(client, "bo")
    html = client.get(f"/agenda?dag={dag.isoformat()}").data.decode()
    kaart = _dagkaart(html, dag)
    assert "<span>Te doen</span>" in kaart and f'<a href="/taken/{taak}/openen">Koelkast schoonmaken</a>' in kaart
    assert '<span class="ag-label ag-taak"' in html and "taak</span>" in html.split('class="ag-uitleg"')[1]
    terug = re.search(r'name="terug" value="([^"]+)"[^>]*> <button type="submit" class="cs-tekstknop" aria-label="Koelkast schoonmaken is klaar"', kaart).group(1)
    resp = client.post(f"/taken/{taak}/afronden", data={"csrf_token": _csrf(client), "terug": terug.replace("&amp;", "&")})
    assert resp.headers["Location"].endswith(f"/agenda?dag={dag.isoformat()}#dag-{dag.isoformat()}")
    html = client.get(resp.headers["Location"]).data.decode()
    assert "Koelkast schoonmaken&#34; is klaar" in html and "Koelkast" not in _dagkaart(html, dag)


def test_een_beheerder_gaat_naar_de_bestelling_van_het_feest(ingelogde_client, db):
    _leverancier(db, dag=str(VANDAAG.weekday()), voor="23:59", levertijd=0)
    feest = _feest(db, "Bingo", VANDAAG + timedelta(days=9))
    besteldag = VANDAAG + timedelta(days=7)
    kaart = _dagkaart(ingelogde_client.get(f"/agenda?dag={besteldag.isoformat()}").data.decode(), besteldag)
    assert f'<a href="/feesten/{feest["id"]}#bestellen">Uiterlijk bestellen voor Bingo</a>' in kaart
    assert 'id="bestellen"' in ingelogde_client.get(f"/feesten/{feest['id']}").data.decode()
    # Ook als je naar een andere maand bladert, en op de takenpagina kom je bij de goede regel uit.
    assert "Uiterlijk bestellen voor Bingo" in ingelogde_client.get(f"/agenda?deel=maand&maand={besteldag.isoformat()[:7]}").data.decode()


def test_wie_de_voorraad_niet_doet_ziet_alleen_zijn_taken(client, db, mensen):
    _leverancier(db, dag=str(VANDAAG.weekday()), voor="23:59", levertijd=0)
    _feest(db, "Bingo", VANDAAG + timedelta(days=9))
    _maak_vrijwilliger(db, "gast", "kantine_tv")
    _taak(db, "Koelkast schoonmaken", VANDAAG + timedelta(days=1), mensen["bo"])
    _login(client, "gast")
    html = client.get("/agenda").data.decode()
    assert "Uiterlijk bestellen" not in html and "Koelkast" not in html
