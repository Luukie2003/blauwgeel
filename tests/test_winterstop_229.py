"""De site weet van de winterstop (2.29.0): bestellijst, besteladvies, herinneringen, taken en 'te laat'-seintjes volgen
sluitperiode.bestelfasen."""

from datetime import date, datetime, timedelta

import pytest

import bestelvoorstel
import sluitperiode
import week_overzicht_mail
from helpers import bereken_week_overzicht, bestel_suggesties, bouw_taken
from helpers.kas import bereken_kassa_telling_status
from helpers.status import bereken_bestelling_status, bereken_frituurvet_status, bereken_laatste_telling_status
from leveranciers import vandaag_bestellen
from sluitperiode import HERSTART, STIL, VOOR
from tests.test_app_api import app_client  # noqa: F401

# De situatie van december 2026: woensdag altijd open, zaterdag alleen bij een thuiswedstrijd, Robertus op dinsdag tot
# 23.00 uur met levering op donderdag. Laatste wedstrijd 12 december, winterstop t/m 26 januari.
STOP_VAN, STOP_TOT = date(2026, 12, 16), date(2027, 1, 26)


def _dicht(db, van, tot):
    dag = van
    while dag <= tot:
        db.execute("INSERT OR REPLACE INTO verkoop_uitzonderingen (datum, open, opmerking) VALUES (?, 0, 'Winterstop')",
                   (dag.isoformat(),))
        dag += timedelta(days=1)
    db.commit()


def _leverancier(db, naam="Robertus", besteldagen="1", levertijd=2):
    lev = db.execute(
        "INSERT INTO leveranciers (naam, besteldagen, bestellen_voor, levertijd_dagen, actief, aangemaakt_op) VALUES (?, ?, '23:00', ?, 1, '2026-01-01 10:00')",
        (naam, besteldagen, levertijd),
    ).lastrowid
    db.commit()
    return lev


def _product(db, naam, voorraad, minimum, leverancier=None, vast=0):
    pid = db.execute(
        """INSERT INTO producten (naam, categorie, eenheid, voorraad, min_voorraad, bestel_hoeveelheid, verkoopprijs, actief,
               leverancier_id) VALUES (?, 'Bier', 'Fles', ?, ?, ?, 2, 1, ?)""",
        (naam, voorraad, minimum, vast, leverancier),
    ).lastrowid
    db.commit()
    return pid


@pytest.fixture
def winterstop(db):
    """(leverancier, product onder het minimum) in de situatie van december 2026."""
    db.execute("DELETE FROM producten")
    db.execute("UPDATE instellingen SET verkoopdagen = '2', verkoopdagen_wedstrijd = '5' WHERE id = 1")
    db.execute("INSERT INTO wedstrijden (team, datum, omschrijving, thuis) VALUES ('Blauw Geel 2', '2026-12-12', 'BG 2 - X', 1)")
    _dicht(db, STOP_VAN, STOP_TOT)
    lev = _leverancier(db)
    return lev, _product(db, "Hertog Jan Fles", 21, 200, lev)


def test_de_fasen_rond_de_winterstop(db, winterstop):
    lev, _ = winterstop

    def fase(moment):
        fasen = sluitperiode.bestelfasen(db, moment)
        return fasen and fasen["fasen"][lev]

    assert fase(datetime(2026, 12, 1, 10)) is None  # nog een gewone week
    assert fase(datetime(2026, 12, 5, 10)) == VOOR  # dinsdag de 8e is de laatste die voor de stop binnenkomt
    assert fase(datetime(2026, 12, 8, 22)) == VOOR
    assert fase(datetime(2026, 12, 9, 10)) == STIL  # wat je nu bestelt, komt pas op de 17e
    assert fase(datetime(2026, 12, 16, 10)) == STIL
    assert fase(datetime(2027, 1, 12, 22)) == STIL  # op de 19e kan het ook nog
    assert fase(datetime(2027, 1, 13, 9)) == HERSTART
    assert fase(datetime(2027, 1, 20, 9)) == HERSTART  # te laat voor de 27e, maar dan juist
    assert fase(datetime(2027, 1, 27, 9)) is None  # weer open


