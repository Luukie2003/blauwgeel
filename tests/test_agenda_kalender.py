"""De nieuwe agenda (2.34.0): een kalender per maand met het eerstvolgende feest erboven, bij elk evenement voor wie het was (uit
een lijst met eerder gebruikte namen), en evenementen wijzigen op de agenda zelf."""

import re
from datetime import date, timedelta

import pytest
from conftest import stel_csrf_token_in as _csrf
from test_secties_rechten import _login, _maak_vrijwilliger

import evenementen
import feesten
from activiteiten import begin_dag, bouw_maand, kies_maand, seizoensbalk
from database.migraties import _m10_feesten_met_tijden_zijn_klaargezet
from helpers.tijd import vandaag_amsterdam
from voorspelling.basis import lees_kalender

VANDAAG = vandaag_amsterdam()
DEC = date(2026, 12, 1)
AJAX = {"X-Requested-With": "fetch"}


def _evenement(db, dag, naam, **velden):
    velden = {"datum": dag.isoformat(), "naam": naam, "soort": "druk", "aangemaakt_op": "x", **velden}
    nummer = db.execute(f"INSERT INTO evenementen ({', '.join(velden)}) VALUES ({', '.join('?' * len(velden))})", tuple(velden.values())).lastrowid
    db.commit()
    return nummer


def _wedstrijd(db, dag, tijd, team, thuis=1, afgelast=0):
    ploegen = (f"Blauw Geel'15 {team}", "Gasten 1")
    nummer = db.execute("INSERT INTO wedstrijden (team, datum, tijd, omschrijving, thuis, afgelast) VALUES (?, ?, ?, ?, ?, ?)",
                        (ploegen[0], dag.isoformat(), tijd, "-".join(ploegen if thuis else ploegen[::-1]), thuis, afgelast)).lastrowid
    db.commit()
    return nummer


def _winterstop(db, van, tot):
    db.executemany("INSERT INTO verkoop_uitzonderingen (datum, open, opmerking) VALUES (?, 0, 'Winterstop')",
                   [((van + timedelta(days=i)).isoformat(),) for i in range((tot - van).days + 1)])
    db.commit()


def _post(client, url, headers=None, **velden):
    return client.post(url, data={"csrf_token": _csrf(client), "terug": "agenda", **velden}, headers=headers or {})


def _dag(html, dag):
    """Het stuk van de pagina over één dag (het paneel naast de kalender)."""
    return re.search(rf'<article class="ag-dag" id="dag-{dag.isoformat()}".*?</article>', html, re.S).group(0)


# ---------- Voor wie ----------


def test_wat_voor_iets_het_is_volgt_uit_de_naam():
    namen = {"Kerstborrel": "borrel", "Jeugdtoernooi": "toernooi", "UC Lunch": "eten", "Feest UC": "feest", "Verhuur zaal, feest": "verhuur",
             "ALV": "vergadering", "120 man supporters": None}
    assert {naam: evenementen.raad_type(naam) for naam in namen} == namen
    assert evenementen.voor_tekst("UC") == "voor UC" and evenementen.voor_tekst("De hele club") == "voor de hele club"
    assert evenementen.voor_tekst(None) == ""


def test_de_keuzelijst_heeft_de_eerder_gebruikte_namen_met_de_vaakst_gebruikte_bovenaan(ingelogde_client, db):
    for i, groep in enumerate(("Dames 1", "UC", "UC", None, "De hele club")):
        _evenement(db, VANDAAG - timedelta(days=i + 1), f"Feest {i}", groep=groep)
    keuzes = evenementen.voor_wie_keuzes(db)
    assert keuzes["iedereen"] == "De hele club" and [k["naam"] for k in keuzes["eerder"]] == ["UC", "Dames 1"]
    for pagina in ("/agenda", "/feesten/nieuw"):
        lijst = re.search(r'<select[^>]*name="groep".*?</select>', ingelogde_client.get(pagina).data.decode(), re.S).group(0)
        assert re.findall(r'<option value="([^"]+)"', lijst)[:4] == ["__nieuw__", "De hele club", "UC", "Dames 1"], pagina


