"""Beheer op één pagina (routes/beheer.py): de onderdelen met per onderdeel hoe het ervoor staat, en wie wat ziet."""

import re
from datetime import datetime, timedelta
from html import unescape

from test_noodstop import _tweede_beheerder
from test_secties_rechten import _login, _maak_vrijwilliger

import backup
import noodstop
import taakstatus
from foutenlog import registreer_fout
from opslag import meet_en_bewaar

DAG = timedelta(days=1)


def _standen(html):
    """{onderdeel: (stand, kleur of None, uitleg)} van de pagina."""
    uit = {}
    for regel in re.findall(r"<li><a [^>]*>(.*?)</a></li>", html.split("<main>")[1], flags=re.S):
        naam, uitleg = (unescape(re.search(rf"<{t}>(.*?)</{t}>", regel, flags=re.S).group(1)) for t in ("strong", "small"))
        stand = re.search(r'<span class="(cs-punt cs-(\w+)|cs-zacht)">(.*?)</span>\s*$', regel, flags=re.S)
        uit[naam] = (unescape(stand.group(3)), stand.group(2), uitleg) if stand else (None, None, uitleg)
    return uit


def _beheer(client):
    resp = client.get("/beheer")
    assert resp.status_code == 200
    return resp.data.decode()


def _alles_goed(app, db, monkeypatch):
    nu = datetime.now()
    monkeypatch.setattr(backup, "bereken_backup_status", lambda: {"ok": True, "laatste": nu - DAG, "tekst": "Back-ups lopen goed."})
    db.execute("UPDATE taak_status SET laatst_gedraaid = ?, laatst_gelukt = ?, laatste_ok = 1", (nu.strftime(taakstatus.TIJD),) * 2)
    meet_en_bewaar(db, app.config["OPSLAG_MAP"])
    db.commit()


def test_de_systeembeheerder_ziet_in_een_blik_dat_alles_goed_gaat(ingelogde_client, app, db, monkeypatch):
    _alles_goed(app, db, monkeypatch)
    html = _beheer(ingelogde_client)
    standen = _standen(html)
    assert list(standen) == [
        "Teamagenda's", "Mededeling op de site", "Mail en privacy", "Accounts", "Logboek",
        "Geplande taken", "Back-ups", "Opslag", "Foutmeldingen", "Gebruiksstatistieken", "Noodstop",
    ]
    assert "Alles in orde" in html and "aandacht" not in html.split("<main>")[1]
    assert standen["Back-ups"][:2] == ("gisteren gelukt", "groen")
    assert standen["Geplande taken"][:2] == ("alles gelukt", "groen")
    assert standen["Opslag"][:2] == ("0% vol", "groen")
    assert standen["Foutmeldingen"][:2] == ("geen deze week", "groen")
    assert standen["Noodstop"][:2] == ("alles is open", "groen")
    assert standen["Accounts"][:2] == ("1 account", None)  # gewone informatie, dus zonder kleur
    assert standen["Gebruiksstatistieken"][:2] == (None, None)


def test_wat_aandacht_vraagt_valt_op(ingelogde_client, app, db, monkeypatch):
    _alles_goed(app, db, monkeypatch)
    monkeypatch.setattr(backup, "bereken_backup_status", lambda: {"ok": False, "laatste": None, "tekst": "De laatste back-up is 9 dagen oud."})
    html = _beheer(ingelogde_client)
    assert "1 onderdeel vraagt aandacht" in html
    assert _standen(html)["Back-ups"] == ("let op", "rood", "De laatste back-up is 9 dagen oud.")

    registreer_fout(db, RuntimeError("test-fout"), endpoint="dashboard", pad="/", versie="test")
    oud = (datetime.now() - 5 * DAG).strftime(taakstatus.TIJD)
    db.execute("UPDATE taak_status SET bekend_sinds = ?, laatst_gedraaid = ?, laatst_gelukt = ?, laatste_ok = 0 WHERE sleutel = 'agenda'", (oud,) * 3)
    db.commit()
    html = _beheer(ingelogde_client)
    assert "3 onderdelen vragen aandacht" in html
    assert _standen(html)["Foutmeldingen"][:2] == ("1 deze week", "oranje")
    assert _standen(html)["Geplande taken"][:2] == ("1 taak loopt niet", "rood")


