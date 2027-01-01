"""Je eigen agenda met wedstrijden, bardiensten en evenementen (2.32.0, herschreven in 2.36.0, wedstrijd_agenda.py): een team
volgen, losse wedstrijden en evenementen kiezen en "ik heb bardienst", hoe dat in je telefoonagenda staat (iCalendar, RFC 5545)
achter een geheime link, en de vinkjes die meegaan als de teamagenda een wedstrijd verzet. Alles met verzonnen teams,
tegenstanders en feesten."""

import re
import sqlite3
from datetime import date, datetime, timedelta, timezone

import pytest
from conftest import stel_csrf_token_in
from test_afgelaste_wedstrijden import _ics, _ververs
from test_secties_rechten import _login, _maak_vrijwilliger

import feesten
import wedstrijd_agenda
from database.migraties import _migreer_kolommen
from helpers.tijd import vandaag_amsterdam
from rechten import GEBRUIK_NIET_LOGGEN, KORT_LEZEN, OPEN_ENDPOINTS
from wedstrijd_agenda import ALLE_TEAMS, afspraken, agenda_voor, maak_ics, mijn_dagen, titel

ZATERDAG = date(2027, 1, 9)
BEGIN = date(2027, 1, 1)  # de dag waarop er in deze tests gekeken wordt
EEN, TWEE, DRIE, JO19 = (f"Blauw Geel'15 {team}" for team in ("1", "2", "3", "JO19-1"))
AJAX = {"X-Requested-With": "fetch"}


def _id(db, naam="admin"):
    return db.execute("SELECT id FROM gebruikers WHERE naam = ?", (naam,)).fetchone()["id"]


def _wedstrijd(db, dag, tijd, omschrijving, team=EEN, thuis=1, afgelast=0, locatie=None):
    db.execute(
        "INSERT INTO wedstrijden (team, datum, tijd, omschrijving, thuis, afgelast, locatie) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (team, dag.isoformat(), tijd, omschrijving, thuis, afgelast, locatie),
    )
    db.commit()
    return db.execute("SELECT MAX(id) FROM wedstrijden").fetchone()[0]


def _zaterdag(db):
    """Drie thuiswedstrijden op één dag (10:00, 12:00 en 14:30) en een uitwedstrijd (15:00)."""
    return (
        _wedstrijd(db, ZATERDAG, "10:00", "Blauw Geel'15 JO19-1-VV Voorbeeld JO19-1", team=JO19),
        _wedstrijd(db, ZATERDAG, "12:00", "Blauw Geel'15 2-SC Testdorp 3", team=TWEE),
        _wedstrijd(db, ZATERDAG, "14:30", "Blauw Geel'15 1-VV Voorbeeld 1"),
        _wedstrijd(db, ZATERDAG, "15:00", "FC Elders 4-Blauw Geel'15 3", team=DRIE, thuis=0),
    )


def _vink(db, agenda=(), bardienst=(), dag=ZATERDAG, wie="admin"):
    """De vinkjes van een dag zoals ze op de Agenda staan: in mijn agenda, en ik heb bardienst."""
    getoond = {r["id"] for r in db.execute("SELECT id FROM wedstrijden WHERE datum = ?", (dag.isoformat(),))}
    wedstrijd_agenda.zet_dag(db, _id(db, wie), dag, getoond, set(agenda), set(bardienst))
    db.commit()


def _volg(db, *teams, sinds=BEGIN, wie="admin"):
    """Precies deze teams volgen: [(team, 'thuis' of 'uit')]."""
    wedstrijd_agenda.zet_volgen(db, _id(db, wie), set(wedstrijd_agenda.volgt(db, _id(db, wie))) | set(teams), set(teams), sinds)
    db.commit()


def _dag(db, dag=ZATERDAG, wie="admin"):
    return mijn_dagen(db, _id(db, wie), dag, dag)[dag.isoformat()]


def _agenda(db, wie="admin", vandaag=BEGIN):
    """Wat er in de agenda-app staat: [(titel, begin, eind)]."""
    return [
        (titel(a), *(f"{a[moment]:%H:%M}" if a[moment] else None for moment in ("begin", "eind")))
        for a in afspraken(mijn_dagen(db, _id(db, wie), vandaag - timedelta(days=30)), vandaag)
    ]


def _titels(db, **kwargs):
    return [regel[0] for regel in _agenda(db, **kwargs)]


# ---------- Ik heb bardienst: wanneer begint en eindigt hij? ----------


@pytest.mark.parametrize("bij, begin, eind", [
    ("10:00", "09:00", "11:45"),  # de eerste: een uur eerder; er komen er nog twee, dus klaar als hij is afgelopen
    ("12:00", "12:00", "13:45"),  # midden op de dag: van aftrap tot eind
    ("14:30", "14:30", "17:15"),  # de laatste: nog een uur erna
    ("10:00 12:00", "09:00", "13:45"),
    ("12:00 14:30", "12:00", "17:15"),
    ("10:00 14:30", "09:00", "17:15"),
    ("10:00 12:00 14:30", "09:00", "17:15"),
])
def test_bardienst_begint_een_uur_voor_de_eerste_en_duurt_tot_een_uur_na_de_laatste(db, bij, begin, eind):
    per_tijd = dict(zip(("10:00", "12:00", "14:30"), _zaterdag(db), strict=False))
    _vink(db, bardienst=[per_tijd[tijd] for tijd in bij.split()])

    dienst = _dag(db)["bardienst"]

    assert (f"{dienst['begin']:%H:%M}", f"{dienst['eind']:%H:%M}") == (begin, eind)
    assert [w["tijd"] for w in dienst["wedstrijden"]] == bij.split()
    assert ("een uur voor de eerste" in dienst["uitleg"]) is (begin == "09:00")
    assert ("een uur na de laatste" in dienst["uitleg"]) is (eind == "17:15")


def test_is_er_maar_een_thuiswedstrijd_dan_ben_je_er_een_uur_voor_en_een_uur_na(db):
    wedstrijd = _wedstrijd(db, ZATERDAG, "14:30", "Blauw Geel'15 1-VV Voorbeeld 1")
    _vink(db, bardienst=[wedstrijd])

    assert _agenda(db) == [("Bardienst: Blauw-Geel 1 - VV Voorbeeld 1", "13:30", "17:15")]
    assert _dag(db)["bardienst"]["uitleg"] == "Van een uur voor de wedstrijd tot een uur erna."


def test_een_afgelaste_wedstrijd_telt_niet_als_eerste_of_laatste(db):
    vroeg, midden, laat, _ = _zaterdag(db)
    _vink(db, bardienst=[vroeg, midden])
    db.execute("UPDATE wedstrijden SET afgelast = 1 WHERE id IN (?, ?)", (vroeg, laat))
    db.commit()

    # 12:00 is nu de enige die doorgaat; dat de andere is afgelast, staat in de tekst eronder.
    assert _agenda(db) == [("Bardienst: Blauw-Geel 2 - SC Testdorp 3", "11:00", "14:45")]
    tekst = wedstrijd_agenda.beschrijving(_dag(db)["bardienst"])
    assert "12:00 Blauw-Geel 2 - SC Testdorp 3\nAfgelast: Blauw-Geel JO19-1 - VV Voorbeeld JO19-1" in tekst


def test_zonder_aanvang_is_je_bardienst_een_afspraak_voor_de_hele_dag(db):
    zonder = _wedstrijd(db, ZATERDAG, None, "Blauw Geel'15 1-VV Voorbeeld 1")
    _vink(db, bardienst=[zonder])

    ics = agenda_voor(db, _id(db), BEGIN)

    assert _dag(db)["bardienst"]["begin"] is None
    assert "DTSTART;VALUE=DATE:20270109\r\n" in ics and "DTEND;VALUE=DATE:20270110\r\n" in ics
    assert "TRANSP:TRANSPARENT" in ics  # de hele dag bezet zou niet kloppen