def test_teams_met_een_gekoppelde_agenda_staan_ook_in_de_lijst_tot_je_ze_gebruikt(ingelogde_client, db):
    for i, team in enumerate(("Blauw Geel'15 1", "Blauw Geel'15 VR1")):
        db.execute("INSERT INTO agenda_feeds (url, team) VALUES (?, ?)", (f"https://sportlink.test/{i}", team))
    _evenement(db, VANDAAG - timedelta(days=2), "Lunch", groep="Blauw Geel'15 VR1")
    keuzes = evenementen.voor_wie_keuzes(db)
    assert [k["naam"] for k in keuzes["eerder"]] == ["Blauw Geel'15 VR1"] and keuzes["teams"] == ["Blauw Geel'15 1"]
    lijst = re.search(r'<select[^>]*name="groep".*?</select>', ingelogde_client.get("/agenda").data.decode(), re.S).group(0)
    assert re.search(r'<optgroup label="Teams">\s*<option value="Blauw Geel&#39;15 1">', lijst) and lijst.count("VR1</option>") == 1


def test_een_nieuwe_naam_typen_en_een_bekende_naam_houdt_zijn_schrijfwijze(ingelogde_client, db):
    dag = (VANDAAG + timedelta(days=5)).isoformat()
    _post(ingelogde_client, "/prognose/evenement", datum=dag, naam="Pubquiz", soort="druk", groep="__nieuw__", groep_nieuw=" Dames  1 ")
    _post(ingelogde_client, "/prognose/evenement", datum=dag, naam="Bingo", soort="druk", groep="__nieuw__", groep_nieuw="dames 1")
    _post(ingelogde_client, "/prognose/evenement", datum=dag, naam="Diner dames 1", soort="rustig", groep="")  # staat in de naam
    assert [r[0] for r in db.execute("SELECT groep FROM evenementen ORDER BY id")] == ["Dames 1"] * 3


def test_voor_wie_het_was_vul_je_achteraf_in(ingelogde_client, db):
    dag = VANDAAG - timedelta(days=3)
    nummer = _evenement(db, dag, "Feestavond", personen=80)  # zonder aantal vraagt hij daar ook naar: test_evenement_personen
    _evenement(db, VANDAAG - timedelta(days=80), "Lang geleden")
    html = ingelogde_client.get("/agenda").data.decode()
    vraag = re.search(r'id="verkocht-vraag".*?</section>', html, re.S).group(0)
    assert "Voor wie was Feestavond?" in vraag and "Lang geleden" not in vraag

    url = f"/agenda/evenement/{nummer}/voor-wie"
    assert _post(ingelogde_client, url, AJAX, groep="").get_json()["ok"] is False
    antwoord = _post(ingelogde_client, url, AJAX, groep="__nieuw__", groep_nieuw="UC").get_json()
    assert antwoord == {"ok": True, "melding": "Feestavond was voor UC.", "naam": "UC", "tekst": "voor UC"}
    html = ingelogde_client.get("/agenda").data.decode()
    assert 'id="verkocht-vraag"' not in html and f'<td data-wie-cel="{nummer}">UC</td>' in html

    # Zonder JavaScript kom je terug bij die dag
    resp = _post(ingelogde_client, url, groep="De hele club", maand=dag.isoformat()[:7])
    assert resp.headers["Location"].endswith(f"#dag-{dag.isoformat()}")
    assert db.execute("SELECT groep FROM evenementen WHERE id = ?", (nummer,)).fetchone()[0] == "De hele club"


def test_twee_schrijfwijzen_samenvoegen(ingelogde_client, db):
    for groep in ("UC", "UC", "Uitgaanscommissie"):
        _evenement(db, VANDAAG - timedelta(days=2), "Feest", groep=groep)
    assert "Uitgaanscommissie en UC zijn nu samen UC" in ingelogde_client.get(
        _post(ingelogde_client, "/agenda/naam", oud="Uitgaanscommissie", nieuw="uc").headers["Location"]).data.decode()
    assert evenementen.bekende_groepen(db) == ["UC"]
    assert evenementen.hernoem(db, "UC", "Uitgaanscommissie") == ("Uitgaanscommissie", 3, False)
    assert evenementen.hernoem(db, "UC", "Bestuur")[1] == 0  # bestaat niet meer
    assert evenementen.per_naam(db, VANDAAG) == [
        {"naam": "Uitgaanscommissie", "keer": 3, "laatst": (VANDAAG - timedelta(days=2)).isoformat(), "straks": 0}]


