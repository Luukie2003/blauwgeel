"""Het affiche van een feest op de kantine-tv (2.35.0): alleen wat is aangevinkt, met een ster die aftelt, en het verdwijnt vanzelf
als het feest voorbij is. Zie evenementen.op_tv, feestaffiche_slide in routes/kiosk/dia_gegevens.py en kiosk_feest.affiche."""

import re
from datetime import date, datetime, timedelta

import pytest
from conftest import stel_csrf_token_in as _csrf
from test_agenda_kalender import _dag, _evenement, _post
from test_app_api import app_client  # noqa: F401 (fixture)
from test_secties_rechten import _login, _maak_vrijwilliger
from test_seizoen_in_cijfers import _zet

import evenementen
import kiosk_feest
import kiosk_momenten
from database.migraties import KOLOM_MIGRATIES
from helpers.tijd import vandaag_amsterdam
from routes.kiosk.dia_gegevens import _bouw_slides
from routes.kiosk.gedeeld import dias_versie

VANDAAG = vandaag_amsterdam()
FEEST = date(2026, 12, 12)  # een zaterdag


def _slides(app, db, nu):
    """De affiches die op dat moment in de diashow zitten."""
    with app.test_request_context():
        return [s for s in _bouw_slides(db, nu) if s["type"] == "feestaffiche"]


def _namen(app, db, nu):
    return [" ".join(s["affiche"]["titel_regels"]) for s in _slides(app, db, nu)]


def _ms(*tijd):
    return kiosk_momenten.ms(datetime(*tijd))


# ---------- Wat er op de tv komt ----------


def test_zonder_vinkje_komt_een_feest_niet_op_de_tv(app, db):
    nummer = _evenement(db, FEEST, "Verjaardag", type="feest")
    assert db.execute("SELECT op_tv FROM evenementen WHERE id = ?", (nummer,)).fetchone()[0] == 0  # nieuw is altijd uit
    assert _slides(app, db, datetime(2026, 12, 1, 12, 0)) == []


def test_het_affiche_telt_de_nachtjes_af(app, db):
    _evenement(db, FEEST, "Kerstborrel", type="borrel", groep="UC", personen=90, begin_tijd="20:00", eind_tijd="01:00", op_tv=1)
    slide, = _slides(app, db, datetime(2026, 12, 1, 23, 59))
    a = slide["affiche"]
    assert (" ".join(a["titel_regels"]), a["dag"], a["tijd"]) == ("Kerstborrel", "zaterdag 12 december", "20:00 tot 01:00 uur")
    assert (a["boven"], a["groot"], a["is_getal"], a["onder"]) == ("nog", "11", True, ["nachtjes", "slapen"])
    assert slide["duur"] == 12 and slide["effect"] is None
    assert "UC" not in str(slide) and "90" not in str(a)  # voor wie het is en hoeveel er komen, hoeft niet iedereen te zien
    assert _slides(app, db, datetime(2026, 12, 2, 0, 0))[0]["affiche"]["groot"] == "10"  # na middernacht vanzelf een nachtje minder


def test_op_de_dag_zelf_met_confetti_en_weg_als_het_voorbij_is(app, db):
    _evenement(db, FEEST, "Jeugdtoernooi", type="toernooi", begin_tijd="09:00", eind_tijd="17:00", op_tv=1)
    slide, = _slides(app, db, datetime(2026, 12, 12, 16, 59))
    assert slide["affiche"]["groot"] == "Vandaag" and not slide["affiche"]["is_getal"] and slide["effect"] == "feest"
    assert slide["tot"] == _ms(2026, 12, 12, 17, 0)  # ook als de tv even geen verbinding heeft, houdt hij er dan mee op
    assert _slides(app, db, datetime(2026, 12, 12, 17, 0)) == [] == _slides(app, db, datetime(2026, 12, 13, 9, 0))


