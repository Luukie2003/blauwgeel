"""Feesten (2.30.0, feesten.py en routes/feesten.py): klaarzetten, overnemen, bestellen en hoe het ging."""

import json
from datetime import date, datetime, timedelta

import pytest
from conftest import stel_csrf_token_in as _csrf
from test_secties_rechten import _login, _maak_vrijwilliger

import bestelvoorstel
import feesten
import kiosk_momenten
import mail

TOEN, NU_FEEST = date(2026, 10, 31), date(2027, 2, 6)
VANDAAG = date.today()


def _product(db, naam, voorraad=50, inkoop=0.5, factor=1, actief=1, leverancier=None, categorie="Bier"):
    pid = db.execute(
        """INSERT INTO producten (naam, categorie, eenheid, voorraad, min_voorraad, verkoopprijs, inkoopprijs, actief,
                                  besteleenheid, besteleenheid_factor, leverancier_id)
           VALUES (?, ?, 'Fles', ?, 0, 2, ?, ?, ?, ?, ?)""",
        (naam, categorie, voorraad, inkoop, actief, "Krat" if factor > 1 else None, factor, leverancier),
    ).lastrowid
    db.commit()
    return pid


def _dia(db, map_id, titel, tekst="", moment=None, effect=None, sjabloon="griezel", opties=None, video=None):
    dia = db.execute(
        """INSERT INTO kiosk_sponsoren (sjabloon, titel, tekst, volgorde, actief, aangemaakt_op, map_id, moment, effect, effect_opties, video)
           VALUES (?, ?, ?, 1, 1, 'x', ?, ?, ?, ?, ?)""",
        (sjabloon, titel, tekst, map_id, moment, effect, json.dumps(opties) if opties else None, video),
    ).lastrowid
    db.commit()
    return dia


def _feest(db, naam, datum, begin=None, einde=None, **velden):
    velden = {"datum": datum.isoformat(), "naam": naam, "soort": "druk", "aangemaakt_op": "x", "begin_tijd": begin, "eind_tijd": einde,
              "klaargezet": 1 if begin else 0, **velden}
    feest_id = db.execute(f"INSERT INTO evenementen ({', '.join(velden)}) VALUES ({', '.join('?' * len(velden))})", tuple(velden.values())).lastrowid
    db.commit()
    return feesten.vind(db, feest_id)


def _dienst(db, datum, start, eind, namen):
    db.execute("INSERT INTO kiosk_bardiensten (datum, start_tijd, eind_tijd, namen, aangemaakt_op) VALUES (?, ?, ?, ?, 'x')",
               (datum.isoformat(), start, eind, namen))
    db.commit()


@pytest.fixture
def halloween(db):
    """Een feest van 16.00 tot 01.00 uur met een map, drie dia's, een actie, drie diensten en twee taken (een van iemand die
    er niet meer is)."""
    map_id = db.execute("""INSERT INTO kiosk_dia_mappen (naam, actief, vanaf, tot, volgorde, aangemaakt_op)
                           VALUES ('Halloween feest', 1, '2026-10-31 15:45', '2026-11-01 02:00', 1, 'x')""").lastrowid
    _dia(db, map_id, "Programma", "16:00 Feest start!\n17.30 uur - Heksenketel\nTot dan", effect="programma")
    _dia(db, map_id, "Heksenketel", "4 shotjes voor € 8,-", "2026-10-31 17:30", "heksenketel")
    _dia(db, map_id, "Poster", "", None, "programma", "afbeelding_volledig", {"rijen": ["16:00", "01:00"]})
    feest = _feest(db, "Halloween", TOEN, "16:00", "01:00", map_id=map_id, notitie="Te weinig glazen")
    shot = _product(db, "Duivelshot Proef")
    feesten.voeg_actie_toe(db, feest["id"], shot, "4 voor 8", datetime(2026, 10, 31, 15, 45), datetime(2026, 11, 1, 2, 0))
    for start, eind, wie in (("12:15", "16:00", "An"), ("16:00", "20:30", "Bo"), ("20:30", "01:00", "Cas")):
        _dienst(db, TOEN, start, eind, wie)
    _maak_vrijwilliger(db, "bo", "voorraad")
    bo = db.execute("SELECT id FROM gebruikers WHERE naam = 'bo'").fetchone()[0]
    feesten.zet_taak(db, feest["id"], "Halloween", TOEN, "Versiering", "eigen", date(2026, 10, 29), [bo], False, "admin")
    weg = db.execute("INSERT INTO gebruikers (naam, wachtwoord_hash, rol, actief, aangemaakt_op) VALUES ('weg', 'x', 'beheerder', 1, 'x')").lastrowid
    feesten.zet_taak(db, feest["id"], "Halloween", TOEN, "Tellen na het feest", "preset:voorraad_tellen", date(2026, 11, 1), [weg], False, "admin")
    db.execute("UPDATE gebruikers SET actief = 0 WHERE id = ?", (weg,))
    db.commit()
    return feesten.vind(db, feest["id"])


# ---------- Tijden ----------


def test_een_einde_na_middernacht_en_het_venster_op_de_tv():
    begin, einde = feesten.begin_en_einde(TOEN, "20:00", "01:30")
    assert (begin, einde) == (datetime(2026, 10, 31, 20), datetime(2026, 11, 1, 1, 30))
    assert feesten.tv_venster(TOEN, begin, einde) == (datetime(2026, 10, 31, 19, 45), datetime(2026, 11, 1, 2, 30))
    assert feesten.begin_en_einde(TOEN, "10:00", "15:00")[1] == datetime(2026, 10, 31, 15)
    # Zonder tijden: van 's middags tot diep in de nacht. Alleen een einde: voor zes uur is dat de nacht erna.
    assert feesten.tv_venster(TOEN, None, None) == (datetime(2026, 10, 31, 12), datetime(2026, 11, 1, 2))
    assert feesten.begin_en_einde(TOEN, None, "02:00")[1].day == 1 and feesten.begin_en_einde(TOEN, None, "23:00")[1].day == 31
    assert feesten.schoon_tijd("7:05") == "07:05" and feesten.schoon_tijd("25:00") is None and feesten.schoon_tijd(None) is None