# ---------- De kalender ----------


def test_een_maand_in_hele_weken_met_de_winterstop_als_band(db):
    _winterstop(db, date(2026, 12, 17), date(2027, 1, 12))
    _evenement(db, date(2026, 12, 23), "Kerstborrel", groep="UC")
    blad = bouw_maand(db, date(2026, 12, 29), DEC)
    assert blad["naam"] == "december 2026" and blad["vorige"]["iso"] == "2026-11" and blad["volgende"]["iso"] == "2027-01" and blad["nu"]
    assert [w["week"] for w in blad["weken"]] == [49, 50, 51, 52, 53] and all(len(w["dagen"]) == 7 for w in blad["weken"])
    dagen = {d["datum"]: d for w in blad["weken"] for d in w["dagen"]}
    assert min(dagen) == "2026-11-30" and dagen["2026-11-30"]["andere_maand"] and not dagen["2026-12-01"]["andere_maand"]
    assert [w["banden"] for w in blad["weken"][:2]] == [[], []]
    assert blad["weken"][2]["banden"] == [{"van": 4, "tot": 7, "tekst": "Winterstop", "begint": True, "eindigt": False}]
    assert blad["weken"][4]["banden"] == [{"van": 1, "tot": 7, "tekst": "Winterstop", "begint": False, "eindigt": False}]  # loopt door
    kerst = dagen["2026-12-23"]
    assert kerst["open"] and kerst["labels"] == [{"soort": "druk", "tekst": "Kerstborrel", "bij": "voor UC"}]  # een woensdag, geen training
    assert dagen["2026-12-09"]["labels"] == [{"soort": "training", "tekst": "training"}]
    assert "voor UC" in kerst["voorlezen"] and kerst["wanneer"] == "6 dagen geleden"


def test_een_woensdag_in_de_winterstop_is_ook_voor_de_prognose_geen_training(db):
    woensdag = date(2026, 12, 23)
    assert lees_kalender(db, woensdag, woensdag)[woensdag]["training"] is True
    _winterstop(db, woensdag, woensdag + timedelta(days=1))
    _evenement(db, woensdag, "Kerstborrel")
    dag = lees_kalender(db, woensdag, woensdag)[woensdag]
    assert dag["open"] is True and dag["evenementen"] == 1 and dag["training"] is False


def test_welke_maand_en_dag_er_openstaan(db):
    vandaag = date(2026, 12, 29)
    assert kies_maand(None, None, vandaag) == DEC and kies_maand("2027-02", None, vandaag) == date(2027, 2, 1)
    assert kies_maand("onzin", None, vandaag) == DEC and kies_maand("1999-01", None, vandaag) == DEC
    assert kies_maand("2027-02", date(2027, 3, 5), vandaag) == date(2027, 3, 1)  # een aangewezen dag wint
    _evenement(db, date(2027, 2, 13), "Carnaval")
    februari = bouw_maand(db, vandaag, date(2027, 2, 1))
    assert begin_dag(februari, None, vandaag) == date(2027, 2, 13) and begin_dag(februari, date(2027, 2, 3), vandaag) == date(2027, 2, 3)
    assert begin_dag(bouw_maand(db, vandaag, DEC), None, vandaag) == vandaag
    balk = seizoensbalk(db, date(2027, 2, 1), vandaag)
    assert [m["kort"] for m in balk["maanden"]][:2] == ["jul", "aug"] and len(balk["maanden"]) == 12
    assert [(m["iso"], m["aantal"]) for m in balk["maanden"] if m["aantal"]] == [("2027-02", 1)]


def test_bladeren_haalt_alleen_de_maand_op(ingelogde_client, db):
    straks = (VANDAAG.replace(day=1) + timedelta(days=70)).replace(day=10)
    _evenement(db, straks, "Bingo")
    html = ingelogde_client.get(f"/agenda?deel=maand&maand={straks:%Y-%m}").data.decode()
    assert "<html" not in html and 'id="ag-kalender"' in html and 'id="ag-dagen"' in html and "Bingo" in _dag(html, straks)
    assert "Instellen" not in html and 'id="toevoegen"' not in html