def test_de_melding_noemt_de_goede_dagen(db, winterstop):
    fasen = sluitperiode.bestelfasen(db, datetime(2026, 12, 16, 10))
    assert fasen["stil"] and fasen["dicht"] and fasen["naam"] == "Winterstop"
    assert fasen["vanaf"] == date(2027, 1, 13)
    assert fasen["uiterlijk"] == [("Robertus", "di 19-01 23:00")]
    kop, tekst = sluitperiode.melding(fasen)
    assert kop == "Winterstop: je hoeft nu niets te bestellen"
    assert "dicht tot woensdag 27 januari" in tekst and "Vanaf woensdag 13 januari staat hier" in tekst
    assert "Uiterlijk bestellen: Robertus (di 19-01 23:00)" in tekst
    # Vlak voor de stop, en bij de herstart.
    kop, tekst = sluitperiode.melding(sluitperiode.bestelfasen(db, datetime(2026, 12, 5, 10)))
    assert kop == "Winterstop na zaterdag 12 december" and "minimum telt even niet mee" in tekst
    kop, _ = sluitperiode.melding(sluitperiode.bestelfasen(db, datetime(2027, 1, 14, 10)))
    assert kop == "Bestellen voor de herstart op woensdag 27 januari"
    assert sluitperiode.melding(None) is None


def test_de_stop_blijft_staan_tot_hij_voorbij_is(db, winterstop):
    """In de laatste twee weken was de rest van de stop korter dan 14 dagen, en dan verdween het hele plan."""
    for dag in (date(2026, 12, 20), date(2027, 1, 13), date(2027, 1, 14), date(2027, 1, 26)):
        p, = sluitperiode.perioden(db, dag)
        assert (p["van"], p["tot"], p["eerste_open"], p["laatste_open"]) == (
            date(2026, 12, 13), STOP_TOT, date(2027, 1, 27), None)
    assert sluitperiode.perioden(db, date(2027, 1, 27)) == []


def test_de_bestellijst_is_leeg_tijdens_de_stop(db, winterstop):
    _, pid = winterstop
    los = _product(db, "Zonder leverancier", 1, 10)

    def op_de_lijst(moment):
        return [p["id"] for p in bestel_suggesties(db, moment)]

    assert sorted(op_de_lijst(datetime(2026, 12, 1, 10))) == sorted([pid, los])
    assert op_de_lijst(datetime(2026, 12, 8, 10)) == []  # vlak ervoor telt het minimum niet
    assert op_de_lijst(datetime(2026, 12, 16, 10)) == []
    assert op_de_lijst(datetime(2027, 1, 13, 10)) == [pid]
    # Zonder vaste besteldagen: tien dagen van tevoren.
    assert sorted(op_de_lijst(datetime(2027, 1, 17, 10))) == sorted([pid, los])


def test_het_advies_volgt_de_stop(db, winterstop):
    lev, pid = winterstop
    vast = _product(db, "Coca Cola", 5, 20, lev, vast=48)
    product = db.execute("SELECT * FROM producten WHERE id = ?", (pid,)).fetchone()

    def advies(moment, welk=pid):
        return bestelvoorstel.adviezen(db, moment)["producten"][welk]

    assert advies(datetime(2026, 12, 1, 10))["advies_stuks"] == 179  # tot het minimum
    assert advies(datetime(2026, 12, 8, 10))["advies_stuks"] == 0
    assert advies(datetime(2026, 12, 16, 10))["advies_stuks"] == 0
    herstart = advies(datetime(2027, 1, 13, 10))
    assert herstart["advies_stuks"] == 179 and herstart["dagen"] == 28  # tot twee weken na de opening
    assert advies(datetime(2027, 1, 13, 10), vast)["advies_stuks"] == 48

    blok = bestelvoorstel.voor_product(db, product, datetime(2026, 12, 16, 10))
    assert blok["fase"] == STIL and blok["advies_eenheden"] == 0
    assert "nu niets bestellen" in blok["stop_uitleg"] and "27 januari" in blok["stop_uitleg"]
    assert bestelvoorstel.voor_product(db, product, datetime(2026, 12, 1, 10))["stop_uitleg"] is None


