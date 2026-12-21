"""Je eigen wedstrijden in je telefoonagenda (2.32.0, wedstrijd_agenda.py): aanvinken bij welke thuiswedstrijden je bent,
per dag één afspraak in een iCalendar-bestand (RFC 5545) achter een geheime link, en het vinkje dat meegaat als de
teamagenda een wedstrijd verzet. Alles met verzonnen teams en tegenstanders."""

import sqlite3
from datetime import date, datetime, timedelta, timezone

from conftest import stel_csrf_token_in
from test_afgelaste_wedstrijden import _ics, _ververs
from test_secties_rechten import _login, _maak_vrijwilliger

import wedstrijd_agenda
from rechten import GEBRUIK_NIET_LOGGEN, KORT_LEZEN, OPEN_ENDPOINTS
from wedstrijd_agenda import agenda_voor, dag_afspraken, maak_ics

ZATERDAG = date(2027, 1, 9)


def _id(db, naam="admin"):
    return db.execute("SELECT id FROM gebruikers WHERE naam = ?", (naam,)).fetchone()["id"]


def _wedstrijd(db, dag, tijd, omschrijving, team="Blauw Geel'15 1", thuis=1, afgelast=0):
    db.execute(
        "INSERT INTO wedstrijden (team, datum, tijd, omschrijving, thuis, afgelast) VALUES (?, ?, ?, ?, ?, ?)",
        (team, dag.isoformat(), tijd, omschrijving, thuis, afgelast),
    )
    db.commit()
    return db.execute("SELECT MAX(id) FROM wedstrijden").fetchone()[0]


def _vink(db, gebruiker_id, *wedstrijd_ids):
    for wedstrijd_id in wedstrijd_ids:
        wedstrijd_agenda.zet_aanwezig(db, gebruiker_id, wedstrijd_id, True)
    db.commit()


def _zaterdag(db):
    """Drie thuiswedstrijden op één dag (10:00, 12:00 en 14:30) en een uitwedstrijd."""
    return (
        _wedstrijd(db, ZATERDAG, "10:00", "Blauw Geel'15 JO19-1-VV Voorbeeld JO19-1", team="Blauw Geel'15 JO19-1"),
        _wedstrijd(db, ZATERDAG, "12:00", "Blauw Geel'15 2-SC Testdorp 3", team="Blauw Geel'15 2"),
        _wedstrijd(db, ZATERDAG, "14:30", "Blauw Geel'15 1-VV Voorbeeld 1"),
        _wedstrijd(db, ZATERDAG, "15:00", "FC Elders 4-Blauw Geel'15 3", team="Blauw Geel'15 3", thuis=0),
    )


def _tijden(afspraak):
    return f"{afspraak['begin']:%H:%M}", f"{afspraak['eind']:%H:%M}"


# ---------- Wanneer de afspraak begint en eindigt ----------


def test_bij_de_eerste_en_de_laatste_van_de_dag_ben_je_er_eerder_en_langer(db):
    vroeg, _, laat, _ = _zaterdag(db)
    _vink(db, _id(db), vroeg, laat)

    [afspraak] = dag_afspraken(db, _id(db), date(2027, 1, 1))

    assert afspraak["datum"] == ZATERDAG
    assert _tijden(afspraak) == ("08:45", "17:15")  # 1 u 15 voor 10:00, en 14:30 + 1 u 45 + een uur
    assert [w["tijd"] for w in afspraak["wedstrijden"]] == ["10:00", "14:30"]


def test_een_wedstrijd_midden_op_de_dag_is_van_aftrap_tot_eind(db):
    _, midden, _, _ = _zaterdag(db)
    _vink(db, _id(db), midden)

    [afspraak] = dag_afspraken(db, _id(db), date(2027, 1, 1))

    assert _tijden(afspraak) == ("12:00", "13:45")
    assert not afspraak["eerste_van_de_dag"] and not afspraak["laatste_van_de_dag"]


def test_wel_de_eerste_maar_niet_de_laatste(db):
    vroeg, midden, _, _ = _zaterdag(db)
    _vink(db, _id(db), vroeg, midden)

    [afspraak] = dag_afspraken(db, _id(db), date(2027, 1, 1))

    assert _tijden(afspraak) == ("08:45", "13:45")