def test_elke_dag_staat_er_maar_een_keer(ingelogde_client, db):
    db.execute("INSERT INTO tellingen (datum, naam) VALUES (?, 'Test')", ((VANDAAG - timedelta(days=40)).strftime("%Y-%m-%d 10:00"),))
    for i in range(-35, 28, 7):
        _evenement(db, VANDAAG + timedelta(days=i), f"Feest {i}")
    html = ingelogde_client.get("/agenda?dagen=28").data.decode()
    ids = re.findall(r'\sid="([^"]+)"', html)
    assert sorted(i for i in set(ids) if ids.count(i) > 1) == []
    for i in range(-35, 28, 7):  # ook een dag buiten deze maand is er een om aan te klikken
        assert f"Feest {i}" in _dag(html, VANDAAG + timedelta(days=i))


# ---------- Bovenaan: wat er als eerste aankomt (2.36.0) ----------


def _straks(client, wat):
    """Het vak bovenaan met de volgende thuiswedstrijd ('thuis') of het volgende evenement ('evenement'), of None."""
    gevonden = re.search(rf'<section class="ag-straks-{wat}".*?</section>', client.get("/agenda").data.decode(), re.S)
    return gevonden and gevonden.group(0)


@pytest.mark.parametrize("over, tekst", [(0, "vandaag"), (1, "morgen"), (9, "over 9 dagen")])
def test_het_volgende_evenement_staat_bovenaan(ingelogde_client, db, over, tekst):
    _evenement(db, VANDAAG + timedelta(days=over), "Kerstborrel", groep="UC", begin_tijd="20:00", eind_tijd="01:00", personen=80)
    _evenement(db, VANDAAG + timedelta(days=over), "Lunch", soort="rustig")  # iets rustigs is geen feest
    _evenement(db, VANDAAG + timedelta(days=20), "Carnaval")
    vak = _straks(ingelogde_client, "evenement")
    assert ">Kerstborrel</a>" in vak and "20:00 tot 01:00, voor UC, 80 mensen" in vak and f"<span>{tekst}</span>" in vak
    assert "Daarna:" in vak and "Carnaval op" in vak and "Lunch" not in vak


def test_de_volgende_thuiswedstrijd_staat_bovenaan(ingelogde_client, db):
    _wedstrijd(db, VANDAAG + timedelta(days=2), "12:00", "3", afgelast=1)
    _wedstrijd(db, VANDAAG + timedelta(days=3), "12:00", "3", thuis=0)
    _wedstrijd(db, VANDAAG + timedelta(days=9), "14:30", "1")
    assert "<h2>" in _straks(ingelogde_client, "thuis") and "Volgende thuiswedstrijd<" in _straks(ingelogde_client, "thuis")
    _wedstrijd(db, VANDAAG + timedelta(days=9), "11:00", "O23-1")
    vak = _straks(ingelogde_client, "thuis")
    assert "Volgende thuiswedstrijden<" in vak and "<span>over 9 dagen</span>" in vak
    assert re.findall(r"<li><b>([\d:]+)</b> ([^<]+)</li>", vak) == [
        ("11:00", "Blauw-Geel O23-1 - Gasten 1"), ("14:30", "Blauw-Geel 1 - Gasten 1")]


def test_is_er_niets_gepland_dan_staat_er_bovenaan_ook_niets(ingelogde_client, db):
    html = ingelogde_client.get("/agenda").data.decode()
    assert "Nog geen feest" not in html and "ag-straks" not in html and "Agenda koppelen" in html
    _evenement(db, VANDAAG + timedelta(days=3), "Carnaval")
    assert _straks(ingelogde_client, "evenement") and _straks(ingelogde_client, "thuis") is None


# ---------- Een thuiswedstrijd valt op (2.36.0) ----------


def _vakje(html, dag):
    """Het vakje van een dag op de kalender: (de klassen, de tekst)."""
    klassen, inhoud = re.search(rf'<a class="(ag-cel[^"]*)"[^>]*data-dag="{dag.isoformat()}"[^>]*>(.*?)</a>', html, re.S).groups()
    return klassen.split(), " ".join(re.sub(r"<[^>]+>", " ", inhoud).split())