# ---------- Klaarzetten met een vorig feest ----------


def _carnaval(db, halloween, **opties):
    admin = db.execute("SELECT id FROM gebruikers WHERE naam = 'admin'").fetchone()[0]
    feest_id, klaar = feesten.maak(db, "Carnaval", NU_FEEST, "20:00", "02:00", "admin", admin, voorbeeld=halloween,
                                   dias_uit=feesten.map_van(db, halloween["map_id"]), vandaag=date(2027, 1, 10), **opties)
    return feesten.vind(db, feest_id), klaar


def test_alles_van_het_vorige_feest_schuift_mee_met_het_begin(db, halloween):
    feest, klaar = _carnaval(db, halloween)
    assert klaar == ["3 dia's", "1 actie", "2 taken"]

    m = feesten.map_van(db, feest["map_id"])
    assert m["id"] != halloween["map_id"] and (m["naam"], m["vanaf"], m["tot"]) == ("Carnaval", "2027-02-06 19:45", "2027-02-07 03:00")
    programma, poster, ketel = sorted(feesten.dias_van(db, m["id"]), key=lambda d: d["titel"] != "Programma" and d["titel"] != "Poster" and 2)[:3]
    programma, poster = (programma, poster) if programma["titel"] == "Programma" else (poster, programma)
    assert programma["tekst"] == "20:00 Feest start!\n21.30 uur - Heksenketel\nTot dan"  # de schrijfwijze blijft
    assert kiosk_momenten.effect_opties(poster)["rijen"] == ["20:00", "05:00"]
    assert (ketel["titel"], ketel["moment"]) == ("Heksenketel", "2027-02-06 21:30")

    actie = feesten.acties_van(db, feest["id"])[0]
    assert (actie["tekst"], actie["vanaf"], actie["tot"]) == ("4 voor 8", "2027-02-06 19:45", "2027-02-07 03:00")

    taken = {t["titel"]: t for t in feesten.taken_van(db, feest["id"])}
    assert taken["Versiering"]["deadline"] == "2027-02-04" and [m["naam"] for m in taken["Versiering"]["mensen"]] == ["bo"]
    tellen = taken["Tellen na het feest"]  # wie er niet meer is, valt weg: dan voor jezelf, en pas op de dag zelf te zien
    assert [m["naam"] for m in tellen["mensen"]] == ["admin"] and (tellen["deadline"], tellen["start_op"]) == ("2027-02-07", "2027-02-06")
    assert tellen["omschrijving"] == "Voor Carnaval op 6-2"

    # Het vorige feest blijft zoals het was.
    assert [d["moment"] for d in feesten.dias_van(db, halloween["map_id"])] == [None, None, "2026-10-31 17:30"]
    assert feesten.map_van(db, halloween["map_id"])["vanaf"] == "2026-10-31 15:45" and len(feesten.acties_van(db, halloween["id"])) == 1


def test_zelf_kiezen_wat_er_meegaat(db, halloween):
    admin = db.execute("SELECT id FROM gebruikers WHERE naam = 'admin'").fetchone()[0]
    kaal, klaar = feesten.maak(db, "Bingo", NU_FEEST, None, None, "admin", admin, voorbeeld=halloween, met_map=False, acties=False, taken=False)
    assert klaar == [] and feesten.vind(db, kaal)["map_id"] is None and feesten.taken_van(db, kaal) == []
    leeg, klaar = feesten.maak(db, "Pubquiz", NU_FEEST, "19:00", "23:00", "admin", admin)
    assert klaar == ["een lege map voor de dia's"] and feesten.dias_van(db, feesten.vind(db, leeg)["map_id"]) == []
    # Zonder tijden schuift alles hele dagen op.
    assert feesten.neem_dias_over(db, feesten.vind(db, kaal), feesten.map_van(db, halloween["map_id"])) == 3
    assert feesten.dias_van(db, feesten.vind(db, kaal)["map_id"])[-1]["moment"] == "2027-02-06 17:30"


def test_een_feest_van_voor_deze_versie_heeft_zijn_map_op_de_dag_zelf(db):
    """Zonder koppeling en zonder tijden: de map die die dag begint, en de tijd van het eerste moment."""
    map_id = db.execute("""INSERT INTO kiosk_dia_mappen (naam, actief, vanaf, tot, volgorde, aangemaakt_op)
                           VALUES ('Oud feest', 1, '2026-10-31 15:45', '2026-11-01 02:00', 1, 'x')""").lastrowid
    _dia(db, map_id, "Start", moment="2026-10-31 16:00")
    oud = _feest(db, "Oud feest", TOEN)
    assert [u["map"]["id"] for u in feesten.mappen_bij(db, oud)] == [map_id]
    assert feesten.bekende_tijden(db, oud) == ("16:00", "01:00")
    nieuw = _feest(db, "Nieuw feest", NU_FEEST, "18:00", "01:00")
    feesten.neem_dias_over(db, nieuw, feesten.map_van(db, map_id))
    assert feesten.dias_van(db, feesten.vind(db, nieuw["id"])["map_id"])[0]["moment"] == "2027-02-06 18:00"