def test_een_afgelaste_wedstrijd_telt_niet_mee_ook_niet_als_eerste_van_de_dag(db):
    vroeg, midden, _, _ = _zaterdag(db)
    db.execute("UPDATE wedstrijden SET afgelast = 1 WHERE id = ?", (vroeg,))
    db.commit()
    _vink(db, _id(db), midden)

    [afspraak] = dag_afspraken(db, _id(db), date(2027, 1, 1))

    assert _tijden(afspraak) == ("10:45", "13:45")  # 12:00 is nu de eerste van de dag


def test_is_alles_wat_je_aanvinkte_afgelast_dan_is_er_geen_afspraak(db):
    vroeg, _, _, _ = _zaterdag(db)
    _vink(db, _id(db), vroeg)
    db.execute("UPDATE wedstrijden SET afgelast = 1 WHERE id = ?", (vroeg,))
    db.commit()

    assert dag_afspraken(db, _id(db), date(2027, 1, 1)) == []


def test_een_afgelaste_naast_een_die_doorgaat_staat_in_de_beschrijving(db):
    vroeg, _, laat, _ = _zaterdag(db)
    _vink(db, _id(db), vroeg, laat)
    db.execute("UPDATE wedstrijden SET afgelast = 1 WHERE id = ?", (laat,))
    db.commit()

    [afspraak] = dag_afspraken(db, _id(db), date(2027, 1, 1))

    assert _tijden(afspraak) == ("08:45", "11:45")  # 12:00 gaat door, dus 10:00 is niet de laatste van de dag
    assert "Afgelast: Blauw Geel'15 1-VV Voorbeeld 1" in wedstrijd_agenda.beschrijving(afspraak)


def test_uitwedstrijden_en_de_vinkjes_van_een_ander_tellen_niet_mee(db):
    vroeg, _, _, uit = _zaterdag(db)
    _maak_vrijwilliger(db, "vrijwilliger_a", "keuken")
    _vink(db, _id(db), uit)
    _vink(db, _id(db, "vrijwilliger_a"), vroeg)

    assert dag_afspraken(db, _id(db), date(2027, 1, 1)) == []
    assert len(dag_afspraken(db, _id(db, "vrijwilliger_a"), date(2027, 1, 1))) == 1


def test_zonder_aanvangstijd_wordt_het_een_afspraak_voor_de_hele_dag(db):
    zonder = _wedstrijd(db, ZATERDAG, None, "Thuiswedstrijd", team="Overig")
    _vink(db, _id(db), zonder)

    [afspraak] = dag_afspraken(db, _id(db), date(2027, 1, 1))
    ics = maak_ics([afspraak], 1)

    assert afspraak["begin"] is None
    assert "DTSTART;VALUE=DATE:20270109\r\n" in ics and "DTEND;VALUE=DATE:20270110\r\n" in ics


def test_elke_dag_een_eigen_afspraak_en_wat_geweest_is_valt_er_op_den_duur_af(db):
    _vink(db, _id(db), _wedstrijd(db, ZATERDAG, "14:30", "Blauw Geel'15 1-VV Voorbeeld 1"),
          _wedstrijd(db, ZATERDAG + timedelta(days=14), "14:30", "Blauw Geel'15 1-SC Testdorp 1"))

    assert [a["datum"] for a in dag_afspraken(db, _id(db), date(2027, 1, 1))] == [ZATERDAG, ZATERDAG + timedelta(days=14)]
    assert len(dag_afspraken(db, _id(db), ZATERDAG + timedelta(days=1))) == 1


# ---------- De titel ----------


def test_de_titel_noemt_het_team_en_de_tegenstander(db):
    vroeg, midden, laat, _ = _zaterdag(db)
    _vink(db, _id(db), vroeg)
    [een] = dag_afspraken(db, _id(db), date(2027, 1, 1))
    _vink(db, _id(db), midden, laat)
    [drie] = dag_afspraken(db, _id(db), date(2027, 1, 1))

    assert wedstrijd_agenda.titel(een) == "Blauw-Geel JO19-1 tegen VV Voorbeeld JO19-1"  # het streepje in JO19-1 klopt
    assert wedstrijd_agenda.titel(drie) == "Blauw-Geel JO19-1, 2 en 1"


def test_twee_wedstrijden_van_hetzelfde_team_op_een_avond(db):
    for tijd, tegen in (("19:30", "VV Voorbeeld 18+1"), ("20:30", "SC Testdorp 18+2")):
        _vink(db, _id(db), _wedstrijd(db, ZATERDAG, tijd, f"Blauw Geel'15 18+1-{tegen}", team="Blauw Geel'15 18+1"))

    [afspraak] = dag_afspraken(db, _id(db), date(2027, 1, 1))

    assert wedstrijd_agenda.titel(afspraak) == "Blauw-Geel 18+1 (2 wedstrijden)"
    assert _tijden(afspraak) == ("18:15", "23:15")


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