def test_het_plan_heeft_hetzelfde_aantal_als_de_bestellijst(db, winterstop):
    lev, pid = winterstop
    vast = _product(db, "Coca Cola", 5, 20, lev, vast=48)
    nu = datetime(2027, 1, 13, 10)
    periode, = sluitperiode.perioden(db, nu.date())
    plan = {p["id"]: p["herstart"] for p in sluitperiode.plan(db, periode, nu)["producten"]}
    adviezen = bestelvoorstel.adviezen(db, nu)["producten"]
    assert plan == {p: adviezen[p]["advies_eenheden"] for p in (pid, vast)} == {pid: 179, vast: 48}


def test_geen_herinnering_om_niets_te_bestellen(db, winterstop):
    momenten = bestelvoorstel.bestelmomenten(db, datetime(2026, 12, 16, 10), dagen=40)
    # Alleen de 19e januari telt; de dinsdagen ervoor hoeft er niets. Op de 26e komt het te laat voor de opening.
    assert [m["uiterst"] for m in momenten] == ["2027-01-19 23:00"]
    assert [m["uiterst"] for m in bestelvoorstel.bestelmomenten(db, datetime(2026, 12, 1, 10))] == [
        "2026-12-01 23:00", "2026-12-08 23:00"]


def test_vandaag_bestellen_alleen_als_het_nodig_is(db, winterstop):
    def vandaag(moment):
        return [(lev["naam"], n, fase) for lev, n, fase in
                vandaag_bestellen(db, moment.date(), sluitperiode.bestelfasen(db, moment))]

    assert vandaag(datetime(2026, 12, 1, 10)) == [("Robertus", 1, None)]
    assert vandaag(datetime(2026, 12, 8, 10)) == [("Robertus", 1, VOOR)]  # de laatste keer
    assert vandaag(datetime(2026, 12, 22, 10)) == []
    assert vandaag(datetime(2027, 1, 19, 10)) == [("Robertus", 1, HERSTART)]


def test_even_open_tussen_twee_stops(db, winterstop):
    """Een nieuwjaarsfeest in de stop: daarvoor hoeft niet alles tot het minimum aangevuld te worden."""
    lev, _ = winterstop
    db.execute("UPDATE verkoop_uitzonderingen SET open = 1 WHERE datum = '2027-01-09'")
    db.commit()
    nu = datetime(2027, 1, 4, 10)  # di 5 januari bestellen, do 7 januari binnen
    assert [p["eerste_open"] for p in sluitperiode.perioden(db, nu.date())] == [date(2027, 1, 9), date(2027, 1, 27)]
    fasen = sluitperiode.bestelfasen(db, nu)
    assert fasen["fasen"][lev] == VOOR and fasen["dicht"] and fasen["weer_open"] == date(2027, 1, 9)
    assert sluitperiode.melding(fasen)[0] == "Winterstop na zaterdag 9 januari"
    # Na de 5e komt een bestelling pas op de 14e binnen: dan is hij weer dicht, dus die is ook niet voor de herstart.
    fasen = sluitperiode.bestelfasen(db, datetime(2027, 1, 7, 10))
    assert fasen["stil"] and fasen["vanaf"] == date(2027, 1, 13)
    assert "De laatste dag open is zaterdag 9 januari" in sluitperiode.melding(fasen)[1]
    assert sluitperiode.bestelfasen(db, datetime(2027, 1, 13, 10))["fasen"][lev] == HERSTART