@pytest.mark.parametrize("tijden", [{"begin_tijd": "20:00", "eind_tijd": "02:00"}, {"begin_tijd": "20:00"}, {}])
def test_een_feest_tot_na_middernacht_of_zonder_eindtijd_hangt_er_tot_het_eind_van_de_dag(app, db, tijden):
    _evenement(db, FEEST, "Feest UC", op_tv=1, **tijden)
    assert _slides(app, db, datetime(2026, 12, 12, 23, 59))[0]["tot"] == _ms(2026, 12, 13)
    assert _slides(app, db, datetime(2026, 12, 13, 0, 0)) == []


def test_aftellen_in_nachtjes_of_in_dagen():
    zin = {(t, d): " ".join(filter(None, evenementen.aftellen(t, d).values())) for t in ("feest", "vergadering") for d in (0, 1, 2)}
    assert zin == {
        ("feest", 0): "Vandaag", ("feest", 1): "nog 1 nachtje slapen", ("feest", 2): "nog 2 nachtjes slapen",
        ("vergadering", 0): "Vandaag", ("vergadering", 1): "Morgen", ("vergadering", 2): "over 2 dagen",
    }


def test_hooguit_drie_affiches_de_eerste_voorop(app, db):
    for dag, naam in ((20, "Vier"), (12, "Een"), (15, "Drie"), (13, "Twee")):
        _evenement(db, date(2026, 12, dag), naam, op_tv=1)
    _evenement(db, date(2026, 12, 14), "Besloten")
    assert _namen(app, db, datetime(2026, 12, 1, 12, 0)) == ["Een", "Twee", "Drie"]
    assert _namen(app, db, datetime(2026, 12, 13, 12, 0)) == ["Twee", "Drie", "Vier"]


def test_een_lange_naam_past_en_de_dag_ook():
    lang = "Afscheidsreceptie van de voorzitter en opening nieuwe kleedkamers"
    a = kiosk_feest.affiche(lang, "donderdag 24 september", "", evenementen.aftellen("feest", 134))
    breedte, hoogte = kiosk_feest._AFFICHE_TITEL
    assert " ".join(a["titel_regels"]) == lang and 1 < len(a["titel_regels"]) <= 4
    assert max(kiosk_feest._maat(r) for r in a["titel_regels"]) * a["titel_vw"] <= breedte + 0.1
    assert len(a["titel_regels"]) * a["titel_vw"] * kiosk_feest._REGEL_TITEL <= hoogte + 0.1
    kort = kiosk_feest.affiche("Bingo", "vrijdag 1 mei", "", evenementen.aftellen("feest", 3))
    assert kort["titel_vw"] == kiosk_feest._MAX_AFFICHE and a["dag_vw"] < kort["dag_vw"] == kiosk_feest._MAX_DAG


# ---------- Op het scherm zelf ----------


def test_het_affiche_staat_in_de_diashow_en_de_tv_ververst_als_er_een_nachtje_af_is(app, client, db):
    _evenement(db, VANDAAG + timedelta(days=9), "Nieuwjaarsborrel", type="borrel", op_tv=1)
    html = client.get("/kiosk/scherm").get_data(as_text=True)
    dia = re.search(r'<section[^>]*slide-feestaffiche.*?</section>', html, re.S).group(0)
    assert "Nieuwjaarsborrel" in dia and re.search(r'<b class="getal">9</b><span>nachtjes</span><span>slapen</span>', dia)
    assert "data-tot=" in dia and "data-effect" not in dia
    nu = datetime.now().replace(hour=12)
    with app.test_request_context():
        versies = [dias_versie(db, _bouw_slides(db, nu + verder)) for verder in (timedelta(), timedelta(hours=1), timedelta(days=1))]
    assert versies[0] == versies[1] != versies[2]