def test_het_bestand_volgt_rfc_5545(db):
    vroeg, _, laat, _ = _zaterdag(db)
    _vink(db, _id(db), vroeg, laat)
    nu = datetime(2026, 12, 22, 9, 30, tzinfo=timezone.utc)

    ics = agenda_voor(db, _id(db), date(2026, 12, 22), nu=nu, pagina_url="https://voorbeeld.test/wedstrijden")
    fysiek, logisch = _regels(ics)

    assert all(len(regel.encode("utf-8")) <= 75 for regel in fysiek)
    assert logisch[0] == "BEGIN:VCALENDAR" and logisch[-1] == "END:VCALENDAR"
    for onderdeel in ("VCALENDAR", "VTIMEZONE", "DAYLIGHT", "STANDARD", "VEVENT"):
        assert logisch.count(f"BEGIN:{onderdeel}") == logisch.count(f"END:{onderdeel}") >= 1
    for verplicht in ("VERSION:2.0", "PRODID:-//s.v. Blauw-Geel 1915//Kantine Beheer//NL", "TZID:Europe/Amsterdam",
                      "REFRESH-INTERVAL;VALUE=DURATION:PT1H", "X-PUBLISHED-TTL:PT1H", "METHOD:PUBLISH"):
        assert verplicht in logisch
    gebeurtenis = logisch[logisch.index("BEGIN:VEVENT"):logisch.index("END:VEVENT")]
    assert f"UID:wedstrijddag-20270109-{_id(db)}@kantineblauwgeel.nl" in gebeurtenis
    assert "DTSTAMP:20261222T093000Z" in gebeurtenis
    assert "DTSTART;TZID=Europe/Amsterdam:20270109T084500" in gebeurtenis
    assert "DTEND;TZID=Europe/Amsterdam:20270109T171500" in gebeurtenis
    assert "LOCATION:Sportpark Coendersborg\\, Kooiweg 4\\, 9722 BZ Groningen" in gebeurtenis
    assert "URL:https://voorbeeld.test/wedstrijden" in gebeurtenis
    beschrijving = next(r for r in gebeurtenis if r.startswith("DESCRIPTION:"))
    assert "10:00  Blauw Geel'15 JO19-1-VV Voorbeeld JO19-1\\n14:30  Blauw Geel'15 1-VV Voorbeeld 1\\n" in beschrijving


def test_vouwen_breekt_nooit_midden_in_een_teken():
    lang = "Ëénhoorn " * 30  # twee octets per É en ë: de grens valt soms midden in zo'n teken
    regel = f"DESCRIPTION:{wedstrijd_agenda._tekst(lang)}"

    gevouwen = wedstrijd_agenda._vouw(regel)

    assert gevouwen.replace("\r\n ", "") == regel
    assert all(len(deel.encode("utf-8")) <= 75 for deel in gevouwen.split("\r\n"))


def test_tekst_krijgt_backslashes_voor_de_speciale_tekens():
    assert wedstrijd_agenda._tekst("a,b;c\\d\ne") == "a\\,b\\;c\\\\d\\ne"


def test_de_uid_blijft_hetzelfde_als_de_tijd_verschuift(db):
    _, midden, _, _ = _zaterdag(db)
    _vink(db, _id(db), midden)
    voor = agenda_voor(db, _id(db), date(2026, 12, 22))
    db.execute("UPDATE wedstrijden SET tijd = '13:00' WHERE id = ?", (midden,))
    db.commit()
    na = agenda_voor(db, _id(db), date(2026, 12, 22))

    uid = [r for r in voor.split("\r\n") if r.startswith("UID:")]
    assert uid == [r for r in na.split("\r\n") if r.startswith("UID:")] and len(uid) == 1
    assert "DTSTART;TZID=Europe/Amsterdam:20270109T130000" in na


def test_zonder_vinkjes_is_het_een_lege_maar_geldige_agenda(db):
    _, logisch = _regels(agenda_voor(db, _id(db), date(2026, 12, 22)))
    assert "BEGIN:VEVENT" not in logisch and logisch[-1] == "END:VCALENDAR"


# ---------- Op de site ----------


