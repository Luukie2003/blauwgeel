"""Hoeveel mensen er op een evenement komen (2.35.0): het telt mee in de prognose (voorspelling/basis.py: grootte_gewicht) en bij het
bestellen voor een feest, de agenda vraagt er achteraf naar, en bij het invullen zie je hoe de vorige keer ging en wat er die dag
al is. De kantine en de aantallen in deze tests zijn verzonnen."""

import re
from datetime import date, datetime, timedelta

import pytest
from conftest import stel_csrf_token_in as _csrf
from test_feesten import _feest, geteld  # noqa: F401 (geteld is een fixture)
from test_secties_rechten import _login, _maak_vrijwilliger

import evenementen
import feesten
import voorspelling
from helpers.tijd import vandaag_amsterdam
from voorspelling import basis

VANDAAG = vandaag_amsterdam()
AJAX = {"X-Requested-With": "fetch"}
MAANDAG = date(2026, 8, 3)


def _evenement(db, dag, naam="Feest", personen=None, soort="druk", **velden):
    velden = {"datum": dag.isoformat(), "naam": naam, "soort": soort, "personen": personen, "aangemaakt_op": "x", **velden}
    nummer = db.execute(f"INSERT INTO evenementen ({', '.join(velden)}) VALUES ({', '.join('?' * len(velden))})", tuple(velden.values())).lastrowid
    db.commit()
    return nummer


def _wedstrijd(db, dag, team="Team A", tijd=None, afgelast=0):
    db.execute("INSERT INTO wedstrijden (team, datum, tijd, omschrijving, thuis, afgelast) VALUES (?, ?, ?, ?, 1, ?)",
               (team, dag.isoformat(), tijd, f"{team} - Gasten", afgelast))
    db.commit()


def _post(client, url, headers=None, **velden):
    return client.post(url, data={"csrf_token": _csrf(client), "terug": "agenda", **velden}, headers=headers or {})