def test_op_een_avond_7_tegen_7_duren_de_wedstrijden_kort(db):
    team = "Blauw Geel'15 18+1"
    for tijd, tegen in (("19:30", "VV Voorbeeld 18+1"), ("20:00", "SC Testdorp 18+2"), ("20:30", "FC Elders 18+1")):
        _wedstrijd(db, ZATERDAG, tijd, f"{team}-{tegen}", team=team)
    wedstrijd_agenda.zet_hele_dag(db, _id(db), ZATERDAG, True)

    assert _agenda(db) == [("Bardienst: Blauw-Geel 18+1 (3 wedstrijden)", "18:30", "22:00")]
    _vink(db, agenda=[w["id"] for w in _dag(db)["thuis"]])  # alleen de wedstrijden zelf: één afspraak, geen drie
    wedstrijd_agenda.zet_hele_dag(db, _id(db), ZATERDAG, False)
    _volg(db, (team, "thuis"))
    assert _agenda(db) == [("Thuis: Blauw-Geel 18+1 (3 wedstrijden)", "19:30", "21:00")]


# ---------- Wat er in je agenda komt ----------


def test_een_team_volgen_zet_al_zijn_wedstrijden_erin_ook_die_er_later_bij_komen(db):
    _zaterdag(db)
    _volg(db, (EEN, "thuis"), (DRIE, "uit"))
    assert _agenda(db) == [
        ("Thuis: Blauw-Geel 1 - VV Voorbeeld 1", "14:30", "16:15"),
        ("Uit: FC Elders 4 - Blauw-Geel 3", "15:00", "16:45"),
    ]

    later = ZATERDAG + timedelta(days=7)
    _wedstrijd(db, later, "12:00", "SC Testdorp 1-Blauw Geel'15 1", thuis=0)  # uit: daar volgt hij dit team niet
    _wedstrijd(db, later, "13:00", "VV Voorbeeld 5-Blauw Geel'15 3", team=DRIE, thuis=0)
    assert _titels(db)[2:] == ["Uit: VV Voorbeeld 5 - Blauw-Geel 3"]

    _volg(db, (ALLE_TEAMS, "uit"))
    assert _titels(db) == ["Uit: FC Elders 4 - Blauw-Geel 3", "Uit: SC Testdorp 1 - Blauw-Geel 1", "Uit: VV Voorbeeld 5 - Blauw-Geel 3"]
    _volg(db)
    assert _agenda(db) == []


def test_een_team_volgen_geldt_vanaf_de_dag_dat_je_het_aanvinkt(db):
    _wedstrijd(db, BEGIN - timedelta(days=7), "14:30", "Blauw Geel'15 1-SC Testdorp 1")
    _wedstrijd(db, BEGIN + timedelta(days=7), "14:30", "Blauw Geel'15 1-VV Voorbeeld 1")
    _volg(db, (EEN, "thuis"))

    assert _titels(db) == ["Thuis: Blauw-Geel 1 - VV Voorbeeld 1"]
    # Is die wedstrijd geweest, dan blijft hij staan, ook als je het vinkje later nog eens bewaart.
    _volg(db, (EEN, "thuis"), sinds=BEGIN + timedelta(days=14))
    assert _titels(db, vandaag=BEGIN + timedelta(days=14)) == ["Thuis: Blauw-Geel 1 - VV Voorbeeld 1"]


def test_een_losse_wedstrijd_erbij_of_er_juist_uit(db):
    vroeg, midden, laat, uit = _zaterdag(db)
    _volg(db, (EEN, "thuis"))
    _vink(db, agenda=[uit])  # wel de uitwedstrijd, niet die van het team dat hij volgt

    assert _titels(db) == ["Uit: FC Elders 4 - Blauw-Geel 3"]
    assert [w["in_agenda"] for w in _dag(db)["thuis"]] == [False, False, False]

    # Zet hij alles terug zoals het vanzelf zou zijn, dan hoeft er niets bewaard te blijven.
    _vink(db, agenda=[laat])
    assert _titels(db) == ["Thuis: Blauw-Geel 1 - VV Voorbeeld 1"]
    assert db.execute("SELECT COUNT(*) FROM wedstrijd_aanwezig").fetchone()[0] == 0


def test_bardienst_en_het_vinkje_voor_je_agenda_horen_bij_elkaar(db):
    vroeg, midden, laat, _ = _zaterdag(db)

    def stand(wedstrijd):
        w = next(w for w in _dag(db)["thuis"] if w["id"] == wedstrijd)
        return w["bardienst"], w["in_agenda"]

    _vink(db, bardienst=[midden])  # alleen "ik heb bardienst": dan staat hij ook in je agenda
    assert stand(midden) == (True, True)
    _vink(db, agenda=[midden])  # de bardienst weg: je had de wedstrijd zelf niet gekozen
    assert stand(midden) == (False, False)

    _vink(db, agenda=[midden])  # nu wel zelf gekozen, en daarna bardienst
    _vink(db, agenda=[midden], bardienst=[midden])
    _vink(db, agenda=[midden])
    assert stand(midden) == (False, True)

    _vink(db, agenda=[midden], bardienst=[midden])
    _vink(db, bardienst=[midden])  # uit je agenda: dan is ook de bardienst weg
    assert stand(midden) == (False, False)


def test_bij_een_uitwedstrijd_is_er_geen_bardienst_bij_ons(db):
    *_, uit = _zaterdag(db)
    _vink(db, bardienst=[uit])
    assert _agenda(db) == [] and _dag(db)["bardienst"] is None


def test_alleen_wat_er_op_de_pagina_stond_verandert(db):
    vroeg, midden, laat, _ = _zaterdag(db)
    _vink(db, bardienst=[laat])
    wedstrijd_agenda.zet_dag(db, _id(db), ZATERDAG, {vroeg, midden}, {vroeg}, set())  # de pagina kende 'laat' nog niet
    assert _titels(db) == ["Thuis: Blauw-Geel JO19-1 - VV Voorbeeld JO19-1", "Bardienst: Blauw-Geel 1 - VV Voorbeeld 1"]


def test_de_hele_dag_bardienst_is_een_knop(db):
    vroeg, midden, laat, uit = _zaterdag(db)
    db.execute("UPDATE wedstrijden SET afgelast = 1 WHERE id = ?", (vroeg,))
    _vink(db, agenda=[uit])
    assert _dag(db)["meer_thuis"] and not _dag(db)["hele_dag"]

    wedstrijd_agenda.zet_hele_dag(db, _id(db), ZATERDAG, True)
    assert _dag(db)["hele_dag"] and _agenda(db) == [
        ("Bardienst: Blauw-Geel 2 en 1", "11:00", "17:15"), ("Uit: FC Elders 4 - Blauw-Geel 3", "15:00", "16:45")]

    wedstrijd_agenda.zet_hele_dag(db, _id(db), ZATERDAG, False)
    assert _titels(db) == ["Uit: FC Elders 4 - Blauw-Geel 3"]


def test_iedereen_kiest_voor_zichzelf(db):
    vroeg, _, laat, _ = _zaterdag(db)
    _maak_vrijwilliger(db, "vrijwilliger_a", "keuken")
    _vink(db, bardienst=[vroeg])
    _volg(db, (EEN, "thuis"), wie="vrijwilliger_a")

    assert _titels(db) == ["Bardienst: Blauw-Geel JO19-1 - VV Voorbeeld JO19-1"]
    assert _titels(db, wie="vrijwilliger_a") == ["Thuis: Blauw-Geel 1 - VV Voorbeeld 1"]


def test_een_afgelaste_wedstrijd_staat_er_tot_en_met_die_dag_nog_als_afgelast(db):
    _, _, laat, uit = _zaterdag(db)
    _vink(db, agenda=[uit], bardienst=[laat])
    db.execute("UPDATE wedstrijden SET afgelast = 1 WHERE id IN (?, ?)", (laat, uit))
    db.commit()

    for vandaag in (BEGIN, ZATERDAG):
        assert _agenda(db, vandaag=vandaag) == [
            ("Afgelast: Blauw-Geel 1 - VV Voorbeeld 1", "14:30", "16:15"), ("Afgelast: FC Elders 4 - Blauw-Geel 3", "15:00", "16:45")]
    assert _agenda(db, vandaag=ZATERDAG + timedelta(days=1)) == []