def test_zonder_stop_kost_het_bijna_niets(db):
    """Buiten een stop wordt de kalender niet gelezen: één vraag aan de database."""
    vragen = []
    db.set_trace_callback(vragen.append)
    assert sluitperiode.bestelfasen(db, datetime(2026, 10, 1, 10)) is None
    db.set_trace_callback(None)
    assert len(vragen) == 1
    # Ver weg speelt hij ook nog niet.
    _dicht(db, STOP_VAN, STOP_TOT)
    assert sluitperiode.bestelfasen(db, datetime(2026, 10, 1, 10)) is None


def test_zomerstop_heet_zomerstop(db):
    assert sluitperiode.naam({"van": date(2027, 6, 14)}) == "Zomerstop"
    assert sluitperiode.naam({"van": date(2027, 12, 20)}) == "Winterstop"
    assert sluitperiode.naam({"van": date(2027, 4, 1)}) == "Sluitperiode"


# ---------- De pagina's ----------


def _tijd(dagen_terug, uur=17):
    return (datetime.now() - timedelta(days=dagen_terug)).replace(hour=uur, minute=0).strftime("%Y-%m-%d %H:%M")


@pytest.fixture
def nu_dicht(db):
    """De kantine is sinds tien dagen dicht en dat blijft nog een dikke maand zo."""
    db.execute("DELETE FROM producten")
    vandaag = datetime.now().date()
    _dicht(db, vandaag - timedelta(days=10), vandaag + timedelta(days=35))
    lev = _leverancier(db)
    pid = _product(db, "Hertog Jan Fles", 21, 200, lev)
    t = db.execute("INSERT INTO tellingen (datum, naam) VALUES (?, 'Luuk')", (_tijd(11),)).lastrowid
    db.execute("""INSERT INTO telling_regels (telling_id, product_id, voorraad_voor, geteld_aantal, verkocht, verkoopprijs)
                  VALUES (?, ?, 21, 21, 0, 2)""", (t, pid))
    db.execute("INSERT INTO kassa_tellingen (datum, naam, afgesloten, geteld_bedrag) VALUES (?, 'Luuk', 1, 80)", (_tijd(11),))
    db.execute("UPDATE instellingen SET kassalade_stand = 80 WHERE id = 1")  # er zit geld in de la, anders is hij leeg
    db.execute("INSERT INTO frituurvet_vervangingen (datum, naam) VALUES (?, 'Luuk')", (_tijd(20),))
    db.execute("INSERT INTO bestellingen (status, aangemaakt_op, ontvangen_op) VALUES ('ontvangen', ?, ?)", (_tijd(16), _tijd(14)))
    db.commit()
    return pid


def test_niets_is_te_laat_tijdens_de_stop(db, nu_dicht):
    telling = bereken_laatste_telling_status(db)
    assert telling["ok"] and telling["dagen_geleden"] == 11
    assert bereken_kassa_telling_status(db)["status"] == "groen"
    assert bereken_bestelling_status(db)["status"] == "rust"
    vet = bereken_frituurvet_status(db)
    assert vet["ok"] and vet["stop"]
    titels = [t["titel"] for t in bouw_taken(db, "beheerder", None)]
    assert not [t for t in titels if "minimum" in t or "tellen" in t or "vet" in t.lower() or "bestellen" in t.lower()], titels


def test_wel_te_laat_als_er_na_de_telling_nog_open_was(db, nu_dicht):
    """Geteld voor de laatste dag open: dan is er wel verkocht, en klopt de voorraad niet."""
    db.execute("UPDATE tellingen SET datum = ?", (_tijd(25),))
    db.execute("UPDATE kassa_tellingen SET datum = ?", (_tijd(25),))
    db.commit()
    assert not bereken_laatste_telling_status(db)["ok"]
    assert bereken_kassa_telling_status(db)["status"] == "rood"


def test_het_overzicht_tijdens_de_stop(ingelogde_client, nu_dicht):
    html = ingelogde_client.get("/").data.decode()
    assert "Winterstop" in html or "Zomerstop" in html or "Sluitperiode" in html
    assert "je hoeft nu niets te bestellen" in html and "weer open op" in html
    assert "onder het minimum, hoeft nu niet" in html
    assert "Te laat" not in html
    assert "Bekijk de 1 product onder het minimum" in html and "Hertog Jan Fles" in html