def test_wat_je_na_het_overnemen_moet_nakijken(db, halloween):
    dias = {d["titel"]: d for d in feesten.dias_van(db, halloween["map_id"])}
    assert feesten.let_op(dias["Heksenketel"]) == "een prijs" and feesten.let_op(dias["Programma"]) is None
    tijd = db.execute("SELECT 'Kom om 20.00 uur' AS titel, '' AS balk_tekst, 'Op 31 oktober, € 5' AS tekst, NULL AS effect").fetchone()
    assert feesten.let_op(tijd) == "een prijs, een tijd en een datum"


def test_een_andere_dag_en_tijd(db, halloween):
    feest, _ = _carnaval(db, halloween)
    db.execute("UPDATE kiosk_dia_mappen SET tot = '2027-02-07 04:00' WHERE id = ?", (feest["map_id"],))  # zelf gekozen einde
    feesten.wijzig(db, feest, "Carnaval", NU_FEEST + timedelta(days=7), "21:00", "02:00", vandaag=date(2027, 1, 10))
    m = feesten.map_van(db, feest["map_id"])
    assert (m["vanaf"], m["tot"]) == ("2027-02-13 20:45", "2027-02-14 05:00")
    assert feesten.dias_van(db, m["id"])[-1]["moment"] == "2027-02-13 22:30"
    assert feesten.acties_van(db, feest["id"])[0]["tot"] == "2027-02-14 03:00"
    assert {t["titel"]: (t["deadline"], t["start_op"]) for t in feesten.taken_van(db, feest["id"])} == {
        "Versiering": ("2027-02-11", None), "Tellen na het feest": ("2027-02-14", "2027-02-13")}
    # Zonder meeschuiven verandert alleen het feest zelf.
    feesten.wijzig(db, feesten.vind(db, feest["id"]), "Carnaval 2", NU_FEEST, "20:00", "02:00", schuif_mee=False)
    assert feesten.vind(db, feest["id"])["naam"] == "Carnaval 2" and feesten.map_van(db, feest["map_id"])["vanaf"] == "2027-02-13 20:45"


def test_een_feest_dat_niet_doorgaat(db, halloween):
    feest, _ = _carnaval(db, halloween)
    klaar = feesten.taken_van(db, feest["id"])[0]["id"]
    db.execute("UPDATE taken SET afgerond_op = '2027-01-20 10:00' WHERE id = ?", (klaar,))
    assert feesten.verwijder(db, feest["id"])["naam"] == "Carnaval"
    assert feesten.vind(db, feest["id"]) is None and feesten.acties_van(db, feest["id"]) == []
    assert feesten.map_van(db, feest["map_id"])["actief"] == 0 and len(feesten.dias_van(db, feest["map_id"])) == 3
    over = db.execute("SELECT id, evenement_id FROM taken WHERE omschrijving LIKE '%Carnaval%'").fetchall()
    assert [tuple(t) for t in over] == [(klaar, None)]  # wat al gedaan is, blijft in de geschiedenis
    assert feesten.verwijder(db, feest["id"]) is None


# ---------- Bardienst ----------


def test_de_diensten_van_het_vorige_feest_als_voorstel(db, halloween):
    """De dienst van voor het feest hoorde bij de wedstrijddag, en de laatste stopt als het feest stopt."""
    feest, _ = _carnaval(db, halloween)
    assert feesten.voorgestelde_diensten(db, feest, halloween) == [
        {"start": "20:00", "eind": "00:30", "wie": "Bo"}, {"start": "00:30", "eind": "02:00", "wie": "Cas"}]
    feesten.voeg_dienst_toe(db, feest, "20:00", "00:30", "Dirk")
    feesten.voeg_dienst_toe(db, feest, "00:30", "02:00", "Eva")  # na middernacht: op de dag erna
    assert [(b["datum"], b["namen"]) for b in feesten.bardiensten_van(db, feest)] == [("2027-02-06", "Dirk"), ("2027-02-07", "Eva")]
    assert feesten.voorgestelde_diensten(db, feest, halloween) == []
    assert feesten.voorgestelde_diensten(db, feest, None) == []


def test_een_dienst_na_middernacht_van_de_avond_ervoor_hoort_er_niet_bij(db):
    feest = _feest(db, "Toernooi", NU_FEEST, "09:00", "17:00")
    _dienst(db, NU_FEEST, "00:30", "02:00", "Van gisteren")
    _dienst(db, NU_FEEST, "08:30", "13:00", "Ochtend")
    assert [b["namen"] for b in feesten.bardiensten_van(db, feest)] == ["Ochtend"]


# ---------- Hoe het ervoor staat ----------


def test_hoe_het_ervoor_staat(db, halloween):
    feest, _ = _carnaval(db, halloween)
    nu = datetime(2027, 1, 10, 12)
    stand = {o["sleutel"]: (o["stand"], o["kort"]) for o in feesten.onderdelen(db, feest, nu)}
    assert stand == {"dias": ("klaar", "3"), "bardienst": ("open", "nog niemand"), "taken": ("bezig", "0 van 2 klaar"), "bestellen": ("open", "nog niet gedaan")}
    assert feesten.nog_te_doen(db, feest, nu) == "bardienst en bestellen"

    feesten.zet_nodig(db, feest, "bestellen", False)
    feesten.voeg_dienst_toe(db, feest, "20:00", "02:00", "Dirk")
    db.execute("UPDATE kiosk_dia_mappen SET actief = 0 WHERE id = ?", (feest["map_id"],))
    feest = feesten.vind(db, feest["id"])
    assert feesten.niet_nodig(feest) == {"bestellen"} and feesten.nog_te_doen(db, feest, nu) == "dia's"
    assert {o["sleutel"]: o["kort"] for o in feesten.onderdelen(db, feest, nu)}["bardienst"] == "tot 02:00"
    feesten.zet_nodig(db, feest, "bestellen", True)
    assert feesten.niet_nodig(feesten.vind(db, feest["id"])) == set()

    los = _feest(db, "Jeugdtoernooi", NU_FEEST)
    assert feesten.is_klaargezet(db, feest) and not feesten.is_klaargezet(db, los)