# ---------- Namen en adressen ----------


@pytest.mark.parametrize("team, omschrijving, naam", [
    (TWEE, "Blauw Geel'15 2-Potjes 4", "Blauw-Geel 2 - Potjes 4"),
    (JO19, "Blauw Geel'15 JO19-1-VV Voorbeeld JO19-2", "Blauw-Geel JO19-1 - VV Voorbeeld JO19-2"),  # het streepje in JO19-1
    (JO19, "Sint-Voorbeeld JO19-2-Blauw Geel'15 JO19-1", "Sint-Voorbeeld JO19-2 - Blauw-Geel JO19-1"),
    (None, "Blauw Geel'15 JO19-1-Gasten JO19-2", "Blauw-Geel JO19-1 - Gasten JO19-2"),  # het team is nog niet bekend
    (DRIE, "Blauw Geel'15 3 thuis", "Blauw-Geel 3"),  # zelf toegevoegd, zonder tegenstander
    ("Overig", "Thuiswedstrijd", "Thuiswedstrijd"),
    ("Overig", "Veteranentoernooi", "Veteranentoernooi"),
])
def test_een_wedstrijd_heet_zoals_je_hem_opschrijft(team, omschrijving, naam):
    assert wedstrijd_agenda.wedstrijd_naam({"team": team, "omschrijving": omschrijving}) == naam


def test_meer_wedstrijden_in_een_regel_en_in_een_vakje():
    wedstrijden = [{"team": team, "omschrijving": f"{team}-Gasten 1"} for team in (JO19, TWEE, EEN)]
    assert wedstrijd_agenda.namen_samen(wedstrijden) == "Blauw-Geel JO19-1, 2 en 1"
    assert wedstrijd_agenda.teams_kort(wedstrijden) == "JO19-1, 2, 1"
    assert wedstrijd_agenda.teams_kort(wedstrijden[1:]) == "team 2, 1"  # een los cijfer zegt te weinig
    assert wedstrijd_agenda.teams_kort(wedstrijden[:1]) == "JO19-1" and wedstrijd_agenda.teams_kort([]) == ""


@pytest.mark.parametrize("locatie, adres", [
    ("Sportpark Het Voorbeeld Dorpsstraat 12 1234AB TESTDORP GN", "Sportpark Het Voorbeeld Dorpsstraat 12, 1234 AB Testdorp GN"),
    ("Sportpark Noord, Laan 3, 1234 AB 'T ZANDT", "Sportpark Noord, Laan 3, 1234 AB 't Zandt"),
    ("Veld achter de school", "Veld achter de school"),
    (None, None),
])
def test_het_adres_van_een_uitwedstrijd_zoals_een_kaart_het_kent(locatie, adres):
    assert wedstrijd_agenda.adres({"thuis": 0, "locatie": locatie}) == adres


def test_een_thuiswedstrijd_is_altijd_op_ons_eigen_veld():
    assert wedstrijd_agenda.adres({"thuis": 1, "locatie": "sportpark coendersborg"}) == wedstrijd_agenda.THUIS_ADRES


# ---------- Het bestand (RFC 5545) ----------


def _regels(ics):
    """De fysieke regels, en de regels na het ontvouwen (3.1)."""
    assert ics.endswith("\r\n") and "\n" not in ics.replace("\r\n", "")
    fysiek = ics.split("\r\n")[:-1]
    logisch = []
    for regel in fysiek:
        if regel.startswith(" "):
            logisch[-1] += regel[1:]
        else:
            logisch.append(regel)
    return fysiek, logisch


def _gebeurtenissen(ics):
    """Per afspraak zijn regels als dict: {"SUMMARY": ..., "DTSTART;TZID=Europe/Amsterdam": ...}."""
    _, logisch = _regels(ics)
    blokken = "\r\n".join(logisch).split("BEGIN:VEVENT\r\n")[1:]
    return [dict(regel.split(":", 1) for regel in blok.split("\r\nEND:VEVENT")[0].split("\r\n")) for blok in blokken]


def test_het_bestand_volgt_rfc_5545(db):
    vroeg, _, laat, _ = _zaterdag(db)
    _vink(db, bardienst=[vroeg, laat])
    _wedstrijd(db, ZATERDAG + timedelta(days=7), "12:00", "SC Testdorp 1-Blauw Geel'15 1", thuis=0,
               locatie="Sportpark Het Voorbeeld Dorpsstraat 12 1234AB TESTDORP GN")
    _volg(db, (EEN, "uit"))
    nu = datetime(2026, 12, 22, 9, 30, tzinfo=timezone.utc)

    ics = agenda_voor(db, _id(db), date(2026, 12, 22), nu=nu, pagina_url="https://voorbeeld.test/agenda/koppelen")
    fysiek, logisch = _regels(ics)

    assert all(len(regel.encode("utf-8")) <= 75 for regel in fysiek)
    assert logisch[0] == "BEGIN:VCALENDAR" and logisch[-1] == "END:VCALENDAR"
    for onderdeel in ("VCALENDAR", "VTIMEZONE", "DAYLIGHT", "STANDARD", "VEVENT"):
        assert logisch.count(f"BEGIN:{onderdeel}") == logisch.count(f"END:{onderdeel}") >= 1
    for verplicht in ("VERSION:2.0", "PRODID:-//s.v. Blauw-Geel 1915//Kantine Beheer//NL", "TZID:Europe/Amsterdam",
                      "REFRESH-INTERVAL;VALUE=DURATION:PT1H", "X-PUBLISHED-TTL:PT1H", "METHOD:PUBLISH"):
        assert verplicht in logisch

    dienst, uit = _gebeurtenissen(ics)
    assert dienst == {
        "UID": f"wedstrijddag-20270109-{_id(db)}@kantineblauwgeel.nl",
        "DTSTAMP": "20261222T093000Z",
        "DTSTART;TZID=Europe/Amsterdam": "20270109T090000",
        "DTEND;TZID=Europe/Amsterdam": "20270109T171500",
        "SUMMARY": "Bardienst: Blauw-Geel JO19-1 en 1",
        "DESCRIPTION": "10:00 Blauw-Geel JO19-1 - VV Voorbeeld JO19-1\\n14:30 Blauw-Geel 1 - VV Voorbeeld 1\\n\\nVan een uur voor "
                       "de eerste thuiswedstrijd tot een uur na de laatste.\\n\\nWijzigen: https://voorbeeld.test/agenda/koppelen",
        "LOCATION": "Sportpark Coendersborg\\, Kooiweg 4\\, 9722 BZ Groningen",
        "STATUS": "CONFIRMED",
        "TRANSP": "OPAQUE",
    }
    assert uit["SUMMARY"] == "Uit: SC Testdorp 1 - Blauw-Geel 1" and uit["DTSTART;TZID=Europe/Amsterdam"] == "20270116T120000"
    assert uit["DTEND;TZID=Europe/Amsterdam"] == "20270116T134500" and uit["DESCRIPTION"].startswith("Aftrap 12:00\\n\\nWijzigen:")
    assert uit["LOCATION"] == "Sportpark Het Voorbeeld Dorpsstraat 12\\, 1234 AB Testdorp GN"
    assert uit["TRANSP"] == "TRANSPARENT"  # alleen je bardienst houdt je agenda bezet
    assert "URL" not in uit and "\n".join(logisch).count("/agenda/koppelen") == 2  # de link één keer per afspraak


def test_vouwen_breekt_nooit_midden_in_een_teken():
    lang = "Ëénhoorn " * 30  # twee octets per É en ë: de grens valt soms midden in zo'n teken
    regel = f"DESCRIPTION:{wedstrijd_agenda._tekst(lang)}"

    gevouwen = wedstrijd_agenda._vouw(regel)

    assert gevouwen.replace("\r\n ", "") == regel
    assert all(len(deel.encode("utf-8")) <= 75 for deel in gevouwen.split("\r\n"))