def test_het_onderdeel_feesten_kan_uit_en_later_of_langer(ingelogde_client, app, db):
    _evenement(db, FEEST, "Kerstborrel", op_tv=1)
    nu = datetime(2026, 12, 1, 12, 0)
    kop = {"csrf_token": _csrf(ingelogde_client), "toon_sponsoren": "1"}
    ingelogde_client.post("/kiosk/scherm/instellingen", data={**kop, "toon_feesten": "1", "feesten_volgorde": "2", "feesten_duur_seconden": "20"})
    rij = db.execute("SELECT toon_feesten, feesten_volgorde, feesten_duur_seconden FROM kiosk_scherm_instellingen WHERE id = 1").fetchone()
    assert tuple(rij) == (1, 2, 20) and _slides(app, db, nu)[0]["duur"] == 20
    ingelogde_client.post("/kiosk/scherm/instellingen", data={**kop, "feesten_duur_seconden": "1"})
    assert _slides(app, db, nu) == []
    assert db.execute("SELECT feesten_duur_seconden FROM kiosk_scherm_instellingen WHERE id = 1").fetchone()[0] == 3  # nooit korter


def test_s_avonds_uit_houdt_ook_het_einde_van_het_feest_aan(ingelogde_client, app, db):
    _evenement(db, FEEST, "Lunch", type="eten", begin_tijd="12:00", eind_tijd="15:00", op_tv=1)
    _evenement(db, FEEST + timedelta(days=1), "Bingo", op_tv=1)
    ochtend = datetime(2026, 12, 12, 10, 0)
    ingelogde_client.post("/kiosk/scherm/avond", data={"csrf_token": _csrf(ingelogde_client), "avond_vanaf": "16:00", "avond_feesten": "on"})
    assert all("van" not in s for s in _slides(app, db, ochtend))
    ingelogde_client.post("/kiosk/scherm/avond", data={"csrf_token": _csrf(ingelogde_client), "avond_vanaf": "16:00"})
    lunch, bingo = _slides(app, db, ochtend)
    assert (lunch["van"], lunch["tot"]) == (_ms(2026, 12, 12, 6, 0), _ms(2026, 12, 12, 15, 0))
    assert (bingo["van"], bingo["tot"]) == (_ms(2026, 12, 12, 6, 0), _ms(2026, 12, 12, 16, 0))


def test_nieuwe_kolommen_staan_goed_voor_wie_al_een_scherm_heeft():
    nieuw = {kolom: soort for tabel, kolom, soort in KOLOM_MIGRATIES if tabel == "kiosk_scherm_instellingen" and "feesten" in kolom}
    assert nieuw["toon_feesten"].endswith("DEFAULT 1") and nieuw["avond_feesten"].endswith("DEFAULT 1")
    assert [soort for tabel, kolom, soort in KOLOM_MIGRATIES if (tabel, kolom) == ("evenementen", "op_tv")] == ["INTEGER NOT NULL DEFAULT 0"]


def test_de_zebra_en_de_diashow_pagina_kennen_het_onderdeel(app_client, ingelogde_client, db):  # noqa: F811
    blokken = {b["sleutel"]: b for b in app_client.get("/api/app/kantine-tv/dias").get_json()["blokken"]}
    assert blokken["toon_feesten"]["naam"] == "Feesten" and blokken["toon_feesten"]["aan"]
    assert "Er is nu geen feest aangevinkt." in ingelogde_client.get("/kiosk/diashow").get_data(as_text=True)
    _evenement(db, VANDAAG + timedelta(days=3), "Pubquiz", op_tv=1)
    assert "Nu op de tv: Pubquiz." in ingelogde_client.get("/kiosk/diashow").get_data(as_text=True)
    _zet(db, toon_feesten=0)
    assert "Aangevinkt: Pubquiz." in ingelogde_client.get("/kiosk/diashow").get_data(as_text=True)


# ---------- Het vinkje ----------


def _op_tv(db, nummer):
    return db.execute("SELECT op_tv FROM evenementen WHERE id = ?", (nummer,)).fetchone()[0]