def test_een_nieuwe_site_zonder_metingen_is_geen_alarm(ingelogde_client, app, db, monkeypatch):
    _alles_goed(app, db, monkeypatch)
    db.execute("UPDATE taak_status SET laatst_gedraaid = NULL, laatst_gelukt = NULL, laatste_ok = NULL")
    db.execute("UPDATE instellingen SET opslag_gemeten_bytes = NULL, opslag_gemeten_op = NULL WHERE id = 1")
    db.commit()
    html = _beheer(ingelogde_client)
    assert "Alles in orde" in html
    assert _standen(html)["Geplande taken"][:2] == ("nog niet gedraaid", "grijs")
    assert _standen(html)["Opslag"][:2] == ("nog niet gemeten", "grijs")


def test_een_andere_beheerder_ziet_geen_technische_standen(client, db, monkeypatch):
    """Net als bij de meldingen: wat technisch misgaat is voor de systeembeheerder."""
    monkeypatch.setattr(backup, "bereken_backup_status", lambda: {"ok": False, "laatste": None, "tekst": "De laatste back-up is 9 dagen oud."})
    registreer_fout(db, RuntimeError("test-fout"), endpoint="dashboard", pad="/", versie="test")
    _tweede_beheerder(db)
    _login(client, "beheerder2")
    html = _beheer(client)
    standen = _standen(html)
    assert "Geplande taken" not in standen and "Noodstop" not in standen
    assert standen["Back-ups"][0] is None and standen["Foutmeldingen"][0] is None and standen["Opslag"][0] is None
    assert standen["Accounts"][:2] == ("2 accounts", None)
    hoofd = html.split("<main>")[1]
    assert "cs-punt" not in hoofd and "Alles in orde" not in hoofd and "aandacht" not in hoofd and "9 dagen oud" not in hoofd


def test_een_vrijwilliger_komt_niet_op_beheer(client, db):
    _maak_vrijwilliger(db, "vrijwilliger", "voorraad,kassa,keuken,stemmen,kantine_tv,club_van_20,club")
    _login(client, "vrijwilliger")
    assert client.get("/beheer").status_code == 302
    assert "alleen voor beheerders" in client.get("/beheer", follow_redirects=True).data.decode()


def test_de_mededeling_staat_er_met_de_tekst_bij(ingelogde_client, db):
    assert _standen(_beheer(ingelogde_client))["Mededeling op de site"][0] == "staat uit"
    db.execute("UPDATE instellingen SET banner_tekst = 'Zaterdag <gesloten>' WHERE id = 1")
    db.commit()
    html = _beheer(ingelogde_client)
    assert _standen(html)["Mededeling op de site"] == ("staat aan", None, "“Zaterdag <gesloten>”")
    assert "<gesloten>" not in html
    # De link gaat naar het goede stuk van de pagina met instellingen.
    assert 'href="/instellingen#mededeling"' in html and 'href="/instellingen#mail"' in html
    instellingen = ingelogde_client.get("/instellingen").data.decode()
    assert 'id="mededeling"' in instellingen and 'id="mail"' in instellingen


def test_de_teamagendas_tellen_de_wedstrijden_die_nog_komen(ingelogde_client, db):
    assert _standen(_beheer(ingelogde_client))["Teamagenda's"][0] == "nog niet gekoppeld"
    db.execute("INSERT INTO agenda_feeds (url, team) VALUES ('https://voorbeeld.nl/a.ics', '1')")
    db.commit()
    assert _standen(_beheer(ingelogde_client))["Teamagenda's"][0] == "geen wedstrijden gepland"
    for tegen, dagen, bron in (("A", 3, None), ("B", 9, None), ("weg", 9, "weg"), ("geweest", -3, None)):
        db.execute(
            "INSERT INTO wedstrijden (team, datum, omschrijving, afgelast_bron) VALUES ('1', ?, ?, ?)",
            ((datetime.now() + dagen * DAG).strftime("%Y-%m-%d"), f"Blauw-Geel 1 - {tegen}", bron),
        )
    db.commit()
    assert _standen(_beheer(ingelogde_client))["Teamagenda's"][0] == "2 wedstrijden"


def test_tijdens_een_noodstop_zegt_de_pagina_dat(app, db):
    from routes.beheer import standen

    noodstop.vergrendel(db, "admin", "test")
    assert standen(db, True)["noodstop_pagina"] == {"kleur": "rood", "tekst": "alles is afgesloten"}
    assert "noodstop_pagina" not in standen(db, False)