def _over(dagen):
    return date.today() + timedelta(days=dagen)


def test_aanvinken_en_uitvinken_op_de_wedstrijdenpagina(ingelogde_client, db):
    csrf = stel_csrf_token_in(ingelogde_client)  # inloggen wist het token
    wedstrijd = _wedstrijd(db, _over(10), "14:30", "Blauw Geel'15 1-VV Voorbeeld 1")

    tekst = ingelogde_client.get("/wedstrijden").data.decode()
    assert f'id="wedstrijd-{wedstrijd}"' in tekst and 'aria-pressed="false"' in tekst and "14:30" in tekst

    resp = ingelogde_client.post(f"/wedstrijden/{wedstrijd}/aanwezig", data={"aanwezig": "1", "csrf_token": csrf})
    assert resp.status_code == 302 and resp.headers["Location"].endswith(f"/wedstrijden#wedstrijd-{wedstrijd}")
    assert wedstrijd_agenda.aanwezig_ids(db, _id(db)) == {wedstrijd}
    tekst = ingelogde_client.get("/wedstrijden").data.decode()
    assert 'aria-pressed="true"' in tekst and "Je bent bij 1 thuiswedstrijd" in tekst

    resp = ingelogde_client.post(
        f"/wedstrijden/{wedstrijd}/aanwezig", data={"aanwezig": "0", "csrf_token": csrf}, headers={"X-Requested-With": "fetch"}
    )
    assert resp.get_json()["ok"] is True and resp.get_json()["aanwezig"] is False
    assert wedstrijd_agenda.aanwezig_ids(db, _id(db)) == set()


def test_een_uitwedstrijd_of_onbekende_wedstrijd_kun_je_niet_aanvinken(ingelogde_client, db):
    csrf = stel_csrf_token_in(ingelogde_client)
    uit = _wedstrijd(db, _over(10), "14:30", "FC Elders 4-Blauw Geel'15 3", team="Blauw Geel'15 3", thuis=0)

    for wedstrijd_id in (uit, 99999):
        resp = ingelogde_client.post(
            f"/wedstrijden/{wedstrijd_id}/aanwezig", data={"aanwezig": "1", "csrf_token": csrf},
            headers={"X-Requested-With": "fetch"},
        )
        assert resp.status_code == 404 and resp.get_json()["ok"] is False
    assert wedstrijd_agenda.aanwezig_ids(db, _id(db)) == set()


def test_iedereen_vinkt_voor_zichzelf_ook_zonder_voorraadsectie(client, db):
    wedstrijd = _wedstrijd(db, _over(10), "14:30", "Blauw Geel'15 1-VV Voorbeeld 1")
    _maak_vrijwilliger(db, "vrijwilliger_b", "keuken")
    _login(client, "vrijwilliger_b")
    csrf = stel_csrf_token_in(client)

    resp = client.post(f"/wedstrijden/{wedstrijd}/aanwezig", data={"aanwezig": "1", "csrf_token": csrf})

    assert resp.status_code == 302
    assert wedstrijd_agenda.aanwezig_ids(db, _id(db, "vrijwilliger_b")) == {wedstrijd}
    assert wedstrijd_agenda.aanwezig_ids(db, _id(db)) == set()


def test_aanvinken_kan_alleen_ingelogd(client, db):
    wedstrijd = _wedstrijd(db, _over(10), "14:30", "Blauw Geel'15 1-VV Voorbeeld 1")
    resp = client.post(f"/wedstrijden/{wedstrijd}/aanwezig", data={"aanwezig": "1", "csrf_token": stel_csrf_token_in(client)})

    assert resp.status_code == 302 and "/login" in resp.headers["Location"]
    assert db.execute("SELECT COUNT(*) FROM wedstrijd_aanwezig").fetchone()[0] == 0