def test_het_vinkje_op_het_affiche_van_de_agenda_en_bij_het_feest(ingelogde_client, db):
    nummer = _evenement(db, VANDAAG + timedelta(days=9), "Pubquiz", type="feest", klaargezet=1)
    url = f"/agenda/evenement/{nummer}/tv"
    for pagina in ("/agenda", f"/feesten/{nummer}"):
        form = re.search(rf'<form method="post" action="{url}".*?</form>', ingelogde_client.get(pagina).get_data(as_text=True), re.S).group(0)
        assert 'name="op_tv"' in form and " checked" not in form, pagina
    aan = _post(ingelogde_client, url, op_tv="1")
    assert aan.headers["Location"].endswith("/agenda") and _op_tv(db, nummer) == 1
    html = ingelogde_client.get("/agenda").get_data(as_text=True)
    assert "Het affiche van Pubquiz draait nu mee op de kantine-tv." in html
    assert re.search(rf'action="{url}".*? checked', html, re.S) and "<dt>Tv</dt><dd>affiche aangevinkt</dd>" in _dag(html, VANDAAG + timedelta(days=9))
    uit = ingelogde_client.post(url, data={"csrf_token": _csrf(ingelogde_client)})
    assert uit.headers["Location"].endswith(f"/feesten/{nummer}#affiche") and _op_tv(db, nummer) == 0
    assert "Het affiche van Pubquiz staat niet meer op de kantine-tv." in ingelogde_client.get("/agenda").get_data(as_text=True)


def test_de_melding_zegt_het_als_het_affiche_er_nog_niet_op_kan(ingelogde_client, db):
    for i in range(3):
        _evenement(db, VANDAAG + timedelta(days=i + 1), f"Eerder {i}", op_tv=1)
    nummer = _evenement(db, VANDAAG + timedelta(days=30), "Pubquiz")
    nu = datetime.combine(VANDAAG, datetime.min.time())
    _post(ingelogde_client, f"/agenda/evenement/{nummer}/tv", op_tv="1")
    assert "Er hangen al 3 affiches op de tv, dus Pubquiz komt erop zodra het eerste feest voorbij is." in ingelogde_client.get("/agenda").get_data(as_text=True)
    _zet(db, toon_feesten=0)
    assert evenementen.tv_bericht(db, nummer, nu) == (
        "Het vinkje staat aan, maar het onderdeel Feesten staat uit. Zet het aan bij Kantine-tv, Diashow.", "warning")
    voorbij = _evenement(db, VANDAAG - timedelta(days=1), "Bingo", op_tv=1)
    assert evenementen.tv_bericht(db, voorbij, nu) == ("Bingo is al voorbij. Het affiche komt dus niet meer op de kantine-tv.", "warning")
    weg = _post(ingelogde_client, "/agenda/evenement/99999/tv", op_tv="1")
    assert weg.status_code == 302 and "staat er niet (meer)" in ingelogde_client.get("/agenda").get_data(as_text=True)


def test_het_vinkje_in_het_formulier_van_de_agenda(ingelogde_client, db):
    dag = (VANDAAG + timedelta(days=9)).isoformat()
    velden = {"datum": dag, "soort": "druk", "groep": "", "op_tv_gevraagd": "1"}
    _post(ingelogde_client, "/prognose/evenement", naam="Pubquiz", op_tv="1", **velden)
    assert "Het affiche van Pubquiz draait nu mee op de kantine-tv." in ingelogde_client.get("/agenda").get_data(as_text=True)
    _post(ingelogde_client, "/prognose/evenement", naam="Verjaardag", **velden)
    pubquiz, verjaardag = (r["id"] for r in db.execute("SELECT id FROM evenementen ORDER BY id"))
    assert (_op_tv(db, pubquiz), _op_tv(db, verjaardag)) == (1, 0)
    # Wijzigen zonder dat het vinkje op de pagina stond (het nalopen, een oude pagina) laat het zoals het was.
    _post(ingelogde_client, f"/agenda/evenement/{pubquiz}", naam="Pubquiz", datum=dag, soort="druk", groep="")
    assert _op_tv(db, pubquiz) == 1
    ingelogde_client.get("/agenda")
    _post(ingelogde_client, f"/agenda/evenement/{pubquiz}", naam="Pubquiz", **velden)
    assert _op_tv(db, pubquiz) == 0
    assert "Het affiche van Pubquiz staat niet meer op de kantine-tv." in ingelogde_client.get("/agenda").get_data(as_text=True)