def test_bestellijst_en_prognose_tijdens_de_stop(ingelogde_client, nu_dicht):
    for pad in ("/bestellijst", "/bestellijst/nalopen"):
        html = ingelogde_client.get(pad).data.decode()
        assert "je hoeft nu niets te bestellen" in html, pad
        assert 'href="/prognose/winterstop"' in html, pad
    assert "Er hoeft nu niets besteld te worden" in ingelogde_client.get("/bestellijst/nalopen").data.decode()
    advies = ingelogde_client.get("/bestellijst/prognose").get_json()
    assert advies["producten"] == {} and advies["extra"] == []


def test_de_handterminal_tijdens_de_stop(app_client, nu_dicht):  # noqa: F811
    start = app_client.get("/api/app/start").get_json()
    assert start["laag"] == 0 and start["bestelmomenten"] == []
    assert start["telling"]["ok"] and start["frituurvet"]["ok"]
    assert app_client.get("/api/app/bestellijst").get_json()["bestellen"] == []


def test_zelf_iets_op_de_lijst_zetten_kan_gewoon(ingelogde_client, db, nu_dicht):
    product = db.execute("SELECT * FROM producten WHERE id = ?", (nu_dicht,)).fetchone()
    blok, tekst = bestelvoorstel.zet_op_bestellijst(db, product, "Luuk")
    assert blok["gekozen"] == 1 and "staat bij Voorgesteld" in tekst
    assert "Hertog Jan Fles" in ingelogde_client.get("/bestellijst/nalopen").data.decode()


def test_weekmail_tijdens_de_stop(db, nu_dicht):
    overzicht = bereken_week_overzicht(db)
    assert overzicht["onder_minimum"] == []
    tekst = week_overzicht_mail.bouw_mailtekst(overzicht)
    assert "je hoeft nu niets te bestellen" in tekst and "niets onder het minimum" not in tekst


def test_winterstoppagina_als_hij_al_bezig_is(ingelogde_client, db, nu_dicht):
    vandaag = datetime.now().date()
    tellingen = [vandaag - timedelta(days=7 * i) for i in range(10, 1, -1)]
    for dag in tellingen:
        t = db.execute("INSERT INTO tellingen (datum, naam) VALUES (?, 'x')", (f"{dag} 12:00",)).lastrowid
        db.execute("""INSERT INTO telling_regels (telling_id, product_id, voorraad_voor, geteld_aantal, verkocht, verkoopprijs)
                      VALUES (?, ?, 60, 21, 39, 2)""", (t, nu_dicht))
    db.commit()
    html = ingelogde_client.get("/prognose/winterstop/resultaat").data.decode()
    assert "Bestellen voor de herstart" in html and "Kijk de datum na" in html
    assert "vóór de stop" not in html and "v&oacute;&oacute;r de stop" not in html and "actie" not in html
    assert "Dicht t/m" in ingelogde_client.get("/prognose/winterstop").data.decode()
    # De prognose zelf: geen tabel vol nullen, wel wat er geleerd is.
    html = ingelogde_client.get("/prognose/resultaat?dagen=7").data.decode()
    assert "is de kantine dicht: er wordt niets verkocht" in html and "Wat het systeem heeft geleerd" in html
    assert "Drukste dag" not in html and "pas vanaf nu bewaard" not in html


def test_gewone_week_blijft_zoals_het_was(ingelogde_client, db):
    db.execute("DELETE FROM producten")
    _product(db, "Hertog Jan Fles", 21, 200, _leverancier(db))
    html = ingelogde_client.get("/").data.decode()
    assert "1 product onder het minimum" in html and "hoeft nu niet" not in html
    assert "om na te lopen" in ingelogde_client.get("/bestellijst").data.decode()