def test_een_dag_met_een_thuiswedstrijd_valt_op_de_kalender_op(ingelogde_client, db):
    dag = VANDAAG + timedelta(days=9)
    url = f"/agenda?dag={dag.isoformat()}"
    thuis = _wedstrijd(db, dag, "14:30", "1")
    _wedstrijd(db, dag, "10:00", "2", thuis=0)
    _evenement(db, dag, "Carnaval")
    html = ingelogde_client.get(url).data.decode()
    klassen, tekst = _vakje(html, dag)
    assert "thuis" in klassen and re.search(r"Thuis 14:30 team 1 Carnaval .*uit: team 2", tekst)
    assert "thuis: Blauw-Geel 1 - Gasten 1 om 14:30" in html  # ook voor wie de kalender niet ziet
    assert "Volgende thuiswedstrijd" in html and "Thuiswedstrijd</span>" in _dag(html, dag) and "Uitwedstrijd</span>" in _dag(html, dag)

    db.execute("UPDATE wedstrijden SET afgelast = 1 WHERE id = ?", (thuis,))
    db.commit()
    html = ingelogde_client.get(url).data.decode()
    klassen, tekst = _vakje(html, dag)
    assert "thuis" not in klassen and "wedstrijd afgelast" in tekst and "Thuis 14:30" not in tekst
    assert 'class="mw-thuis"' not in _dag(html, dag) and "<em>afgelast</em>" in _dag(html, dag)


# ---------- Een evenement toevoegen en wijzigen ----------


def test_een_evenement_met_alles_erbij_en_dan_wijzigen(ingelogde_client, db):
    dag = VANDAAG + timedelta(days=40)
    resp = _post(ingelogde_client, "/prognose/evenement", datum=dag.isoformat(), naam="Pubquiz", type="feest", soort="druk", groep="__nieuw__",
                 groep_nieuw="UC", begin="20:00", einde="00:30", personen="45", bijzonderheden="Eigen  beamer", maand=VANDAAG.isoformat()[:7])
    maand = "" if dag.isoformat()[:7] == VANDAAG.isoformat()[:7] else f"?maand={dag:%Y-%m}"
    assert resp.headers["Location"].endswith(f"/agenda{maand}#dag-{dag.isoformat()}")  # in de maand van het evenement
    e = db.execute("SELECT * FROM evenementen").fetchone()
    assert (e["type"], e["groep"], e["begin_tijd"], e["eind_tijd"], e["personen"], e["bijzonderheden"]) == (
        "feest", "UC", "20:00", "00:30", 45, "Eigen beamer")

    # Tijden invullen op de agenda is nog geen klaargezet feest: je haalt het hier ook weer weg
    assert not feesten.is_klaargezet(db, e)
    paneel = _dag(ingelogde_client.get(f"/agenda?dag={dag.isoformat()}").data.decode(), dag)
    assert "Feest klaarzetten" in paneel and f"/prognose/evenement/{e['id']}/verwijderen" in paneel and "Eigen beamer" in paneel

    url, morgen = f"/agenda/evenement/{e['id']}", dag + timedelta(days=1)
    for fout, velden in (("Geef het evenement een naam", {"naam": " ", "datum": dag.isoformat()}), ("geldige datum", {"naam": "X", "datum": "?"}),
                         ("jaartal", {"naam": "X", "datum": "2062-01-01"})):
        assert fout in ingelogde_client.get(_post(ingelogde_client, url, **velden).headers["Location"]).data.decode()
    _post(ingelogde_client, url, datum=morgen.isoformat(), naam="Pubquiz selectie", type="onzin", soort="rustig", groep="", personen="veel")
    e = db.execute("SELECT * FROM evenementen").fetchone()
    assert (e["datum"], e["naam"], e["soort"], e["type"], e["groep"], e["personen"], e["begin_tijd"], e["bijzonderheden"]) == (
        morgen.isoformat(), "Pubquiz selectie", "rustig", None, None, None, None, None)  # wijzigen: leeg is ook echt leeg