def test_tekst_krijgt_backslashes_voor_de_speciale_tekens():
    assert wedstrijd_agenda._tekst("a,b;c\\d\ne") == "a\\,b\\;c\\\\d\\ne"


def test_de_uid_blijft_hetzelfde_als_de_tijd_verschuift(db):
    # Zo werkt de agenda-app de afspraak bij in plaats van er een tweede naast te zetten.
    _, midden, _, uit = _zaterdag(db)
    _vink(db, agenda=[uit], bardienst=[midden])
    voor = _gebeurtenissen(agenda_voor(db, _id(db), BEGIN))
    db.execute("UPDATE wedstrijden SET tijd = '13:00' WHERE id IN (?, ?)", (midden, uit))
    db.commit()
    na = _gebeurtenissen(agenda_voor(db, _id(db), BEGIN))

    assert {g["UID"] for g in voor} == {g["UID"] for g in na} and len({g["UID"] for g in voor}) == 2
    assert {g["DTSTART;TZID=Europe/Amsterdam"] for g in na} == {"20270109T130000"}


def test_zonder_keuzes_is_het_een_lege_maar_geldige_agenda(db):
    _zaterdag(db)
    _, logisch = _regels(agenda_voor(db, _id(db), BEGIN))
    assert "BEGIN:VEVENT" not in logisch and logisch[-1] == "END:VCALENDAR"
    assert maak_ics([], 1).startswith("BEGIN:VCALENDAR\r\n")


# ---------- De pagina Agenda koppelen ----------


def _over(dagen):
    return vandaag_amsterdam() + timedelta(days=dagen)


def _post(client, url, headers=None, **velden):
    return client.post(url, data={"csrf_token": stel_csrf_token_in(client), **velden}, headers=headers or {})


def _html(client, url="/agenda/koppelen", **kwargs):
    resp = client.get(url, **kwargs)
    assert resp.status_code == 200
    return resp.get_data(as_text=True)


def _token(db, wie="admin"):
    return wedstrijd_agenda.link_token(db, _id(db, wie))


def test_een_vrijwilliger_zonder_voorraad_kan_kiezen_en_krijgt_een_eigen_link(client, db):
    _wedstrijd(db, _over(10), "14:30", "Blauw Geel'15 1-VV Voorbeeld 1")
    _maak_vrijwilliger(db, "vrijwilliger_b", "keuken")
    _login(client, "vrijwilliger_b")
    assert "Agenda koppelen</a>" in _html(client, "/agenda")  # de knop staat er voor iedereen

    html = _html(client)
    token = _token(db, "vrijwilliger_b")
    assert f'value="http://localhost/wedstrijden/agenda/{token}.ics"' in html
    assert f'href="webcal://localhost/wedstrijden/agenda/{token}.ics"' in html
    assert "Nog niet gekoppeld." in html and "Nog niets. Vink aan wat je wilt volgen, of kies het per dag." in html
    _html(client)
    assert _token(db, "vrijwilliger_b") == token and _token(db) is None  # de link blijft, en is alleen van deze vrijwilliger

    _post(client, f"/agenda/mijn/{_over(10).isoformat()}", hele_dag="1")
    assert "Bardienst: Blauw-Geel 1 - VV Voorbeeld 1" in _html(client)
    assert mijn_dagen(db, _id(db), _over(10))[_over(10).isoformat()]["bardienst"] is None


def test_teams_volgen_met_en_zonder_javascript(ingelogde_client, db):
    _wedstrijd(db, _over(10), "14:30", "Blauw Geel'15 1-VV Voorbeeld 1")
    _wedstrijd(db, _over(10), "12:00", "FC Elders 4-Blauw Geel'15 3", team=DRIE, thuis=0)
    velden = {"getoond": [f"thuis|{EEN}", f"uit|{EEN}", f"uit|{DRIE}"]}

    resp = _post(ingelogde_client, "/agenda/koppelen/volgen", **velden, volg=[f"thuis|{EEN}", "thuis|Bestaat niet", "ergens|x"])
    assert resp.status_code == 302 and resp.headers["Location"].endswith("/agenda/koppelen")
    assert wedstrijd_agenda.volgt(db, _id(db)) == {(EEN, "thuis"): _over(0).isoformat()}
    assert "Thuis: Blauw-Geel 1 - VV Voorbeeld 1" in _html(ingelogde_client)

    # Met JavaScript gaat alleen het vinkje mee dat je aanraakt, en komen de stukken pagina terug die veranderen.
    antwoord = _post(ingelogde_client, "/agenda/koppelen/volgen", AJAX, getoond="uit|*", volg="uit|*").get_data(as_text=True)
    assert set(re.findall(r'id="(koppel-(?:volgen|voorbeeld|lijst))"', antwoord)) == {"koppel-volgen", "koppel-voorbeeld", "koppel-lijst"}
    assert "Uit: FC Elders 4 - Blauw-Geel 3" in antwoord and "<html" not in antwoord
    vast = re.search(rf'value="uit\|{re.escape(DRIE).replace(chr(39), "&#39;")}"[^>]*>', antwoord.replace("&#x27;", "&#39;")).group(0)
    assert "checked" in vast and "disabled" in vast  # bij Alle teams staan de losse teams vast
    assert set(wedstrijd_agenda.volgt(db, _id(db))) == {(EEN, "thuis"), (ALLE_TEAMS, "uit")}


def test_de_lijst_laat_acht_weken_zien_en_de_rest_met_een_klik(ingelogde_client, db):
    _wedstrijd(db, _over(10), "14:30", "Blauw Geel'15 1-VV Voorbeeld 1")
    _wedstrijd(db, _over(80), "14:30", "Blauw Geel'15 1-SC Testdorp 1")
    _wedstrijd(db, _over(-3), "14:30", "Blauw Geel'15 1-FC Elders 1")

    html = _html(ingelogde_client)
    assert "VV Voorbeeld 1" in html and "SC Testdorp 1" not in html and "Ook de 1 dag daarna laten zien" in html
    html = _html(ingelogde_client, "/agenda/koppelen?alles=1")
    assert "VV Voorbeeld 1" in html and "SC Testdorp 1" in html and "daarna laten zien" not in html
    assert "FC Elders 1" not in html  # wat geweest is, hoef je niet meer te kiezen


@pytest.mark.parametrize("browser, open_", [
    ("Mozilla/5.0 (iPhone; CPU iPhone OS 18_2 like Mac OS X)", "iPhone of iPad"),
    ("Mozilla/5.0 (Linux; Android 15; Pixel 9)", "Android en Google Agenda"),
    ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)", "Mac"),
    ("Mozilla/5.0 (Windows NT 10.0; Win64; x64)", "Windows en Outlook"),
])
def test_de_uitleg_voor_je_eigen_toestel_staat_open(ingelogde_client, browser, open_):
    html = _html(ingelogde_client, headers={"User-Agent": browser})
    assert re.findall(r"<details open><summary>([^<]+)", html) == [open_]
    assert ('href="webcal:' in html) is ("Android" not in browser)  # Google Agenda kan dat niet vanaf een telefoon


# ---------- De vinkjes bij een dag ----------