def test_tot_wanneer_je_kunt_bestellen(db):
    lev = db.execute("""INSERT INTO leveranciers (naam, actief, besteldagen, bestellen_voor, levertijd_dagen, aangemaakt_op)
                        VALUES ('Groothandel', 1, '1', '12:00', 2, 'x')""").lastrowid
    _product(db, "Pils Proef", leverancier=lev)
    feest = _feest(db, "Carnaval", NU_FEEST, "20:00")  # een zaterdag: de laatste dinsdag ervoor is de 2e
    nu = datetime(2027, 1, 20, 12)
    assert feesten.uiterste_bestelmoment(db, NU_FEEST, nu) == datetime(2027, 2, 2, 12)
    assert feesten.nog_te_doen(db, feest, nu) == "dia's, bardienst en bestellen (uiterlijk 2-2)"
    assert next(t for t in feesten.standaard_taken(db, feest, nu) if t["titel"] == "Bestellen")["deadline"] == date(2027, 2, 2)


# ---------- Hoe het ging en wat je nodig hebt ----------


@pytest.fixture
def geteld(db):
    """Twaalf weken van elke woensdag tellen (per week 24 Pils en 6 Cola), met een feest op een zaterdag waar ervoor en erna
    geteld is: 100 Pils (en op) en 10 Cola. Nieuw is er pas daarna bijgekomen, Oud is er nu niet meer."""
    db.execute("UPDATE producten SET actief = 0")
    nu = datetime(2026, 12, 2, 13)
    feestdag = date(2026, 11, 14)
    ids = {"Pils": _product(db, "Pils", 60, factor=24), "Cola": _product(db, "Cola", 200), "Oud": _product(db, "Oud", 0, actief=0),
           "Nieuw": _product(db, "Nieuw", 0)}
    # Tussen de zondagochtend na het feest en de woensdag erna is de kantine dicht: dan is er niets verkocht.
    momenten = [(datetime(2026, 9, 9, 10) + timedelta(weeks=i), {"Pils": (0 if i == 10 else 24, 60), "Cola": (0 if i == 10 else 6, 50)})
                for i in range(13)]
    momenten += [(datetime(2026, 11, 14, 12), {"Pils": (12, 100), "Cola": (3, 50), "Oud": (0, 9)}),
                 (datetime(2026, 11, 15, 10), {"Pils": (100, 0), "Cola": (10, 40), "Oud": (9, 0)})]
    for moment, regels in sorted(momenten, key=lambda m: m[0]):
        tid = db.execute("INSERT INTO tellingen (datum, naam) VALUES (?, 'Test')", (moment.strftime("%Y-%m-%d %H:%M"),)).lastrowid
        if moment.date() >= date(2026, 11, 25):
            regels = {**regels, "Nieuw": (12, 5)}
        for naam, (verkocht, over) in regels.items():
            db.execute("""INSERT INTO telling_regels (telling_id, product_id, voorraad_voor, geteld_aantal, verkocht, verkoopprijs)
                          VALUES (?, ?, ?, ?, ?, 2)""", (tid, ids[naam], verkocht + over, over, verkocht))
    db.commit()
    return nu, _feest(db, "Themafeest", feestdag, "20:00", "01:00"), ids


def test_hoe_het_ging(db, geteld):
    nu, feest, ids = geteld
    uitkomst = feesten.resultaat(db, feest, nu)
    verkocht = {p["id"]: round(p["aantal"]) for p in uitkomst["producten"]}
    assert verkocht == {ids["Pils"]: 100, ids["Cola"]: 10, ids["Oud"]: 9} and uitkomst["producten"][0]["naam"] == "Pils"
    assert round(uitkomst["omzet"]) == 238 and uitkomst["op"] == {ids["Pils"], ids["Oud"]}
    assert 0 < uitkomst["gewoon"] < 100 and uitkomst["telling"]["datum"] == "2026-11-15 10:00"
    assert {k: round(v) for k, v in feesten.omzetten(db, [feest], nu).items()} == {feest["id"]: 238}
    # Na het feest nog niet geteld, of al voor de eerste telling: dan valt er niets te zeggen.
    assert feesten.resultaat(db, _feest(db, "Straks", date(2026, 12, 12)), nu) is None
    assert feesten.resultaat(db, _feest(db, "Lang geleden", date(2026, 8, 1)), nu) is None