def test_de_link_werkt_zonder_inloggen_en_een_nieuwe_vervangt_de_oude(app, ingelogde_client, db):
    csrf = stel_csrf_token_in(ingelogde_client)
    wedstrijd = _wedstrijd(db, _over(10), "14:30", "Blauw Geel'15 1-VV Voorbeeld 1")
    _vink(db, _id(db), wedstrijd)
    assert "Maak mijn agenda-link" in ingelogde_client.get("/wedstrijden").data.decode()

    ingelogde_client.post("/wedstrijden/agenda/link", data={"csrf_token": csrf})
    oud = wedstrijd_agenda.link_token(db, _id(db))
    tekst = ingelogde_client.get("/wedstrijden").data.decode()
    assert f"/wedstrijden/agenda/{oud}.ics" in tekst and f'href="webcal://localhost/wedstrijden/agenda/{oud}.ics"' in tekst

    agenda_app = app.test_client()  # zonder sessie, zoals een agenda-app
    resp = agenda_app.get(f"/wedstrijden/agenda/{oud}.ics")
    assert resp.status_code == 200 and resp.headers["Content-Type"] == "text/calendar; charset=utf-8"
    inhoud = resp.data.decode()
    assert f"DTSTART;TZID=Europe/Amsterdam:{_over(10):%Y%m%d}T131500" in inhoud
    assert "URL:http://localhost/wedstrijden" in inhoud
    assert db.execute("SELECT COUNT(*) FROM paginabezoeken WHERE endpoint = 'wedstrijden_agenda_ics'").fetchone()[0] == 0

    ingelogde_client.post("/wedstrijden/agenda/link", data={"csrf_token": csrf})
    nieuw = wedstrijd_agenda.link_token(db, _id(db))
    assert nieuw != oud
    assert agenda_app.get(f"/wedstrijden/agenda/{oud}.ics").status_code == 404
    assert agenda_app.get(f"/wedstrijden/agenda/{nieuw}.ics").status_code == 200


def test_live_is_de_link_altijd_https(app, db):
    # Achter de proxy van de server kan een verzoek als http binnenkomen; de site zelf bestaat alleen via https.
    _vink(db, _id(db), _wedstrijd(db, _over(10), "14:30", "Blauw Geel'15 1-VV Voorbeeld 1"))
    token = wedstrijd_agenda.maak_link(db, _id(db))
    db.commit()
    agenda_app = app.test_client()

    inhoud = agenda_app.get(f"/wedstrijden/agenda/{token}.ics", base_url="http://www.voorbeeld.test").data.decode()

    assert "URL:https://www.voorbeeld.test/wedstrijden" in inhoud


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


def test_de_agenda_wijst_de_weg_naar_je_eigen_agenda(app, ingelogde_client, db):
    assert 'href="/wedstrijden#in-je-agenda"' in ingelogde_client.get("/agenda").data.decode()

    _maak_vrijwilliger(db, "vrijwilliger_d", "keuken")  # zonder voorraad: daar staat de kaart met links niet
    vrijwilliger = app.test_client()
    _login(vrijwilliger, "vrijwilliger_d")
    assert 'href="/wedstrijden#in-je-agenda"' in vrijwilliger.get("/agenda").data.decode()


def test_de_link_staat_open_en_telt_niet_als_bezoek():
    assert "wedstrijden_agenda_ics" in OPEN_ENDPOINTS and "wedstrijden_agenda_ics" in GEBRUIK_NIET_LOGGEN
    assert "wedstrijden_agenda_ics" in KORT_LEZEN
    assert "wedstrijd_aanwezig_wisselen" not in OPEN_ENDPOINTS and "wedstrijden_agenda_link" not in OPEN_ENDPOINTS


# ---------- Het vinkje gaat mee met de teamagenda (agenda.py) ----------


def _vinkjes(app):
    conn = sqlite3.connect(app.config["DATABASE"])
    rijen = conn.execute(
        """SELECT w.datum, w.omschrijving FROM wedstrijd_aanwezig a JOIN wedstrijden w ON w.id = a.wedstrijd_id
           ORDER BY w.datum"""
    ).fetchall()
    conn.close()
    return rijen


def _vink_omschrijving(db, datum, omschrijving):
    rij = db.execute("SELECT id FROM wedstrijden WHERE datum = ? AND omschrijving = ?", (datum.isoformat(), omschrijving)).fetchone()
    _vink(db, _id(db), rij["id"])


def _d(dag):
    return dag.strftime("%Y%m%d")


def test_een_verzette_wedstrijd_neemt_het_vinkje_mee(app, db, monkeypatch):
    a, later = "Blauw Geel'15 3-VV Voorbeeld 4", "Blauw Geel'15 3-SC Testdorp 2"
    _ververs(app, db, monkeypatch, _ics((_d(_over(5)), a), (_d(_over(40)), later)))
    _vink_omschrijving(db, _over(5), a)

    # De agenda zet de wedstrijd drie weken later; de rij van de oude datum blijft (nog) staan.
    _ververs(app, db, monkeypatch, _ics((_d(_over(26)), a), (_d(_over(40)), later)))

    assert _vinkjes(app) == [(_over(26).isoformat(), a)]