def test_de_vinkjes_van_een_dag_bewaren(ingelogde_client, db):
    dag = _over(10)
    een = _wedstrijd(db, dag, "12:00", "Blauw Geel'15 2-SC Testdorp 3", team=TWEE)
    twee = _wedstrijd(db, dag, "14:30", "Blauw Geel'15 1-VV Voorbeeld 1")
    url = f"/agenda/mijn/{dag.isoformat()}"
    html = _html(ingelogde_client, f"/agenda?dag={dag.isoformat()}")
    assert f'data-vink="bardienst-{een}"' in html and "Ik heb de hele dag bardienst" in html

    # Zonder JavaScript: terug naar de dag op de Agenda, met een melding.
    resp = _post(ingelogde_client, url, terug="agenda", anker=f"dag-{dag.isoformat()}", getoond=[een, twee], bardienst=[een])
    assert resp.status_code == 302 and resp.headers["Location"].endswith(f"#dag-{dag.isoformat()}")
    html = _html(ingelogde_client, f"/agenda?dag={dag.isoformat()}")
    assert "van 11:00 tot 13:45." in html and "Jouw bardienst: 11:00 tot 13:45" in html
    assert "Dit staat nog niet in je telefoon." in html

    # Met JavaScript: het blok van die dag, met wat er op de kalender en bovenaan verandert.
    antwoord = _post(ingelogde_client, url, AJAX, terug="agenda", hele_dag="1").get_data(as_text=True)
    assert f'id="wedstrijden-{dag.isoformat()}"' in antwoord and "koppel-voorbeeld" not in antwoord and "<html" not in antwoord
    assert 'data-bardienst="1" data-tijd=", van 11:00 tot 17:15"' in antwoord and "Toch geen bardienst" in antwoord
    antwoord = _post(ingelogde_client, url, AJAX, terug="koppelen", hele_dag="0").get_data(as_text=True)
    assert 'data-bardienst=""' in antwoord and 'id="koppel-voorbeeld"' in antwoord
    assert "staat er geen wedstrijd meer in je agenda." in antwoord

    antwoord = _post(ingelogde_client, url, AJAX, terug="agenda", getoond=[een, twee], agenda=[een, twee]).get_data(as_text=True)
    assert "staan er 2 wedstrijden in je agenda." in antwoord


def test_geweest_of_afgelast_is_niet_meer_te_kiezen(ingelogde_client, db):
    for dag, afgelast in ((_over(-3), 0), (_over(10), 1)):
        _wedstrijd(db, dag, "14:30", "Blauw Geel'15 1-VV Voorbeeld 1", afgelast=afgelast)
        html = _html(ingelogde_client, f"/agenda?dag={dag.isoformat()}")
        paneel = re.search(rf'<div class="mw" id="wedstrijden-{dag.isoformat()}">.*?</section>', html, re.S).group(0)
        assert "Blauw-Geel 1 - VV Voorbeeld 1" in paneel and "data-vink" not in paneel


def test_een_dag_die_niet_bestaat_of_niet_ingelogd(app, ingelogde_client, db):
    wedstrijd = _wedstrijd(db, _over(10), "14:30", "Blauw Geel'15 1-VV Voorbeeld 1")
    assert _post(ingelogde_client, "/agenda/mijn/2027-02-31", hele_dag="1").status_code == 404

    buiten = app.test_client()
    evenement = _evenement(db, _over(10), "Nieuwjaarsborrel")
    for url in (f"/agenda/mijn/{_over(10).isoformat()}", f"/agenda/mijn/evenement/{evenement}", "/agenda/koppelen/volgen",
                "/agenda/koppelen/link"):
        resp = _post(buiten, url, getoond=[wedstrijd], bardienst=[wedstrijd], agenda="1")
        assert resp.status_code == 302 and "/login" in resp.headers["Location"]
    assert "/login" in buiten.get("/agenda/koppelen").headers["Location"]
    for tabel in ("wedstrijd_aanwezig", "evenement_agenda", "wedstrijd_agenda_links"):
        assert db.execute(f"SELECT COUNT(*) FROM {tabel}").fetchone()[0] == 0


# ---------- Feesten en andere evenementen (2.37.0) ----------


def _evenement(db, dag, naam, begin=None, eind=None, **velden):
    velden = {"datum": dag.isoformat(), "naam": naam, "begin_tijd": begin, "eind_tijd": eind, "aangemaakt_op": "x", **velden}
    db.execute(f"INSERT INTO evenementen ({', '.join(velden)}) VALUES ({', '.join('?' * len(velden))})", list(velden.values()))
    db.commit()
    return db.execute("SELECT MAX(id) FROM evenementen").fetchone()[0]


def _volg_evenementen(db, aan=True, wie="admin"):
    wedstrijd_agenda.zet_volgen_evenementen(db, _id(db, wie), aan, BEGIN)
    db.commit()


def _kies_evenement(db, evenement, aan, wie="admin"):
    uit = wedstrijd_agenda.zet_evenement(db, _id(db, wie), evenement, aan)
    db.commit()
    return uit


def test_evenementen_volgen_zet_ze_erin_ook_die_er_later_bij_komen(db):
    _evenement(db, BEGIN - timedelta(days=3), "Kerstborrel")
    _evenement(db, ZATERDAG, "Nieuwjaarsborrel", "16:00", "20:00")
    assert _agenda(db) == []  # wie niets kiest, krijgt ook niets

    _volg_evenementen(db)
    assert _agenda(db) == [("Nieuwjaarsborrel", "16:00", "20:00")]  # wat al geweest is, komt er niet alsnog in
    _evenement(db, ZATERDAG + timedelta(days=7), "Pubquiz", "20:00", "00:30")
    assert _titels(db) == ["Nieuwjaarsborrel", "Pubquiz"]

    _volg_evenementen(db, aan=False)
    assert _agenda(db) == []


def test_een_los_evenement_erbij_of_er_juist_uit(db):
    borrel, overleg = _evenement(db, ZATERDAG, "Nieuwjaarsborrel"), _evenement(db, ZATERDAG, "Overleg jeugd")
    assert _kies_evenement(db, borrel, True)["in_agenda"] and _titels(db) == ["Nieuwjaarsborrel"]

    _volg_evenementen(db)
    _kies_evenement(db, overleg, False)
    assert _titels(db) == ["Nieuwjaarsborrel"]
    _kies_evenement(db, overleg, True)  # dat geldt al omdat hij alles volgt, dus er hoeft niets bewaard te blijven
    assert [tuple(r) for r in db.execute("SELECT evenement_id, erbij FROM evenement_agenda")] == [(borrel, 1)]

    _volg_evenementen(db, aan=False)
    assert _titels(db) == ["Nieuwjaarsborrel"]  # die had hij zelf gekozen
    assert _kies_evenement(db, 99999, True) is None


@pytest.mark.parametrize("begin, eind, start, stop, tekst", [
    ("16:00", "20:00", "20270109T160000", "20270109T200000", "Voor de hele club\\, 16:00 tot 20:00\\, 120 mensen"),
    ("20:00", "01:00", "20270109T200000", "20270110T010000", "Voor de hele club\\, 20:00 tot 01:00\\, 120 mensen"),  # na middernacht
    ("20:00", None, "20270109T200000", "20270109T230000", "Voor de hele club\\, vanaf 20:00\\, 120 mensen"),
    (None, "23:00", "20270109", "20270110", "Voor de hele club\\, tot 23:00\\, 120 mensen"),  # zonder begin: de hele dag
    (None, None, "20270109", "20270110", "Voor de hele club\\, 120 mensen"),
])
def test_een_evenement_staat_met_zijn_eigen_tijden_in_je_agenda(db, begin, eind, start, stop, tekst):
    nummer = _evenement(db, ZATERDAG, "Nieuwjaarsborrel", begin, eind, groep="De hele club", personen=120,
                        bijzonderheden="De sleutel ligt bij de buren", notitie="Nog bellen")
    _volg_evenementen(db)

    ics = agenda_voor(db, _id(db), BEGIN, pagina_url="https://voorbeeld.test/agenda/koppelen")
    [afspraak] = _gebeurtenissen(ics)

    soort = "TZID=Europe/Amsterdam" if begin else "VALUE=DATE"
    assert (afspraak[f"DTSTART;{soort}"], afspraak[f"DTEND;{soort}"]) == (start, stop)
    assert afspraak["SUMMARY"] == "Nieuwjaarsborrel"
    assert afspraak["DESCRIPTION"] == f"{tekst}\\n\\nWijzigen: https://voorbeeld.test/agenda/koppelen"
    assert afspraak["LOCATION"] == "Sportpark Coendersborg\\, Kooiweg 4\\, 9722 BZ Groningen"
    assert afspraak["UID"] == f"evenement-{nummer}-{_id(db)}@kantineblauwgeel.nl" and afspraak["TRANSP"] == "TRANSPARENT"
    assert "sleutel" not in ics and "bellen" not in ics  # wat je moet weten blijft op de site: een link kan uitlekken