def test_alleen_wie_over_de_kantine_tv_gaat_krijgt_het_vinkje(client, db):
    nummer = _evenement(db, VANDAAG + timedelta(days=9), "Pubquiz", type="feest", op_tv=1)
    velden = {"naam": "Pubquiz", "datum": (VANDAAG + timedelta(days=9)).isoformat(), "soort": "druk", "groep": "", "op_tv_gevraagd": "1"}
    _maak_vrijwilliger(db, "voorraad", "voorraad")
    _login(client, "voorraad")
    html = client.get("/agenda").get_data(as_text=True)
    assert "op_tv_gevraagd" not in html and "Affiche op de kantine-tv" not in html and "Iets toevoegen" in html
    _post(client, f"/agenda/evenement/{nummer}/tv")
    _post(client, f"/agenda/evenement/{nummer}", **velden)
    assert _op_tv(db, nummer) == 1  # een ander kan het er niet afhalen
    _post(client, "/prognose/evenement", **{**velden, "naam": "Bingo", "op_tv": "1"})
    assert db.execute("SELECT op_tv FROM evenementen WHERE naam = 'Bingo'").fetchone()[0] == 0  # en er niets op zetten
    assert client.get(f"/kiosk/feesten/{nummer}/affiche").status_code == 302  # het voorbeeld hoort bij de kantine-tv
    client.get("/logout")
    _maak_vrijwilliger(db, "tv", "kantine_tv")
    _login(client, "tv")
    html = client.get("/agenda").get_data(as_text=True)
    assert "Affiche op de kantine-tv" in html and "Feest klaarzetten" not in html and "Iets toevoegen" not in html
    _post(client, f"/agenda/evenement/{nummer}/tv")
    assert _op_tv(db, nummer) == 0


def test_nog_een_keer_zet_het_nieuwe_feest_niet_meteen_op_de_tv(ingelogde_client, db):
    oud = _evenement(db, VANDAAG - timedelta(days=300), "Kerstborrel", type="borrel", klaargezet=1, op_tv=1, begin_tijd="20:00", eind_tijd="23:00")
    ingelogde_client.post("/feesten/nieuw", data={
        "csrf_token": _csrf(ingelogde_client), "naam": "Kerstborrel", "datum": (VANDAAG + timedelta(days=60)).isoformat(),
        "begin": "20:00", "einde": "23:00", "van": oud})
    nieuw = db.execute("SELECT id, op_tv FROM evenementen WHERE id != ?", (oud,)).fetchone()
    assert nieuw is not None and nieuw["op_tv"] == 0


def test_het_voorbeeld_laat_zien_hoe_het_op_de_tv_komt(ingelogde_client, db):
    nummer = _evenement(db, VANDAAG + timedelta(days=1), "Bingo & bier", type="feest", begin_tijd="20:00")
    html = ingelogde_client.get(f"/kiosk/feesten/{nummer}/affiche").get_data(as_text=True)
    assert "slide-feestaffiche actief" in html and "Bingo &amp; bier" in html and "vanaf 20:00 uur" in html
    assert re.search(r'<span>nog</span><b class="getal">1</b><span>nachtje</span><span>slapen</span>', html)
    assert ingelogde_client.get("/kiosk/feesten/99999/affiche").headers["Location"].endswith("/agenda")