def _seizoen(db, met_aantal=True, weken=20):
    """Elke woensdag training (10 per product) en om de week een feest op vrijdag voor 40, 80 of 160 mensen, waar iedereen
    evenveel drinkt (een half stuk per product). Elke donderdag en zondag geteld. Geeft het moment van nu, na de laatste telling."""
    db.execute("UPDATE instellingen SET verkoopdagen = '2', verkoopdagen_wedstrijd = '' WHERE id = 1")
    db.execute("UPDATE producten SET actief = 0")
    pids = [db.execute("INSERT INTO producten (naam, categorie, eenheid, voorraad, min_voorraad, verkoopprijs, actief) "
                       "VALUES (?, 'Bier', 'Blik', 500, 0, 2, 1)", (f"Proefbier {i}",)).lastrowid for i in range(4)]
    verkocht = {}
    for w in range(weken):
        verkocht[MAANDAG + timedelta(weeks=w, days=2)] = 10
        if w % 2 == 0:
            personen = (40, 160, 80)[w // 2 % 3]
            vrijdag = MAANDAG + timedelta(weeks=w, days=4)
            verkocht[vrijdag] = personen // 2
            _evenement(db, vrijdag, personen=personen if met_aantal else None)
    vorige = MAANDAG - timedelta(days=1)
    for w in range(weken):
        for dag in (MAANDAG + timedelta(weeks=w, days=3), MAANDAG + timedelta(weeks=w, days=6)):
            aantal = sum(n for d, n in verkocht.items() if vorige <= d < dag)
            tid = db.execute("INSERT INTO tellingen (datum, naam) VALUES (?, 't')", (f"{dag.isoformat()} 10:00",)).lastrowid
            db.executemany(
                "INSERT INTO telling_regels (telling_id, product_id, voorraad_voor, geteld_aantal, verkocht, correctie, verkoopprijs) "
                "VALUES (?, ?, 500, ?, ?, 0, 2)", [(tid, pid, 500 - aantal, aantal) for pid in pids])
            vorige = dag
    db.commit()
    return datetime.combine(vorige, datetime.min.time()) + timedelta(hours=14)


# ---------- Het gewicht van een evenement ----------


def test_twee_keer_zo_veel_mensen_is_een_twee_keer_zo_groot_feest():
    gewicht = basis.grootte_gewicht
    assert gewicht([160], (80, 1.0)) == 2.0 and gewicht([40], (80, 1.0)) == 0.5 and gewicht([80], (80, 0.4)) == 1.0
    assert gewicht([40, 40], (80, 1.0)) == 1.0  # twee feestjes op een dag tellen samen
    # Zonder aantal is het een gewoon feest, en een feest zonder aantal erbij maakt het nooit kleiner dan dat.
    assert gewicht([None], (80, 1.0)) == gewicht([160], (0, 0.0)) == gewicht([0], (80, 1.0)) == gewicht([20, None], (80, 1.0)) == 1.0
    assert gewicht([5000], (80, 1.0)) == 4.0 and gewicht([1], (80, 1.0)) == 0.25  # een typefout maakt er geen stadion van
    assert 1.0 < gewicht([160], (80, 1 / 3)) < 1.3  # van één feest bekend: nog heel voorzichtig


def test_een_gewoon_feest_is_het_middelste_van_wat_er_geweest_is(db):
    assert basis.gewone_groottes(db) == {"druk": (0, 0.0), "rustig": (0, 0.0)}
    db.execute("INSERT INTO tellingen (datum, naam) VALUES ('2026-10-15 20:00', 't')")
    for dag, personen, soort in (("2026-09-04", 40, "druk"), ("2026-09-18", 100, "druk"), ("2026-10-02", 120, "druk"), ("2026-10-09", 90, "druk"),
                                 ("2026-10-10", None, "druk"), ("2026-10-11", 0, "druk"), ("2026-09-20", 12, "rustig"),
                                 ("2026-10-30", 900, "druk"), ("2025-10-10", 900, "druk")):  # nog niet geweest, en te lang geleden
        _evenement(db, date.fromisoformat(dag), personen=personen, soort=soort)
    assert basis.gewone_groottes(db) == {"druk": (95, 4 / 6), "rustig": (12, 1 / 3)}
    db.execute("INSERT INTO verkoop_uitzonderingen (datum, open, bevestigd) VALUES ('2026-09-04', 0, 1)")  # het ging niet door
    assert basis.gewone_groottes(db)["druk"] == (100, 3 / 5)


def test_wat_het_gewicht_doet_met_een_dag(db):
    db.execute("UPDATE instellingen SET verkoopdagen = '2', verkoopdagen_wedstrijd = '5' WHERE id = 1")
    db.execute("INSERT INTO tellingen (datum, naam) VALUES ('2026-10-15 20:00', 't')")
    for i in range(1, 7):
        _evenement(db, date(2026, 9, i), personen=80, groep="UC")
    vrijdag, zaterdag, zondag, woensdag = (date(2026, 11, 13) + timedelta(days=i) for i in (0, 1, 2, 5))
    _evenement(db, vrijdag, personen=160, groep="UC")
    _evenement(db, zaterdag, personen=160, groep="UC")
    _wedstrijd(db, zaterdag)
    _evenement(db, zondag)  # niet ingevuld
    _evenement(db, woensdag, "Lunch", personen=40, soort="rustig")  # de kantine is dan toch al open
    k = basis.lees_kalender(db, vrijdag, woensdag)
    groot = 2 ** (6 / 8)
    assert k[vrijdag]["grootte"] == k[vrijdag]["groep_grootte"]["groep:uc"] == pytest.approx(groot) and k[vrijdag]["personen"] == 160
    assert (k[vrijdag]["alleen_evenement"], k[zaterdag]["alleen_evenement"]) == (True, False)
    assert k[zondag]["grootte"] == k[woensdag]["grootte"] == 1.0 and k[woensdag]["personen"] == 0

    effecten = dict(basis.PRIOR, **{"groep:uc": 0.5})
    assert basis.dag_drukte(k[vrijdag], effecten) == pytest.approx(groot * 2.5)  # de hele dag is het feest
    assert basis.dag_drukte(k[zaterdag], effecten) == pytest.approx(1 + basis.PRIOR["wedstrijd"] + groot * 1.5)  # alleen het feest zelf
    assert basis.dagsoorten(k[vrijdag]) == {"feest": pytest.approx(groot)} and basis.dagsoorten(k[vrijdag], met_grootte=False) == {"feest": 1.0}
    for dag in k:
        b = basis.blootstelling(datetime.combine(dag, datetime.min.time()) + timedelta(hours=12),
                                datetime.combine(dag, datetime.min.time()) + timedelta(hours=36), k)
        assert basis.drukte(b, effecten) == pytest.approx(basis.dag_drukte(k[dag], effecten)), dag
        assert b["D"] == (1.0 if k[dag]["open"] else 0.0) and sum(b["N"].values()) >= b["D"]


# ---------- De prognose ----------


def _verwacht(db, dag, nu, personen):
    """De verwachte omzet van een feest op deze dag."""
    nummer = _evenement(db, dag, personen=personen)
    prognose = voorspelling.maak_prognose(db, dagen=14, nu=nu)
    db.execute("DELETE FROM evenementen WHERE id = ?", (nummer,))
    db.commit()
    return next(d["omzet"] for d in prognose["dagen_overzicht"] if d["datum"] == dag)


def test_een_groter_feest_verkoopt_meer_en_de_prognose_leert_het_per_persoon(db):
    nu = _seizoen(db)
    vrijdag = nu.date() + timedelta(days=5)
    klein, gewoon, groot, niet_ingevuld = (_verwacht(db, vrijdag, nu, p) for p in (40, 80, 160, None))
    echt = {40: 4 * 20 * 2, 80: 4 * 40 * 2, 160: 4 * 80 * 2}  # vier producten van twee euro
    assert klein == pytest.approx(echt[40], rel=0.25) and gewoon == pytest.approx(echt[80], rel=0.15) and groot == pytest.approx(echt[160], rel=0.2)
    assert niet_ingevuld == pytest.approx(gewoon, rel=0.02)
    model = voorspelling.maak_prognose(db, nu=nu)["model"]
    assert model["groottes"]["druk"] == (80, 10 / 12)


def test_zonder_aantal_is_elk_feest_even_groot_en_een_kalender_zonder_aantallen_verandert_niets(db):
    nu = _seizoen(db, met_aantal=False)
    vrijdag = nu.date() + timedelta(days=5)
    assert _verwacht(db, vrijdag, nu, 40) == _verwacht(db, vrijdag, nu, 160) == _verwacht(db, vrijdag, nu, None)
    # Hetzelfde aantal bij elk feest is ook gewoon een gewoon feest: precies dezelfde prognose.
    zonder = voorspelling.maak_prognose(db, nu=nu)
    db.execute("UPDATE evenementen SET personen = 80")
    db.commit()
    met = voorspelling.maak_prognose(db, nu=nu)
    assert met["totaal"] == zonder["totaal"] and [p["verwacht"] for p in met["producten"]] == [p["verwacht"] for p in zonder["producten"]]


def test_een_aantal_invullen_verandert_de_vingerafdruk(db):
    db.execute("INSERT INTO tellingen (datum, naam) VALUES ('2026-10-15 20:00', 't')")
    nummer = _evenement(db, date(2026, 10, 2))
    voor = voorspelling.model_vingerafdruk(db), voorspelling.historie_vingerafdruk(db)
    db.execute("UPDATE evenementen SET personen = 90 WHERE id = ?", (nummer,))
    db.commit()
    na = voorspelling.model_vingerafdruk(db), voorspelling.historie_vingerafdruk(db)
    assert voor[0] != na[0] and voor[1] != na[1]


def test_de_uitleg_op_de_prognosepagina(ingelogde_client, db):
    nu = datetime.now()
    for i in range(16):
        tid = db.execute("INSERT INTO tellingen (datum, naam) VALUES (?, 't')", ((nu - timedelta(days=4 * (16 - i))).strftime("%Y-%m-%d %H:%M"),)).lastrowid
        db.execute("INSERT INTO telling_regels (telling_id, product_id, voorraad_voor, geteld_aantal, verkocht, verkoopprijs) "
                   "SELECT ?, id, 50, 38, 12, 2 FROM producten LIMIT 3", (tid,))
    _evenement(db, VANDAAG + timedelta(days=3), personen=150)
    bron = "/prognose/resultaat?dagen=7"
    html = " ".join(ingelogde_client.get(bron).data.decode().split())
    assert "evenement, 150 mensen" in html and "van nog geen enkel feest is ingevuld hoeveel mensen er waren" in html
    _evenement(db, VANDAAG - timedelta(days=20), personen=70)
    assert "een gewoon feest is hier ongeveer 70 mensen" in " ".join(ingelogde_client.get(bron).data.decode().split())


# ---------- Bestellen voor een feest ----------


def _nodig(db, feest_id, nu):
    plan = feesten.bestelplan(db, feesten.vind(db, feest_id), nu)
    return {r["naam"]: r["nodig"] for g in plan["groepen"] for r in g["regels"]} | {r["naam"]: r["nodig"] for r in plan["genoeg"]}, plan


def _alleen_open_bij_een_wedstrijd(db):
    """De zaterdag is geen vaste verkoopdag: was er een feest zonder wedstrijd, dan was de kantine alleen daarvoor open."""
    db.execute("UPDATE instellingen SET verkoopdagen = '2', verkoopdagen_wedstrijd = '5' WHERE id = 1")
    db.commit()


def test_bestellen_per_persoon(db, geteld):  # noqa: F811
    nu, toen, ids = geteld
    _alleen_open_bij_een_wedstrijd(db)
    feest = _feest(db, "Kerstborrel", date(2026, 12, 12), "20:00", "01:00", voorbeeld_id=toen["id"], personen=150)
    nodig, plan = _nodig(db, feest["id"], nu)
    assert (nodig["Pils"], nodig["Cola"], plan["per_persoon"]) == (130, 11, False)  # van toen is het aantal niet bekend
    db.execute("UPDATE evenementen SET personen = 100 WHERE id = ?", (toen["id"],))
    db.commit()
    nodig, plan = _nodig(db, feest["id"], nu)  # anderhalf keer zo veel mensen
    assert (nodig["Pils"], nodig["Cola"], plan["per_persoon"]) == (195, 17, True)
    db.execute("UPDATE evenementen SET drukte = 125 WHERE id = ?", (feest["id"],))
    assert _nodig(db, feest["id"], nu)[0]["Pils"] == 244  # 130 x 1,5 x 1,25


def test_op_de_pagina_van_het_feest_staat_waar_op_gerekend_is(ingelogde_client, db):
    def pagina():
        return " ".join(ingelogde_client.get(f"/feesten/{feest['id']}").data.decode().split())

    toen = _feest(db, "Themafeest", VANDAAG - timedelta(days=300), "20:00")
    feest = _feest(db, "Pubquiz", VANDAAG + timedelta(days=5), "19:00", "23:00", voorbeeld_id=toen["id"], personen=150)
    assert f'<a href="/feesten/{toen["id"]}#wijzigen">op Themafeest waren</a>, dan rekent dit per persoon' in pagina()
    db.execute("UPDATE evenementen SET personen = 100 WHERE id = ?", (toen["id"],))
    db.commit()
    assert "Toen waren er ongeveer 100 mensen, nu verwacht je er 150. Daar is op gerekend." in pagina()
    assert "Hoeveel drinkt en eet iedereen vergeleken met toen?" in pagina() and "Evenveel" in pagina()
    db.execute("UPDATE evenementen SET drukte = 125 WHERE id = ?", (feest["id"],))
    db.commit()
    assert "met daarbovenop 25% meer per persoon" in pagina()
    # Zonder voorbeeld rekent de prognose: met het aantal, zodra ze weet hoe groot een gewoon feest is.
    db.execute("UPDATE evenementen SET voorbeeld_id = NULL, drukte = 100 WHERE id = ?", (feest["id"],))
    db.commit()
    assert "Zodra van een feest dat geweest is bekend is hoeveel mensen er waren" in pagina()
    _evenement(db, VANDAAG - timedelta(days=20), personen=80)
    db.execute("INSERT INTO tellingen (datum, naam) VALUES (?, 't')", ((datetime.now() - timedelta(days=2)).strftime("%Y-%m-%d %H:%M"),))
    db.commit()
    assert "De prognose rekent met de 150 mensen die je verwacht. Een gewoon feest is ongeveer 80 mensen." in pagina()


def test_van_een_dag_met_ook_een_wedstrijd_gaat_alleen_het_feest_mee(db, geteld):  # noqa: F811
    nu, toen, ids = geteld
    _alleen_open_bij_een_wedstrijd(db)
    db.execute("UPDATE evenementen SET personen = 100 WHERE id = ?", (toen["id"],))
    feest = _feest(db, "Kerstborrel", date(2026, 12, 12), "20:00", "01:00", voorbeeld_id=toen["id"], personen=200)
    alleen_feest = _nodig(db, feest["id"], nu)[0]["Pils"]
    assert alleen_feest == 260 and voorspelling.evenement_deel(db, date(2026, 11, 14), nu)[None] == 1.0
    _wedstrijd(db, date(2026, 11, 14))
    deel = voorspelling.evenement_deel(db, date(2026, 11, 14), nu)["Bier"]
    assert 0.3 < deel < 1.0
    samen = _nodig(db, feest["id"], nu)[0]["Pils"]
    assert 130 < samen < alleen_feest and samen == pytest.approx(130 * (1 + deel), abs=1.5)
    assert voorspelling.evenement_deel(db, date(2026, 11, 18), nu) == {}  # een gewone woensdag


# ---------- Achteraf invullen op de agenda ----------


def test_de_agenda_vraagt_hoeveel_mensen_er_waren(ingelogde_client, db):
    dag = VANDAAG - timedelta(days=3)
    feest = _evenement(db, dag, "Feestavond", groep="UC")
    lunch = _evenement(db, dag, "Lunch", soort="rustig", groep="UC")
    _evenement(db, VANDAAG + timedelta(days=3), "Straks", groep="UC")
    html = ingelogde_client.get("/agenda").data.decode()
    vraag = re.search(r'id="verkocht-vraag".*?</section>', html, re.S).group(0)
    assert "Hoeveel mensen waren er op Feestavond?" in vraag and "Lunch" not in vraag and "Straks" not in vraag
    assert f'<div data-mensen-rij="{feest}">' in html and f'data-mensen-rij="{lunch}"' not in html  # ook bij de dag zelf

    url = f"/agenda/evenement/{feest}/mensen"
    for onzin in ("", "0", "-3", "veel", "99999"):
        assert _post(ingelogde_client, url, AJAX, personen=onzin).get_json() == {"ok": False, "melding": "Vul een aantal in, bijvoorbeeld 80."}
    antwoord = _post(ingelogde_client, url, AJAX, personen="120").get_json()
    assert antwoord == {"ok": True, "melding": "Feestavond: ongeveer 120 mensen.", "personen": 120}
    html = ingelogde_client.get("/agenda").data.decode()
    assert 'id="verkocht-vraag"' not in html and f'data-mensen-cel="{feest}">120</td>' in html
    # Zonder JavaScript kom je terug bij die dag
    assert _post(ingelogde_client, url, personen="110", maand=dag.isoformat()[:7]).headers["Location"].endswith(f"#dag-{dag.isoformat()}")


def test_weet_ik_niet_vraagt_het_niet_nog_eens_ook_niet_na_wijzigen(ingelogde_client, db):
    nummer = _evenement(db, VANDAAG - timedelta(days=3), "Feestavond", groep="UC")
    assert _post(ingelogde_client, f"/agenda/evenement/{nummer}/mensen", AJAX, onbekend="1").get_json()["ok"]
    assert 'id="verkocht-vraag"' not in ingelogde_client.get("/agenda").data.decode()
    velden = {"datum": (VANDAAG - timedelta(days=3)).isoformat(), "naam": "Feestavond", "soort": "druk", "groep": "UC"}
    _post(ingelogde_client, f"/agenda/evenement/{nummer}", personen="", **velden)
    assert db.execute("SELECT personen FROM evenementen").fetchone()[0] == evenementen.WEET_NIET
    html = ingelogde_client.get("/agenda").data.decode()
    assert "0 mensen" not in html and 'id="verkocht-vraag"' not in html
    _post(ingelogde_client, f"/agenda/evenement/{nummer}", personen="60", **velden)  # toch nog gevonden
    assert db.execute("SELECT personen FROM evenementen").fetchone()[0] == 60


def test_ook_bij_het_nalopen_voor_het_tellen(ingelogde_client, db):
    db.execute("INSERT INTO tellingen (datum, naam) VALUES (?, 't')", ((datetime.now() - timedelta(days=6)).strftime("%Y-%m-%d %H:%M"),))
    db.commit()
    assert 'name="nieuw_personen"' in ingelogde_client.get("/tellen/dagen?verder=lopen").data.decode()
    ingelogde_client.post("/tellen/dagen", data={
        "csrf_token": _csrf(ingelogde_client), "nieuw_datum": (date.today() - timedelta(days=2)).isoformat(), "nieuw_naam": "Feest UC",
        "nieuw_soort": "druk", "nieuw_personen": "85"})
    assert tuple(db.execute("SELECT naam, personen FROM evenementen").fetchone()) == ("Feest UC", 85)


# ---------- Hulp bij het invullen ----------


def _hulp(client, soort, **vraag):
    return " ".join(client.get(f"/agenda/hulp/{soort}", query_string=vraag).data.decode().split())


def test_bij_een_dag_zie_je_wat_er_al_is(ingelogde_client, db):
    dag = VANDAAG + timedelta(days=9)
    iso = dag.isoformat()
    assert _hulp(ingelogde_client, "dag", datum=iso) == _hulp(ingelogde_client, "dag", datum="geen") == _hulp(ingelogde_client, "dag") == ""
    borrel = _evenement(db, dag, "Kerstborrel", personen=60, groep="UC", begin_tijd="19:00", eind_tijd="01:00")
    tekst = _hulp(ingelogde_client, "dag", datum=iso)
    assert "Die dag staat er al iets</strong> Kerstborrel (voor UC, 19:00 tot 01:00, 60 mensen)." in tekst
    assert _hulp(ingelogde_client, "dag", datum=iso, behalve=borrel) == ""  # die ben je zelf aan het wijzigen
    _wedstrijd(db, dag, "Blauw Geel'15 JO17-1", "14:30")
    _wedstrijd(db, dag, "Blauw Geel'15 2", "10:00", afgelast=1)
    assert "60 mensen) en een thuiswedstrijd (JO17-1 om 14:30)." in _hulp(ingelogde_client, "dag", datum=iso)
    _wedstrijd(db, dag, "Blauw Geel'15 1", "12:00")
    assert "Kerstborrel (voor UC, 19:00 tot 01:00, 60 mensen) en 2 thuiswedstrijden, de eerste om 12:00." in _hulp(ingelogde_client, "dag", datum=iso)
    # Overal waar je een dag kiest voor een evenement, een wedstrijd of een feest.
    assert ingelogde_client.get("/agenda").data.decode().count('data-hulp="/agenda/hulp/dag"') == 2
    assert 'data-hulp="/agenda/hulp/dag"' in ingelogde_client.get("/feesten/nieuw").data.decode()
    assert f'data-hulp-behalve="{borrel}"' in ingelogde_client.get(f"/feesten/{borrel}").data.decode()


def test_de_vorige_keer_lijkt_het_meest_op_wat_je_invult(db):
    def wie(**velden):
        rij = evenementen.vorige_keer(db, VANDAAG.isoformat(), **{"naam": "", "groep": None, **velden})
        return rij["naam"] if rij else None

    for dagen, naam, groep, soort in ((400, "Kerstborrel", "De hele club", "druk"), (90, "Feest UC", "UC", "druk"), (60, "UC Lunch", "UC", "rustig"),
                                      (40, "UC Activiteit", "UC", "druk"), (30, "Halloween", "De hele club", "druk"), (9, "Feest", "Dames 1", "druk")):
        _evenement(db, VANDAAG - timedelta(days=dagen), naam, groep=groep, soort=soort)
    _evenement(db, VANDAAG + timedelta(days=5), "Feest UC", groep="UC")  # moet nog komen
    assert wie(naam="Feest UC", groep="UC") == "Feest UC"  # dezelfde naam gaat voor
    assert wie(naam="Pubquiz", groep="UC") == "Feest UC" and wie(naam="", groep="UC", type_="anders") == "UC Activiteit"  # het soort telt mee
    assert wie(naam="Iets", groep="UC", soort="rustig") == "UC Lunch"
    assert wie(naam="kerstborrel ", groep=None) == "Kerstborrel"
    assert wie(naam="Carnaval", groep="De hele club") == "Halloween" and wie(naam="Receptie", groep="De hele club") == "Kerstborrel"
    assert wie(naam="Feest", groep="UC") == "Feest UC"  # niet het feest van een ander
    assert wie(naam="Bruiloft", groep="JO17") is None and wie() is None


def test_hoe_het_de_vorige_keer_ging(ingelogde_client, db, geteld):  # noqa: F811
    nu, toen, ids = geteld
    db.execute("UPDATE evenementen SET personen = 100, groep = 'UC' WHERE id = ?", (toen["id"],))
    db.commit()
    vorige = evenementen.hoe_het_ging(db, feesten.vind(db, toen["id"]))
    assert vorige["personen"] == 100 and vorige["per_persoon"] == pytest.approx(vorige["omzet"] / 100) and vorige["ook"] is None
    tekst = _hulp(ingelogde_client, "vorige-keer", naam="Borrel", groep="UC", datum="2026-12-12")
    assert "De vorige keer voor UC</strong> Themafeest, zaterdag 14 november" in tekst
    assert "100 mensen en ongeveer &euro;&nbsp;238 verkocht, dat is &euro;&nbsp;2,38 per persoon." in tekst
    assert _hulp(ingelogde_client, "vorige-keer", naam="Borrel", groep="UC", datum="2026-11-01") == ""  # toen was het er nog niet

    _wedstrijd(db, date(2026, 11, 14), "Blauw Geel'15 1", "14:30")  # dan zegt het bedrag niets per persoon
    tekst = _hulp(ingelogde_client, "vorige-keer", evenement=toen["id"])
    assert "per persoon" not in tekst and "verkocht, samen met een thuiswedstrijd (team 1 om 14:30)." in tekst
    db.execute("UPDATE evenementen SET personen = NULL WHERE id = ?", (toen["id"],))
    db.commit()
    assert "hoeveel mensen er waren, is niet ingevuld, er is ongeveer" in _hulp(ingelogde_client, "vorige-keer", evenement=toen["id"])
    # Bij een nieuw feest zoekt hij het erbij, en kies je er een die erop lijkt, dan gaat het over die.
    assert 'data-hulp="/agenda/hulp/vorige-keer"' in ingelogde_client.get("/feesten/nieuw").data.decode()
    assert 'data-hulp="/agenda/hulp/vorige-keer"' not in ingelogde_client.get(f"/feesten/nieuw?van={toen['id']}").data.decode()
    assert f'data-lazy-bron="/agenda/hulp/vorige-keer?evenement={toen["id"]}"' in ingelogde_client.get(f"/feesten/nieuw?van={toen['id']}").data.decode()


def test_op_de_pagina_van_het_feest_de_omzet_per_persoon(ingelogde_client, db, geteld):  # noqa: F811
    nu, toen, ids = geteld

    def pagina():
        return " ".join(ingelogde_client.get(f"/feesten/{toen['id']}/resultaat").data.decode().split())

    assert "per persoon, met" not in pagina() and "Weet je nog hoeveel mensen er waren?" in pagina()
    db.execute("UPDATE evenementen SET personen = 100 WHERE id = ?", (toen["id"],))
    db.commit()
    assert "<strong>&euro; 2,38</strong><span>per persoon, met 100 mensen</span>" in pagina() and "Weet je nog" not in pagina()
    _wedstrijd(db, date(2026, 11, 14))  # dan is niet te zeggen wat er bij het feest verkocht is
    assert "per persoon, met" not in pagina()


def test_in_de_lijst_alleen_per_persoon_als_er_die_dag_niets_anders_was(ingelogde_client, db):
    dag = VANDAAG - timedelta(days=5)
    alleen, samen = _evenement(db, dag, "Feest", personen=50), _evenement(db, dag - timedelta(days=1), "Bingo", personen=50)
    _wedstrijd(db, dag - timedelta(days=1))
    per = {e["id"]: e["alleen"] for e in evenementen.lijst(db, VANDAAG)["geweest"]}
    assert per == {alleen: True, samen: False}
    html = ingelogde_client.get("/agenda").data.decode()
    assert re.search(rf'data-omzet-evenement="{samen}" data-personen="50" data-samen="met alles van die dag"', html)
    assert re.search(rf'data-omzet-evenement="{alleen}" data-personen="50"></td>', html)


def test_de_hulp_en_de_vraag_zijn_er_alleen_voor_wie_de_voorraad_doet(client, db):
    nummer = _evenement(db, VANDAAG - timedelta(days=2), "Feest", groep="UC")
    _maak_vrijwilliger(db, "gast", "kantine_tv")
    _login(client, "gast")
    html = client.get("/agenda").data.decode()
    assert "Hoeveel mensen waren er" not in html and "data-hulp" not in html
    assert client.get("/agenda/hulp/dag?datum=2026-12-01").status_code in (302, 403)
    client.post(f"/agenda/evenement/{nummer}/mensen", data={"csrf_token": _csrf(client), "personen": "50"})
    assert db.execute("SELECT personen FROM evenementen").fetchone()[0] is None