@pytest.mark.parametrize("naam, type_, staat_er", [
    ("Kerstborrel", "borrel", "Kerstborrel"),
    ("UC 50 jaar", "feest", "Feest: UC 50 jaar"),
    ("Jeugdcommissie", "vergadering", "Vergadering: Jeugdcommissie"),
    ("Verjaardag Kees", "verhuur", "Verjaardag Kees"),  # dan zegt de naam zelf al genoeg
    ("Opruimen", "anders", "Opruimen"),
    ("Opruimen", None, "Opruimen"),
])
def test_vooraan_staat_wat_het_is_als_de_naam_dat_niet_zegt(db, naam, type_, staat_er):
    _evenement(db, ZATERDAG, naam, type=type_)
    _volg_evenementen(db)
    assert _titels(db) == [staat_er]


def test_een_verzet_evenement_schuift_mee_en_een_weggehaald_evenement_verdwijnt(db):
    nummer = _evenement(db, ZATERDAG, "Pubquiz", "20:00", "00:30")
    _kies_evenement(db, nummer, True)
    [voor] = _gebeurtenissen(agenda_voor(db, _id(db), BEGIN))

    feesten.wijzig(db, feesten.vind(db, nummer), "Pubquiz", date(2027, 1, 23), "19:30", "00:30", vandaag=BEGIN)
    [na] = _gebeurtenissen(agenda_voor(db, _id(db), BEGIN))
    assert na["DTSTART;TZID=Europe/Amsterdam"] == "20270123T193000" and na["UID"] == voor["UID"]

    feesten.verwijder(db, nummer)
    assert _agenda(db) == [] and db.execute("SELECT COUNT(*) FROM evenement_agenda").fetchone()[0] == 0


def test_wedstrijd_bardienst_en_feest_op_een_dag_staan_op_volgorde(db):
    vroeg, _, laat, _ = _zaterdag(db)
    _vink(db, agenda=[laat], bardienst=[vroeg])
    _evenement(db, ZATERDAG, "Nieuwjaarsborrel", "13:00", "20:00")
    _volg_evenementen(db)

    assert _titels(db) == ["Bardienst: Blauw-Geel JO19-1 - VV Voorbeeld JO19-1", "Nieuwjaarsborrel", "Thuis: Blauw-Geel 1 - VV Voorbeeld 1"]


def test_evenementen_kiezen_op_agenda_koppelen(ingelogde_client, db):
    _wedstrijd(db, _over(10), "14:30", "Blauw Geel'15 1-VV Voorbeeld 1")
    borrel = _evenement(db, _over(10), "Nieuwjaarsborrel", "16:00", "20:00", groep="De hele club", bijzonderheden="De sleutel")
    _evenement(db, _over(12), "Jeugdcommissie", type="vergadering")  # een dag zonder wedstrijd
    html = _html(ingelogde_client)
    assert f'id="mijn-evenement-{borrel}"' in html and "voor de hele club, 16:00 tot 20:00" in html and "De sleutel" not in html
    assert f'id="dag-{_over(12).isoformat()}"' in html and f'id="wedstrijden-{_over(12).isoformat()}"' not in html

    def volgt():
        return wedstrijd_agenda.volgt_evenementen(db, _id(db)), set(wedstrijd_agenda.volgt(db, _id(db)))

    resp = _post(ingelogde_client, "/agenda/koppelen/volgen", getoond=["evenementen", f"thuis|{EEN}"], volg=["evenementen"])
    assert resp.status_code == 302 and volgt() == (_over(0).isoformat(), set())
    voorbeeld = re.search(r'id="koppel-voorbeeld".*?</section>', _html(ingelogde_client), re.S).group(0)
    assert re.findall(r"<strong>(.*?)</strong><span>(.*?)</span>", voorbeeld) == [
        ("Nieuwjaarsborrel", "16:00 tot 20:00"), ("Vergadering: Jeugdcommissie", "hele dag")]

    # Met JavaScript gaat alleen het vinkje mee dat je aanraakt: een team erbij laat de evenementen dus staan.
    _post(ingelogde_client, "/agenda/koppelen/volgen", AJAX, getoond="uit|*", volg="uit|*")
    assert volgt() == (_over(0).isoformat(), {(ALLE_TEAMS, "uit")})
    antwoord = _post(ingelogde_client, "/agenda/koppelen/volgen", AJAX, getoond="evenementen").get_data(as_text=True)
    assert volgt() == (None, {(ALLE_TEAMS, "uit")}) and "Nog niets." in antwoord and f'id="mijn-evenement-{borrel}"' in antwoord


def test_het_vinkje_bij_een_evenement_met_en_zonder_javascript(client, db):
    dag = _over(10)
    nummer = _evenement(db, dag, "Nieuwjaarsborrel", "16:00", "20:00", bijzonderheden="De sleutel")
    url, paneel = f"/agenda/mijn/evenement/{nummer}", f"/agenda?dag={dag.isoformat()}"
    _maak_vrijwilliger(db, "vrijwilliger_e", "keuken")  # mag op de Agenda niets veranderen, wel voor zichzelf kiezen
    _login(client, "vrijwilliger_e")
    html = _html(client, paneel)
    assert f'id="mijn-evenement-{nummer}"' in html and "In mijn eigen agenda" in html and "De sleutel" not in html
    assert f'id="wedstrijden-{dag.isoformat()}"' not in html  # er wordt niet gespeeld

    resp = _post(client, url, terug="agenda", anker=f"dag-{dag.isoformat()}", agenda="1")
    assert resp.status_code == 302 and resp.headers["Location"].endswith(f"#dag-{dag.isoformat()}")
    html = _html(client, paneel)
    assert "Nieuwjaarsborrel staat in je agenda." in html and "Dit staat nog niet in je telefoon." in html
    assert _titels(db, wie="vrijwilliger_e", vandaag=_over(0)) == ["Nieuwjaarsborrel"] and _titels(db, vandaag=_over(0)) == []

    antwoord = _post(client, url, AJAX, terug="koppelen", agenda="1").get_data(as_text=True)
    assert f'id="mijn-evenement-{nummer}"' in antwoord and 'id="koppel-voorbeeld"' in antwoord and "<html" not in antwoord
    antwoord = _post(client, url, AJAX, terug="agenda").get_data(as_text=True)  # het vinkje uit: dan stuurt de browser het niet mee
    assert 'data-melding="Nieuwjaarsborrel staat niet meer in je agenda."' in antwoord and "koppel-voorbeeld" not in antwoord
    assert "checked" not in antwoord and "data-dag" not in antwoord  # de bardienst op de kalender verandert er niet door
    assert _titels(db, wie="vrijwilliger_e", vandaag=_over(0)) == []

    assert _post(client, "/agenda/mijn/evenement/99999", agenda="1").status_code == 404


def test_een_evenement_dat_geweest_is_heeft_geen_vinkje_meer(ingelogde_client, db):
    nummer = _evenement(db, _over(-3), "Kerstborrel")
    html = _html(ingelogde_client, f"/agenda?dag={_over(-3).isoformat()}")
    assert "Kerstborrel" in html and f'id="mijn-evenement-{nummer}"' not in html


# ---------- De link ----------