def test_een_klaargezet_feest_wijzigt_alleen_een_beheerder(ingelogde_client, client, db):
    dag = VANDAAG + timedelta(days=10)
    nummer = _evenement(db, dag, "Carnaval", begin_tijd="20:00", klaargezet=1)
    url = f"/agenda/evenement/{nummer}"
    _post(ingelogde_client, url, datum=dag.isoformat(), naam="Carnaval 2027", soort="rustig", begin="21:00")
    e = feesten.vind(db, nummer)
    assert (e["naam"], e["begin_tijd"], e["soort"]) == ("Carnaval 2027", "21:00", "druk")  # bij Feesten staan alleen drukke
    client.get("/logout")
    _maak_vrijwilliger(db, "voorraadhulp", "voorraad")
    _login(client, "voorraadhulp")
    _post(client, url, datum=dag.isoformat(), naam="Anders", soort="druk")
    assert feesten.vind(db, nummer)["naam"] == "Carnaval 2027"
    assert "data-wijzig" not in _dag(client.get(f"/agenda?dag={dag.isoformat()}").data.decode(), dag)
    assert _post(client, f"{url}/voor-wie", AJAX, groep="De hele club").get_json()["ok"]  # voor wie het is, mag wel


def test_wie_de_voorraad_niet_doet_ziet_wel_het_feest_maar_niet_wat_erbij_genoteerd_is(client, db):
    dag = VANDAAG + timedelta(days=4)
    nummer = _evenement(db, dag, "Kerstborrel", groep="UC", personen=80, bijzonderheden="Verrassing voor Jan")
    _maak_vrijwilliger(db, "kok", "keuken")
    _login(client, "kok")
    html = client.get("/agenda").data.decode()
    assert "Kerstborrel" in html and "UC" in _dag(html, dag)
    assert "Verrassing voor Jan" not in html and "data-evenement=" not in html and "agenda/omzet" not in html
    for url in (f"/agenda/evenement/{nummer}", f"/agenda/evenement/{nummer}/voor-wie", "/agenda/naam"):
        _post(client, url, datum=dag.isoformat(), naam="Gekaapt", groep="De hele club", oud="UC", nieuw="Gekaapt")
    assert tuple(db.execute("SELECT naam, groep FROM evenementen").fetchone()) == ("Kerstborrel", "UC")


def test_een_nieuw_feest_bewaart_ook_voor_wie_en_hoeveel(ingelogde_client, db):
    dag = VANDAAG + timedelta(days=15)
    ingelogde_client.post("/feesten/nieuw", data={"csrf_token": _csrf(ingelogde_client), "naam": "Bingo", "datum": dag.isoformat(), "begin": "20:00",
                                                  "einde": "23:00", "groep": "__nieuw__", "groep_nieuw": "Dames 1", "personen": "60", "dias": "geen"})
    feest = db.execute("SELECT * FROM evenementen").fetchone()
    assert (feest["groep"], feest["personen"], feest["klaargezet"]) == ("Dames 1", 60, 1)
    assert "voor Dames 1" in ingelogde_client.get("/feesten").data.decode()


# ---------- De bedragen, en de database ----------


def test_de_omzet_per_evenement(ingelogde_client, db, monkeypatch):
    dag = VANDAAG - timedelta(days=6)
    nummer = _evenement(db, dag, "Feest UC", groep="UC", personen=50)
    monkeypatch.setattr("routes.activiteiten.maak_prognose", lambda db, dagen: {"beschikbaar": False})
    monkeypatch.setattr("routes.activiteiten.verdeling", lambda db: {"omzet": {dag: 812.4}})
    monkeypatch.setattr("feesten.omzetten", lambda db, rijen: {nummer: 640.2})
    html = ingelogde_client.get("/agenda/omzet").data.decode()
    assert f'data-geweest="{{&quot;{dag.isoformat()}&quot;: 812}}"' in html and f'data-evenementen="{{&quot;{nummer}&quot;: 640}}"' in html


def test_feesten_van_voor_de_update_blijven_klaargezet(db):
    met, zonder = _evenement(db, VANDAAG, "Carnaval", begin_tijd="20:00"), _evenement(db, VANDAAG, "Lunch")
    _m10_feesten_met_tijden_zijn_klaargezet(db)
    assert [r[0] for r in db.execute("SELECT klaargezet FROM evenementen WHERE id IN (?, ?) ORDER BY id", (met, zonder))] == [1, 0]