def test_ook_als_de_agenda_de_oude_als_afgelast_laat_staan(app, db, monkeypatch):
    a = "Blauw Geel'15 3-VV Voorbeeld 4"
    _ververs(app, db, monkeypatch, _ics((_d(_over(5)), a), (_d(_over(40)), "Blauw Geel'15 3-SC Testdorp 2")))
    _vink_omschrijving(db, _over(5), a)

    _ververs(app, db, monkeypatch, _ics((_d(_over(5)), (a, "CANCELLED")), (_d(_over(12)), a)))

    assert _vinkjes(app) == [(_over(12).isoformat(), a)]


def test_bij_twijfel_blijft_het_vinkje_waar_het_stond(app, db, monkeypatch):
    a, later = "Blauw Geel'15 3-VV Voorbeeld 4", "Blauw Geel'15 3-SC Testdorp 2"
    _ververs(app, db, monkeypatch, _ics((_d(_over(5)), a), (_d(_over(40)), later)))
    _vink_omschrijving(db, _over(5), a)

    # Dezelfde wedstrijd op twee andere dagen: welke is het? Dan niets doen.
    _ververs(app, db, monkeypatch, _ics((_d(_over(12)), a), (_d(_over(19)), a), (_d(_over(40)), later)))
    assert _vinkjes(app) == [(_over(5).isoformat(), a)]

    # Een afgekapte agenda die de oude dag niet meer beslaat, bewijst ook niets.
    _ververs(app, db, monkeypatch, _ics((_d(_over(2)), a)))
    assert _vinkjes(app) == [(_over(5).isoformat(), a)]


def test_naar_een_wedstrijd_die_er_al_stond_gaat_het_vinkje_niet(app, db, monkeypatch):
    # Twee keer thuis tegen dezelfde club, zoals competitie en beker: verdwijnt de ene zonder nieuwe datum uit de agenda,
    # dan springt het vinkje niet naar de andere.
    a = "Blauw Geel'15 3-VV Voorbeeld 4"
    _ververs(app, db, monkeypatch, _ics((_d(_over(5)), a), (_d(_over(30)), a)))
    _vink_omschrijving(db, _over(5), a)

    _ververs(app, db, monkeypatch, _ics((_d(_over(3)), "Blauw Geel'15 3-SC Testdorp 2"), (_d(_over(30)), a)))
    assert _vinkjes(app) == [(_over(5).isoformat(), a)]

    # Komt de verdwenen wedstrijd later op een nieuwe dag terug, dan gaat het vinkje daarheen, niet naar de beker.
    _ververs(app, db, monkeypatch, _ics((_d(_over(3)), "Blauw Geel'15 3-SC Testdorp 2"), (_d(_over(12)), a), (_d(_over(30)), a)))
    assert _vinkjes(app) == [(_over(12).isoformat(), a)]


def test_een_wedstrijd_die_gewoon_doorgaat_houdt_zijn_vinkje(app, db, monkeypatch):
    a = "Blauw Geel'15 3-VV Voorbeeld 4"
    feed = _ics((_d(_over(5)), a), (_d(_over(40)), "Blauw Geel'15 3-SC Testdorp 2"))
    _ververs(app, db, monkeypatch, feed)
    _vink_omschrijving(db, _over(5), a)

    _ververs(app, db, monkeypatch, feed)

    assert _vinkjes(app) == [(_over(5).isoformat(), a)]


def test_het_vinkje_bij_een_zelf_toegevoegde_wedstrijd_gaat_naar_de_echte(app, db, monkeypatch):
    team = "Blauw Geel'15 3"
    db.execute(
        """INSERT INTO wedstrijden (team, datum, tijd, omschrijving, thuis, afgelast, afgelast_bron, handmatig)
           VALUES (?, ?, NULL, ?, 1, 0, 'handmatig', 1)""",
        (team, _over(5).isoformat(), "Blauw Geel'15 3 thuis"),
    )
    db.commit()
    _vink_omschrijving(db, _over(5), "Blauw Geel'15 3 thuis")

    _ververs(app, db, monkeypatch, _ics((_d(_over(5)), "Blauw Geel'15 3-VV Voorbeeld 4")))

    assert _vinkjes(app) == [(_over(5).isoformat(), "Blauw Geel'15 3-VV Voorbeeld 4")]