def test_de_link_werkt_zonder_inloggen_en_een_nieuwe_vervangt_de_oude(app, ingelogde_client, db):
    wedstrijd = _wedstrijd(db, _over(10), "14:30", "Blauw Geel'15 1-VV Voorbeeld 1")
    _vink(db, bardienst=[wedstrijd], dag=_over(10))
    _html(ingelogde_client)
    oud = _token(db)

    agenda_app = app.test_client()  # zonder sessie, zoals een agenda-app
    resp = agenda_app.get(f"/wedstrijden/agenda/{oud}.ics")
    assert resp.status_code == 200 and resp.headers["Content-Type"] == "text/calendar; charset=utf-8"
    [dienst] = _gebeurtenissen(resp.get_data(as_text=True))
    assert dienst["DTSTART;TZID=Europe/Amsterdam"] == f"{_over(10):%Y%m%d}T133000"
    assert dienst["DESCRIPTION"].endswith("Wijzigen: http://localhost/agenda/koppelen")
    assert db.execute("SELECT COUNT(*) FROM paginabezoeken WHERE endpoint = 'wedstrijden_agenda_ics'").fetchone()[0] == 0
    assert "Gekoppeld: je agenda heeft hem" in _html(ingelogde_client)
    assert "Dit staat nog niet in je telefoon." not in _html(ingelogde_client, f"/agenda?dag={_over(10).isoformat()}")

    _post(ingelogde_client, "/agenda/koppelen/link")
    nieuw = _token(db)
    assert nieuw != oud and "Nog niet gekoppeld." in _html(ingelogde_client)
    assert agenda_app.get(f"/wedstrijden/agenda/{oud}.ics").status_code == 404
    assert agenda_app.get(f"/wedstrijden/agenda/{nieuw}.ics").status_code == 200


def test_gekoppeld_is_hij_als_een_agenda_app_hem_de_laatste_maand_ophaalde(db):
    wedstrijd_agenda.maak_link(db, _id(db))
    nu = datetime(2027, 1, 9, 12, 0)
    assert not wedstrijd_agenda.is_gekoppeld(db, _id(db), nu)

    assert wedstrijd_agenda.noteer_opgehaald(db, _id(db), nu)
    assert not wedstrijd_agenda.noteer_opgehaald(db, _id(db), nu + timedelta(minutes=5))  # niet bij elk verzoek schrijven
    assert wedstrijd_agenda.noteer_opgehaald(db, _id(db), nu + timedelta(hours=1))
    assert wedstrijd_agenda.opgehaald_op(db, _id(db)) == "2027-01-09 13:00"
    assert wedstrijd_agenda.is_gekoppeld(db, _id(db), nu + timedelta(days=29))
    assert not wedstrijd_agenda.is_gekoppeld(db, _id(db), nu + timedelta(days=31))


def test_live_is_de_link_altijd_https(app, db):
    # Achter de proxy van de server kan een verzoek als http binnenkomen; de site zelf bestaat alleen via https.
    _vink(db, bardienst=[_wedstrijd(db, _over(10), "14:30", "Blauw Geel'15 1-VV Voorbeeld 1")], dag=_over(10))
    token = wedstrijd_agenda.maak_link(db, _id(db))
    db.commit()

    resp = app.test_client().get(f"/wedstrijden/agenda/{token}.ics", base_url="http://www.voorbeeld.test")

    [dienst] = _gebeurtenissen(resp.get_data(as_text=True))
    assert dienst["DESCRIPTION"].endswith("Wijzigen: https://www.voorbeeld.test/agenda/koppelen")


def test_een_onbekende_link_of_een_geblokkeerd_account_vindt_niets(app, db):
    _maak_vrijwilliger(db, "vrijwilliger_c", "keuken")
    token = wedstrijd_agenda.maak_link(db, _id(db, "vrijwilliger_c"))
    db.commit()
    agenda_app = app.test_client()
    assert agenda_app.get(f"/wedstrijden/agenda/{token}.ics").status_code == 200

    db.execute("UPDATE gebruikers SET actief = 0 WHERE naam = 'vrijwilliger_c'")
    db.commit()

    assert agenda_app.get(f"/wedstrijden/agenda/{token}.ics").status_code == 404
    assert agenda_app.get("/wedstrijden/agenda/bestaat-niet-maar-is-lang-genoeg.ics").status_code == 404
    assert agenda_app.get("/wedstrijden/agenda/kort.ics").status_code == 404


def test_met_een_account_verdwijnt_ook_alles_van_zijn_agenda(app, ingelogde_client, db):
    # Zo staat het in de privacyverklaring (templates/privacy.html).
    _maak_vrijwilliger(db, "vrijwilliger_d", "keuken")
    wie = _id(db, "vrijwilliger_d")
    wedstrijd = _wedstrijd(db, _over(10), "14:30", "Blauw Geel'15 1-VV Voorbeeld 1")
    evenement = _evenement(db, _over(10), "Nieuwjaarsborrel")
    for naam in ("vrijwilliger_d", "admin"):
        _vink(db, bardienst=[wedstrijd], dag=_over(10), wie=naam)
        _volg(db, (EEN, "uit"), wie=naam)
        _kies_evenement(db, evenement, True, wie=naam)
        _volg_evenementen(db, wie=naam)
        wedstrijd_agenda.maak_link(db, _id(db, naam))
    db.commit()
    token = _token(db, "vrijwilliger_d")
    tabellen = ("wedstrijd_aanwezig", "wedstrijd_volgen", "evenement_agenda", "evenement_volgen", "wedstrijd_agenda_links")

    def bewaard():
        return [[r[0] for r in db.execute(f"SELECT gebruiker_id FROM {tabel} ORDER BY 1")] for tabel in tabellen]

    assert bewaard() == [[_id(db), wie]] * len(tabellen)
    _post(ingelogde_client, f"/accounts/{wie}/verwijderen")

    assert bewaard() == [[_id(db)]] * len(tabellen)  # en die van een ander blijven
    assert app.test_client().get(f"/wedstrijden/agenda/{token}.ics").status_code == 404


def test_alleen_de_link_zelf_staat_open_en_telt_niet_als_bezoek():
    assert "wedstrijden_agenda_ics" in OPEN_ENDPOINTS and "wedstrijden_agenda_ics" in GEBRUIK_NIET_LOGGEN
    assert "wedstrijden_agenda_ics" not in KORT_LEZEN  # hij schrijft op wanneer hij is opgehaald
    assert not OPEN_ENDPOINTS & {"agenda_koppelen", "agenda_volgen", "agenda_mijn_dag", "agenda_mijn_evenement", "agenda_link_nieuw"}


# ---------- De vinkjes van voor 2.36.0 ----------


NIEUWE_KOLOMMEN = (("wedstrijd_aanwezig", "bardienst"), ("wedstrijd_aanwezig", "erbij"), ("wedstrijden", "locatie"))


def _zoals_voor_2_36(db):
    """De database met een vinkje zoals hij live stond: aanwezig, en verder niets."""
    wedstrijd = _wedstrijd(db, _over(5), "14:00", "Blauw Geel'15 3-VV Voorbeeld 4", team=DRIE)
    for tabel, kolom in NIEUWE_KOLOMMEN:
        db.execute(f"ALTER TABLE {tabel} DROP COLUMN {kolom}")
    db.execute("INSERT INTO wedstrijd_aanwezig (gebruiker_id, wedstrijd_id, aangevinkt_op) VALUES (?, ?, 'x')", (_id(db), wedstrijd))
    db.commit()


def test_een_vinkje_van_voor_2_36_is_nu_bardienst(db):
    _zoals_voor_2_36(db)
    _migreer_kolommen(db)
    assert _titels(db, vandaag=_over(0)) == ["Bardienst: Blauw-Geel 3 - VV Voorbeeld 4"]


def test_de_nachtelijke_taak_kan_de_site_voor_zijn(app, db, monkeypatch):
    _zoals_voor_2_36(db)
    _ververs(app, db, monkeypatch, _ics((_d(_over(5)), "Blauw Geel'15 3-VV Voorbeeld 4"), (_d(_over(12)), "Blauw Geel'15 3-SC Testdorp 2")))
    _migreer_kolommen(db)  # de site, daarna: dan is er niets meer te doen
    assert _titels(db, vandaag=_over(0)) == ["Bardienst: Blauw-Geel 3 - VV Voorbeeld 4"]