def test_wat_er_besteld_moet_worden(db, geteld):
    nu, toen, ids = geteld
    feest = _feest(db, "Kerstborrel", date(2026, 12, 12), "20:00", "01:00", voorbeeld_id=toen["id"])
    plan = feesten.bestelplan(db, feest, nu)
    regels = {r["naam"]: r for g in plan["groepen"] for r in g["regels"]}
    pils = regels["Pils"]
    assert (pils["verkocht"], pils["was_op"], pils["nodig"]) == (100, True, 130)  # toen op: ruimer
    assert pils["over"] < 60 and pils["colli"] == -(-(130 - pils["over"]) // 24) and pils["besteleenheid"] == "Krat"
    assert regels["Nieuw"]["verkocht"] is None and regels["Nieuw"]["nodig"] >= 1  # was er toen niet: de prognose
    assert [r["naam"] for r in plan["genoeg"]] == ["Cola"] and plan["genoeg"][0]["nodig"] == 11  # een tiende erbij
    assert [r["naam"] for r in plan["toen"]] == ["Oud"]
    assert plan["aantal"] == 2 and not plan["te_vroeg"] and plan["kosten"] == pytest.approx(sum(r["colli"] * r["prijs"] for r in regels.values()))

    db.execute("UPDATE evenementen SET drukte = 150 WHERE id = ?", (feest["id"],))
    drukker = feesten.bestelplan(db, feesten.vind(db, feest["id"]), nu)
    assert next(r for g in drukker["groepen"] for r in g["regels"] if r["naam"] == "Pils")["nodig"] == 195


def test_ver_vooruit_alleen_wat_er_nodig_is(db, geteld):
    nu, toen, ids = geteld
    feest = _feest(db, "Carnaval", date(2027, 2, 6), "20:00", voorbeeld_id=toen["id"])
    plan = feesten.bestelplan(db, feest, nu)
    assert plan["te_vroeg"] and plan["vanaf"] == date(2027, 1, 23) and plan["kosten"] == 0
    assert all(r["colli"] == 0 for g in plan["groepen"] for r in g["regels"])


def test_op_de_bestellijst_zetten(db, geteld):
    nu, toen, ids = geteld
    feest = _feest(db, "Kerstborrel", date(2026, 12, 12), voorbeeld_id=toen["id"])
    bestelvoorstel.zet_bestelaantal(db, ids["Cola"], 3)
    assert feesten.zet_op_bestellijst(db, feest, {ids["Pils"]: 5, ids["Cola"]: 0, ids["Nieuw"]: 0}, "admin", 1) == 1
    gekozen = bestelvoorstel.bijstellingen(db)
    assert gekozen[ids["Pils"]]["eenheden"] == 5 and ids["Cola"] not in gekozen and ids["Nieuw"] not in gekozen
    feest = feesten.vind(db, feest["id"])
    assert feest["besteld_op"] and "bestellen" not in (feesten.nog_te_doen(db, feest, nu) or "")
    regels = {r["naam"]: r for g in feesten.bestelplan(db, feest, nu)["groepen"] for r in g["regels"]}
    assert regels["Pils"]["bestellen"] == 5 and regels["Pils"]["gekozen"] == 5


# ---------- De tv ----------


def test_een_actie_staat_alleen_tijdens_het_feest_op_het_prijzenscherm(app, db):
    from routes.app_api_tv import _specials
    from routes.kiosk.prijzen_gegevens import _acties_actief

    nu = datetime.now()
    feest = _feest(db, "Carnaval", nu.date() + timedelta(days=3))
    for naam, vanaf, tot in (("Altijd", None, None), ("Nu", -1, 1), ("Straks", 1, 2), ("Voorbij", -2, -1)):
        pid = _product(db, naam)
        db.execute("INSERT INTO kiosk_acties (product_id, tekst, actief, evenement_id, vanaf, tot, aangemaakt_op) VALUES (?, 'x', 1, ?, ?, ?, 'x')",
                   (pid, feest["id"] if vanaf else None, *(kiosk_momenten.tekst(nu + timedelta(hours=u)) if u else None for u in (vanaf, tot))))
    db.commit()
    assert [a["product_naam"] for a in _acties_actief(db)] == ["Altijd", "Nu"]
    with app.test_request_context():
        zebra = {a["product"]: a["tekst"] for a in _specials(db)["acties"]}
    assert set(zebra) == {"Altijd", "Nu", "Straks"} and zebra["Altijd"] == "x" and "alleen tijdens Carnaval" in zebra["Straks"]


def test_een_gedeelde_video_blijft_staan(ingelogde_client, db, monkeypatch):
    """Een overgenomen dia heeft hetzelfde bestand: pas bij de laatste dia gaat de video weg."""
    import routes.kiosk.sponsoren_sjablonen as sjablonen

    weg = []
    monkeypatch.setattr(sjablonen, "verwijder_video", weg.append)
    een, twee = (_dia(db, None, t, sjabloon="video_volledig", video="film.mp4") for t in ("Een", "Twee"))
    csrf = _csrf(ingelogde_client)
    ingelogde_client.post(f"/kiosk/sponsoren-leden/sponsoren/{een}/verwijderen", data={"csrf_token": csrf})
    assert weg == []
    ingelogde_client.post(f"/kiosk/sponsoren-leden/sponsoren/{twee}/verwijderen", data={"csrf_token": csrf})
    assert weg == ["film.mp4"]


# ---------- De pagina's ----------


def _post(client, pad, **data):
    return client.post(pad, data={"csrf_token": _csrf(client), **data}, follow_redirects=True)


def test_nog_een_keer_in_een_keer_klaarzetten(ingelogde_client, db, halloween):
    db.execute("UPDATE evenementen SET datum = ? WHERE id = ?", ((VANDAAG - timedelta(days=40)).isoformat(), halloween["id"]))
    db.commit()
    tekst = ingelogde_client.get("/feesten").data.decode()
    assert "Halloween" in tekst and f"/feesten/nieuw?van={halloween['id']}" in tekst and "Er staat nog geen feest gepland" in tekst
    tekst = ingelogde_client.get(f"/feesten/nieuw?van={halloween['id']}").data.decode()
    assert "Te weinig glazen" in tekst and "Halloween feest" in tekst and 'value="16:00" data-van-toen' in tekst and "2 taken" in tekst

    dag = VANDAAG + timedelta(days=10)
    gegevens = dict(naam="Carnaval", datum=dag.isoformat(), begin="20:00", einde="02:00", van=halloween["id"], dias=halloween["map_id"], acties="1", taken="1")
    resp = _post(ingelogde_client, "/feesten/nieuw", **gegevens)
    tekst = resp.data.decode()
    assert "Carnaval staat klaar: 3 dia&#39;s, 1 actie en 2 taken." in tekst and "Genoteerd na Halloween" in tekst
    feest = db.execute("SELECT * FROM evenementen WHERE naam = 'Carnaval'").fetchone()
    assert resp.request.path == f"/feesten/{feest['id']}" and feest["voorbeeld_id"] == halloween["id"]
    # Nog een keer op de knop: er komt geen tweede feest.
    assert "staat er al" in _post(ingelogde_client, "/feesten/nieuw", **gegevens).data.decode()
    assert db.execute("SELECT COUNT(*) FROM evenementen WHERE naam = 'Carnaval'").fetchone()[0] == 1
    assert "Carnaval" in ingelogde_client.get("/feesten").data.decode()


def test_foutjes_bij_het_klaarzetten(ingelogde_client, db):
    for gegevens, melding in (
        (dict(naam="", datum="2027-02-06"), "Geef het feest een naam"),
        (dict(naam="Carnaval", datum=""), "Kies de dag"),
        (dict(naam="Carnaval", datum="2099-02-06"), "Klopt het jaartal"),
        (dict(naam="Carnaval", datum=(VANDAAG - timedelta(days=2)).isoformat()), "al geweest"),
    ):
        tekst = _post(ingelogde_client, "/feesten/nieuw", **gegevens).data.decode()
        assert melding in tekst and db.execute("SELECT COUNT(*) FROM evenementen").fetchone()[0] == 0
    assert 'value="Carnaval"' in tekst  # wat er is ingevuld, blijft staan


def test_een_evenement_van_de_prognose_alsnog_klaarzetten(ingelogde_client, db, halloween):
    dag = VANDAAG + timedelta(days=9)
    los = _feest(db, "Jeugdtoernooi", dag)
    db.execute("UPDATE evenementen SET datum = ? WHERE id = ?", ((VANDAAG - timedelta(days=40)).isoformat(), halloween["id"]))
    db.commit()
    tekst = ingelogde_client.get(f"/feesten/{los['id']}").data.decode()
    assert "Al eens zoiets gedaan?" in tekst and "Nieuwe map" not in tekst
    resp = _post(ingelogde_client, "/feesten/nieuw", voor=los["id"], van=halloween["id"], naam="Jeugdtoernooi", datum=dag.isoformat(),
                 begin="10:00", einde="17:00", dias="leeg", acties="1")
    assert resp.request.path == f"/feesten/{los['id']}"
    feest = feesten.vind(db, los["id"])
    assert (feest["begin_tijd"], feest["voorbeeld_id"]) == ("10:00", halloween["id"]) and feest["map_id"]
    assert len(feesten.acties_van(db, los["id"])) == 1 and feesten.taken_van(db, los["id"]) == []


def test_de_onderdelen_op_de_pagina(ingelogde_client, db, halloween, monkeypatch):
    gestuurd = []
    monkeypatch.setattr(mail, "stuur_mail", lambda onderwerp, tekst, naar=None, **k: gestuurd.append((onderwerp, tekst, naar)))
    db.execute("UPDATE gebruikers SET email = 'bo@voorbeeld.nl' WHERE naam = 'bo'")
    dag = VANDAAG + timedelta(days=10)
    feest = _feest(db, "Pubquiz", dag, "19:00", "23:00")
    pad, pils = f"/feesten/{feest['id']}", _product(db, "Pils Proef")
    bo = db.execute("SELECT id FROM gebruikers WHERE naam = 'bo'").fetchone()[0]

    assert "hoort nog bij" not in _post(ingelogde_client, pad + "/dias", keuze=f"kopie:{halloween['map_id']}").data.decode()
    assert len(feesten.dias_van(db, feesten.vind(db, feest["id"])["map_id"])) == 3
    assert "Kies waar de dia" in _post(ingelogde_client, pad + "/dias", keuze="onzin").data.decode()

    assert "Kies een product" in _post(ingelogde_client, pad + "/actie", product_id="x").data.decode()
    assert "2 halen 1 betalen" in _post(ingelogde_client, pad + "/actie", product_id=pils, tekst="2 halen 1 betalen").data.decode()
    actie = feesten.acties_van(db, feest["id"])[0]
    assert actie["vanaf"] == f"{dag} 18:45"

    tekst = _post(ingelogde_client, pad + "/bardienst", start=["19:00", "23:00", "00:10", ""], eind=["23:00", "", "01:00", ""],
                  namen=["Dirk", "Eva", "Fay", ""]).data.decode()
    assert "De dienst van Eva is niet opgeslagen" in tekst and "2 bardiensten staan" in tekst
    diensten = feesten.bardiensten_van(db, feest)
    assert [(d["namen"], d["datum"]) for d in diensten] == [("Dirk", dag.isoformat()), ("Fay", (dag + timedelta(days=1)).isoformat())]
    assert "Vul in wie er bardienst heeft" in _post(ingelogde_client, pad + "/bardienst", start="19:00", eind="20:00", namen=" ").data.decode()

    voorstel = feesten.standaard_taken(db, feest)
    _post(ingelogde_client, pad + "/taken", kies=["0", "1", "99"], titel_0=voorstel[0]["titel"], titel_1=voorstel[1]["titel"],
          datum_0=dag.isoformat(), wie_0=bo, datum_1="", wie_1="", titel_eigen="Quizmaster bellen", datum_eigen="", wie_eigen=bo)
    taken = {t["titel"]: [m["naam"] for m in t["mensen"]] for t in feesten.taken_van(db, feest["id"])}
    assert taken == {"Bardienst rondmaken": ["bo"], "Bestellen": ["admin"], "Quizmaster bellen": ["bo"]}
    assert len(gestuurd) == 1 and gestuurd[0][2] == "bo@voorbeeld.nl"  # één mail met allebei de taken, en niet aan jezelf
    assert "Bardienst rondmaken" in gestuurd[0][1] and "Quizmaster bellen" in gestuurd[0][1]
    assert "Vink een taak aan" in _post(ingelogde_client, pad + "/taken").data.decode()

    for soort, nummer in (("actie", actie["id"]), ("dienst", diensten[1]["id"]), ("taak", feesten.taken_van(db, feest["id"])[0]["id"])):
        _post(ingelogde_client, pad + "/weg", soort=soort, nummer=nummer)
        assert "al niet meer" in _post(ingelogde_client, pad + "/weg", soort=soort, nummer=nummer).data.decode()
    # Een taak van iets anders haal je hier niet weg.
    ander = feesten.taken_van(db, halloween["id"])[0]["id"]
    _post(ingelogde_client, pad + "/weg", soort="taak", nummer=ander)
    assert len(feesten.taken_van(db, halloween["id"])) == 2 and len(feesten.bardiensten_van(db, feest)) == 1

    assert "niet nodig voor dit feest" in _post(ingelogde_client, pad + "/bijwerken", onderdeel="bestellen", nodig="0").data.decode()
    _post(ingelogde_client, pad + "/bijwerken", onderdeel="bestellen", nodig="1")
    _post(ingelogde_client, pad + "/bijwerken", voorbeeld=99999, drukte=150)
    feest = feesten.vind(db, feest["id"])
    assert (feest["niet_nodig"], feest["voorbeeld_id"], feest["drukte"]) == ("", None, 150)


def test_een_lege_map_of_een_map_die_er_al_is(ingelogde_client, db):
    dag = VANDAAG + timedelta(days=10)
    een, twee = _feest(db, "Een", dag, "19:00", "23:00"), _feest(db, "Twee", dag, "19:00", "23:00")
    _post(ingelogde_client, f"/feesten/{een['id']}/dias", keuze="leeg")
    m = feesten.map_van(db, feesten.vind(db, een["id"])["map_id"])
    assert (m["naam"], m["vanaf"]) == ("Een", f"{dag} 18:45")
    los = db.execute("INSERT INTO kiosk_dia_mappen (naam, actief, volgorde, aangemaakt_op) VALUES ('Los', 1, 9, 'x')").lastrowid
    db.commit()
    _post(ingelogde_client, f"/feesten/{twee['id']}/dias", keuze=f"map:{los}")
    assert feesten.vind(db, twee["id"])["map_id"] == los and feesten.map_van(db, los)["vanaf"] == f"{dag} 18:45"  # anders draaide hij altijd


def test_wijzigen_en_weghalen(ingelogde_client, db):
    dag, later = VANDAAG + timedelta(days=10), VANDAAG + timedelta(days=17)
    feest = _feest(db, "Pubquiz", dag, "19:00", "23:00")
    _dienst(db, dag, "19:00", "23:00", "Dirk")
    pad = f"/feesten/{feest['id']}"
    _post(ingelogde_client, pad + "/dias", keuze="leeg")
    assert "Geef het feest een naam" in _post(ingelogde_client, pad + "/wijzigen", naam=" ", datum=later.isoformat()).data.decode()
    tekst = _post(ingelogde_client, pad + "/wijzigen", naam="Pubquiz", datum=later.isoformat(), begin="20:00", einde="23:00", schuif_mee="1").data.decode()
    assert "mee verschoven" in tekst and f"De bardienst van {dag.day}-{dag.month} staat nog op die dag" in tekst
    map_id = feesten.vind(db, feest["id"])["map_id"]
    assert feesten.map_van(db, map_id)["vanaf"] == f"{later} 19:45"
    tekst = _post(ingelogde_client, pad + "/verwijderen").data.decode()
    assert "Pubquiz is weggehaald" in tekst and feesten.map_van(db, map_id)["actief"] == 0
    assert "staat er niet (meer)" in _post(ingelogde_client, pad + "/verwijderen").data.decode()


def test_bestellen_vanaf_de_pagina(ingelogde_client, db):
    feest = _feest(db, "Pubquiz", VANDAAG + timedelta(days=5), "19:00", "23:00")
    pils, kroket = _product(db, "Pils Proef"), _product(db, "Kroket Proef", categorie="Keuken")
    tekst = _post(ingelogde_client, f"/feesten/{feest['id']}/op-de-bestellijst", **{f"aantal_{pils}": "4", f"aantal_{kroket}": "2", "aantal_x": "3"}).data.decode()
    assert "1 product staat op de bestellijst voor Pubquiz" in tekst and "op de bestellijst gezet op" in tekst
    assert {pid: r["eenheden"] for pid, r in bestelvoorstel.bijstellingen(db).items()} == {pils: 4}  # keuken is boodschappenlijst
    assert "Er zijn nog te weinig tellingen" in ingelogde_client.get(f"/feesten/{feest['id']}/bestellen").data.decode()


def test_na_het_feest(ingelogde_client, db, geteld):
    """Wat er verkocht is, een notitie voor de volgende keer, en niets meer toe te voegen."""
    _, feest, _ = geteld
    if feesten.datum_van(feest) >= VANDAAG:
        pytest.skip("de klok van deze computer staat voor het feest van de test")
    pad = f"/feesten/{feest['id']}"
    tekst = ingelogde_client.get(pad).data.decode()
    assert f'data-lazy-bron="{pad}/resultaat"' in tekst and "Nog een keer" in tekst and "Taken klaarzetten" not in tekst
    tekst = ingelogde_client.get(pad + "/resultaat").data.decode()
    assert "Zo ging het" in tekst and "&euro; 238" in tekst and "Meest verkocht" in tekst
    assert "238" in ingelogde_client.get("/feesten/omzet").data.decode()
    assert "Notitie opgeslagen" in _post(ingelogde_client, pad + "/bijwerken", notitie="Meer glazen\r\nEn een dj ").data.decode()
    assert feesten.vind(db, feest["id"])["notitie"] == "Meer glazen\nEn een dj"


def test_een_oud_feest_laat_de_dias_van_die_dag_zien(ingelogde_client, db):
    """Een feest van voor 2.30.0 heeft geen eigen map: dan staan bij Dia's de mappen die die dag begonnen."""
    dag = VANDAAG - timedelta(days=30)
    map_id = db.execute("""INSERT INTO kiosk_dia_mappen (naam, actief, vanaf, tot, volgorde, aangemaakt_op)
                           VALUES ('Oud feest', 0, ?, ?, 1, 'x')""", (f"{dag} 15:45", f"{dag + timedelta(days=1)} 02:00")).lastrowid
    _dia(db, map_id, "Start", moment=f"{dag} 16:00")
    oud, kaal = _feest(db, "Oud feest", dag), _feest(db, "Bingo", dag - timedelta(days=7))
    tekst = ingelogde_client.get(f"/feesten/{oud['id']}").data.decode()
    assert "Op de tv stonden" in tekst and f'#groep-{map_id}">Oud feest</a> (1 dia).' in tekst
    assert "Er waren geen dia's." in ingelogde_client.get(f"/feesten/{kaal['id']}").data.decode()


def test_alleen_voor_beheerders_en_alleen_drukke_evenementen(app, ingelogde_client, db):
    dag = VANDAAG + timedelta(days=4)
    feest = _feest(db, "Pubquiz", dag)
    lunch = _feest(db, "Lunch", dag, soort="rustig")
    for pad in (f"/feesten/{lunch['id']}", "/feesten/9999"):
        resp = ingelogde_client.get(pad, follow_redirects=True)
        assert resp.request.path == "/feesten" and "staat er niet (meer)" in resp.data.decode()
    assert "Lunch" not in ingelogde_client.get("/feesten").data.decode()
    assert ingelogde_client.get("/feesten/9999/bestellen").data == b""

    _maak_vrijwilliger(db, "voorraadhulp", "voorraad,kantine_tv")
    client = app.test_client()
    _login(client, "voorraadhulp")
    assert client.get(f"/feesten/{feest['id']}", follow_redirects=True).request.path != f"/feesten/{feest['id']}"
    assert _post(client, f"/feesten/{feest['id']}/verwijderen").status_code in (200, 403) and feesten.vind(db, feest["id"])
    tekst = client.get("/agenda").data.decode()
    assert "Pubquiz" in tekst and f'"/feesten/{feest["id"]}' not in tekst  # geen link naar een pagina die niet opengaat
    assert client.get(f"/kiosk/feesten/{feest['id']}/affiche").status_code == 200  # wel het voorbeeld voor de tv (2.35.0)
    assert 'href="/agenda"' in client.get("/").data.decode()


# ---------- De rest van de site ----------


def test_op_het_overzicht_wat_er_nog_moet_gebeuren(ingelogde_client, db):
    los = _feest(db, "Jeugdtoernooi", VANDAAG + timedelta(days=12))
    feest = _feest(db, "Carnaval", VANDAAG + timedelta(days=13), "20:00", "02:00")
    tekst = ingelogde_client.get("/").data.decode()
    assert f'href="/feesten/{feest["id"]}"' in tekst and "Nog te doen: dia&#39;s, bardienst en bestellen" in tekst
    assert "Jeugdtoernooi" not in tekst  # een los evenement pas in de laatste week
    db.execute("UPDATE evenementen SET datum = ? WHERE id = ?", ((VANDAAG + timedelta(days=3)).isoformat(), los["id"]))
    for onderdeel in ("dias", "bardienst", "bestellen"):
        feesten.zet_nodig(db, feesten.vind(db, feest["id"]), onderdeel, False)
    tekst = ingelogde_client.get("/").data.decode()
    assert "Zet de dia&#39;s, de bardienst en de bestelling klaar" in tekst and "Carnaval" not in tekst


def test_een_klaargezet_feest_haal_je_niet_per_ongeluk_weg_bij_de_prognose(ingelogde_client, db):
    dag = VANDAAG + timedelta(days=12)
    resp = _post(ingelogde_client, "/prognose/evenement", datum=dag.isoformat(), naam="Jeugdtoernooi", soort="druk")
    assert "zet je klaar bij Start, Feesten" in resp.data.decode()
    los = db.execute("SELECT * FROM evenementen WHERE naam = 'Jeugdtoernooi'").fetchone()
    feest = _feest(db, "Carnaval", dag, "20:00", "02:00")
    tekst = ingelogde_client.get("/agenda").data.decode()
    assert "Naar het feest" in tekst and "Feest klaarzetten" in tekst
    assert f"/prognose/evenement/{los['id']}/verwijderen" in tekst and f"/prognose/evenement/{feest['id']}/verwijderen" not in tekst
    assert "Haal het daar weg" in _post(ingelogde_client, f"/prognose/evenement/{feest['id']}/verwijderen").data.decode()
    assert "Evenement verwijderd" in _post(ingelogde_client, f"/prognose/evenement/{los['id']}/verwijderen").data.decode()
    assert feesten.vind(db, feest["id"]) and not feesten.vind(db, los["id"])