# ---------- De vinkjes gaan mee met de teamagenda (agenda.py) ----------


def _vinkjes(app):
    """[(datum, omschrijving, bardienst, erbij)] van alle bewaarde keuzes."""
    conn = sqlite3.connect(app.config["DATABASE"])
    rijen = conn.execute(
        """SELECT w.datum, w.omschrijving, a.bardienst, a.erbij FROM wedstrijd_aanwezig a
           JOIN wedstrijden w ON w.id = a.wedstrijd_id ORDER BY w.datum"""
    ).fetchall()
    conn.close()
    return rijen


def _kies(db, datum, omschrijving, bardienst=True, agenda=True):
    rij = db.execute("SELECT id FROM wedstrijden WHERE datum = ? AND omschrijving = ?", (datum.isoformat(), omschrijving)).fetchone()
    _vink(db, agenda=[rij["id"]] * agenda, bardienst=[rij["id"]] * bardienst, dag=datum)


def _d(dag):
    return dag.strftime("%Y%m%d")


def test_een_verzette_wedstrijd_neemt_je_keuze_mee(app, db, monkeypatch):
    a, later = "Blauw Geel'15 3-VV Voorbeeld 4", "Blauw Geel'15 3-SC Testdorp 2"
    _ververs(app, db, monkeypatch, _ics((_d(_over(5)), a), (_d(_over(40)), later)))
    _kies(db, _over(5), a)

    # De agenda zet de wedstrijd drie weken later; de rij van de oude datum blijft (nog) staan.
    _ververs(app, db, monkeypatch, _ics((_d(_over(26)), a), (_d(_over(40)), later)))

    assert _vinkjes(app) == [(_over(26).isoformat(), a, 1, 1)]


def test_twee_verzette_wedstrijden_tegelijk_houden_elk_hun_eigen_keuze(app, db, monkeypatch):
    thuis, uit, later = "Blauw Geel'15 3-VV Voorbeeld 4", "SC Testdorp 2-Blauw Geel'15 3", "Blauw Geel'15 3-FC Elders 1"
    _ververs(app, db, monkeypatch, _ics((_d(_over(5)), thuis), (_d(_over(12)), uit), (_d(_over(40)), later)))
    _kies(db, _over(5), thuis, agenda=False)
    _kies(db, _over(12), uit, bardienst=False)

    _ververs(app, db, monkeypatch, _ics((_d(_over(19)), thuis), (_d(_over(26)), uit), (_d(_over(40)), later)))

    assert _vinkjes(app) == [(_over(19).isoformat(), thuis, 1, None), (_over(26).isoformat(), uit, 0, 1)]


def test_ook_als_de_agenda_de_oude_als_afgelast_laat_staan(app, db, monkeypatch):
    a = "Blauw Geel'15 3-VV Voorbeeld 4"
    _ververs(app, db, monkeypatch, _ics((_d(_over(5)), a), (_d(_over(40)), "Blauw Geel'15 3-SC Testdorp 2")))
    _kies(db, _over(5), a)

    _ververs(app, db, monkeypatch, _ics((_d(_over(5)), (a, "CANCELLED")), (_d(_over(12)), a)))

    assert _vinkjes(app) == [(_over(12).isoformat(), a, 1, 1)]


def test_bij_twijfel_blijft_de_keuze_waar_hij_stond(app, db, monkeypatch):
    a, later = "Blauw Geel'15 3-VV Voorbeeld 4", "Blauw Geel'15 3-SC Testdorp 2"
    _ververs(app, db, monkeypatch, _ics((_d(_over(5)), a), (_d(_over(40)), later)))
    _kies(db, _over(5), a)

    # Dezelfde wedstrijd op twee andere dagen: welke is het? Dan niets doen.
    _ververs(app, db, monkeypatch, _ics((_d(_over(12)), a), (_d(_over(19)), a), (_d(_over(40)), later)))
    assert _vinkjes(app) == [(_over(5).isoformat(), a, 1, 1)]

    # Een afgekapte agenda die de oude dag niet meer beslaat, bewijst ook niets.
    _ververs(app, db, monkeypatch, _ics((_d(_over(2)), a)))
    assert _vinkjes(app) == [(_over(5).isoformat(), a, 1, 1)]


def test_naar_een_wedstrijd_die_er_al_stond_gaat_de_keuze_niet(app, db, monkeypatch):
    # Twee keer thuis tegen dezelfde club, zoals competitie en beker: verdwijnt de ene zonder nieuwe datum uit de agenda,
    # dan springt het vinkje niet naar de andere.
    a = "Blauw Geel'15 3-VV Voorbeeld 4"
    _ververs(app, db, monkeypatch, _ics((_d(_over(5)), a), (_d(_over(30)), a)))
    _kies(db, _over(5), a)

    _ververs(app, db, monkeypatch, _ics((_d(_over(3)), "Blauw Geel'15 3-SC Testdorp 2"), (_d(_over(30)), a)))
    assert _vinkjes(app) == [(_over(5).isoformat(), a, 1, 1)]

    # Komt de verdwenen wedstrijd later op een nieuwe dag terug, dan gaat het vinkje daarheen, niet naar de beker.
    _ververs(app, db, monkeypatch, _ics((_d(_over(3)), "Blauw Geel'15 3-SC Testdorp 2"), (_d(_over(12)), a), (_d(_over(30)), a)))
    assert _vinkjes(app) == [(_over(12).isoformat(), a, 1, 1)]


def test_een_wedstrijd_die_gewoon_doorgaat_houdt_zijn_keuze(app, db, monkeypatch):
    a = "Blauw Geel'15 3-VV Voorbeeld 4"
    feed = _ics((_d(_over(5)), a), (_d(_over(40)), "Blauw Geel'15 3-SC Testdorp 2"))
    _ververs(app, db, monkeypatch, feed)
    _kies(db, _over(5), a)

    _ververs(app, db, monkeypatch, feed)

    assert _vinkjes(app) == [(_over(5).isoformat(), a, 1, 1)]


def test_de_keuze_bij_een_zelf_toegevoegde_wedstrijd_gaat_naar_de_echte(app, db, monkeypatch):
    db.execute(
        """INSERT INTO wedstrijden (team, datum, tijd, omschrijving, thuis, afgelast, afgelast_bron, handmatig)
           VALUES (?, ?, NULL, ?, 1, 0, 'handmatig', 1)""",
        (DRIE, _over(5).isoformat(), "Blauw Geel'15 3 thuis"),
    )
    db.commit()
    _kies(db, _over(5), "Blauw Geel'15 3 thuis", agenda=False)

    _ververs(app, db, monkeypatch, _ics((_d(_over(5)), "Blauw Geel'15 3-VV Voorbeeld 4")))

    assert _vinkjes(app) == [(_over(5).isoformat(), "Blauw Geel'15 3-VV Voorbeeld 4", 1, None)]


def test_de_plek_van_een_wedstrijd_komt_uit_de_teamagenda(app, db, monkeypatch):
    uit, plek = "SC Testdorp 2-Blauw Geel'15 3", "Sportpark Het Voorbeeld Dorpsstraat 12 1234AB TESTDORP GN"
    zonder = _ics((_d(_over(5)), uit))
    _ververs(app, db, monkeypatch, zonder)
    _volg(db, (DRIE, "uit"), sinds=_over(0))
    [afspraak] = _gebeurtenissen(agenda_voor(db, _id(db), _over(0)))
    assert "LOCATION" not in afspraak

    _ververs(app, db, monkeypatch, zonder.replace("SUMMARY:", f"LOCATION:{plek[:30]}\n {plek[30:]}\nSUMMARY:"))  # gevouwen regel
    [afspraak] = _gebeurtenissen(agenda_voor(db, _id(db), _over(0)))
    assert afspraak["LOCATION"] == "Sportpark Het Voorbeeld Dorpsstraat 12\\, 1234 AB Testdorp GN"
