"""Gebruiksstatistieken: wat telt als een bezoek (log_paginabezoek in app.py) en wat de pagina laat zien
(routes/gebruik.py)."""

from datetime import datetime, timedelta

from test_secties_rechten import _login, _maak_vrijwilliger

from navigatie import NAV_ITEMS
from routes.gebruik import bereken_gebruiksstatistieken


def test_gewone_paginabezoeken_worden_gelogd(ingelogde_client, db):
    ingelogde_client.get("/bijzonderheden")

    rij = db.execute(
        "SELECT endpoint, weergave_modus FROM paginabezoeken ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert rij["endpoint"] == "bijzonderheden"
    assert rij["weergave_modus"] == "desktop"


def test_gebruiker_id_wordt_meegelogd_voor_ingelogde_bezoeker(ingelogde_client, db):
    ingelogde_client.get("/bijzonderheden")

    admin_id = db.execute("SELECT id FROM gebruikers WHERE naam = 'admin'").fetchone()["id"]
    rij = db.execute(
        "SELECT gebruiker_id FROM paginabezoeken WHERE endpoint = 'bijzonderheden' "
        "ORDER BY id DESC LIMIT 1"
    ).fetchone()
    assert rij["gebruiker_id"] == admin_id


def test_anonieme_publieke_pagina_wordt_gelogd_zonder_gebruiker(client, db):
    client.get("/offline")  # opwarmen, telt niet mee (zie hieronder)
    aantal_voor = db.execute(
        "SELECT COUNT(*) AS n FROM paginabezoeken WHERE endpoint = 'kiosk_prijzen_scherm'"
    ).fetchone()["n"]

    client.get("/kiosk/prijzen")

    rij = db.execute(
        "SELECT gebruiker_id FROM paginabezoeken WHERE endpoint = 'kiosk_prijzen_scherm' "
        "ORDER BY id DESC LIMIT 1"
    ).fetchone()
    aantal_na = db.execute(
        "SELECT COUNT(*) AS n FROM paginabezoeken WHERE endpoint = 'kiosk_prijzen_scherm'"
    ).fetchone()["n"]
    assert aantal_na == aantal_voor + 1
    assert rij["gebruiker_id"] is None


def test_statische_bestanden_en_polling_endpoints_worden_niet_gelogd(client, db):
    client.get("/offline")
    client.get("/kiosk/prijzen/versie")
    client.get("/kiosk/scherm/versie")

    aantal = db.execute(
        "SELECT COUNT(*) AS n FROM paginabezoeken "
        "WHERE endpoint IN ('offline_pagina', 'kiosk_prijzen_versie', 'kiosk_scherm_versie')"
    ).fetchone()["n"]
    assert aantal == 0


def test_post_verzoeken_worden_niet_apart_gelogd(ingelogde_client, db):
    from conftest import stel_csrf_token_in as _csrf

    ingelogde_client.post(
        "/bijzonderheden",
        data={"tekst": "test", "csrf_token": _csrf(ingelogde_client)},
        follow_redirects=True,
    )

    aantal = db.execute(
        "SELECT COUNT(*) AS n FROM paginabezoeken WHERE endpoint = 'bijzonderheden'"
    ).fetchone()["n"]
    # De POST zelf telt niet mee, wel de GET van de resulterende redirect
    # (die de browser altijd meteen volgt) -- dus precies 1, niet 2.
    assert aantal == 1


def test_foutpagina_wordt_niet_gelogd(ingelogde_client, db):
    ingelogde_client.get("/deze-pagina-bestaat-niet")

    aantal = db.execute("SELECT COUNT(*) AS n FROM paginabezoeken").fetchone()["n"]
    assert aantal == 0


def test_gebruiksstatistieken_pagina_vereist_beheerder(client, db):
    _maak_vrijwilliger(db, "gewone_vrijwilliger", "voorraad,kassa,keuken,stemmen")
    _login(client, "gewone_vrijwilliger")

    resp = client.get("/gebruiksstatistieken", follow_redirects=True)
    assert b"alleen voor beheerders" in resp.data


def test_gebruiksstatistieken_pagina_toont_meest_gebruikte_functies(ingelogde_client, db):
    for _ in range(3):
        ingelogde_client.get("/bijzonderheden")
    ingelogde_client.get("/voorraadoverzicht")

    resp = ingelogde_client.get("/gebruiksstatistieken")

    assert resp.status_code == 200
    tekst = resp.data.decode()
    regels = tekst.split("<h2>Per pagina</h2>")[1].split("</section>")[0]
    assert '>Prikbord</a></td>' in regels and '<td class="cs-getal">3</td>' in regels
    assert regels.index(">Prikbord</a>") < regels.index(">Voorraadoverzicht</a>")  # het meest geopend staat bovenaan
    assert "admin" in tekst


def test_gebruiksstatistieken_periode_filter_beperkt_tot_geldige_opties(ingelogde_client):
    resp = ingelogde_client.get("/gebruiksstatistieken?dagen=999")
    assert resp.status_code == 200
    assert b"Laatste 30 dagen" in resp.data


# ---------- Alleen wat iemand echt te zien kreeg (2.38.0) ----------


def _bezoek(db, endpoint, gebruiker_id=None, dagen_geleden=0, aantal=1, modus="desktop"):
    moment = (datetime.now() - timedelta(days=dagen_geleden)).strftime("%Y-%m-%d %H:%M")
    for _ in range(aantal):
        db.execute(
            "INSERT INTO paginabezoeken (endpoint, gebruiker_id, weergave_modus, datum) VALUES (?, ?, ?, ?)",
            (endpoint, gebruiker_id, modus, moment),
        )
    db.commit()


def _admin(db):
    return db.execute("SELECT id FROM gebruikers WHERE naam = 'admin'").fetchone()["id"]


def _per_naam(regels):
    return {r["naam"]: r["aantal"] for r in regels}


def test_een_doorverwijzing_naar_de_inlogpagina_telt_niet_mee(client, db):
    assert client.get("/tellen").status_code == 302
    assert db.execute("SELECT COUNT(*) AS n FROM paginabezoeken").fetchone()["n"] == 0
    client.get("/tellen", follow_redirects=True)
    assert [r["endpoint"] for r in db.execute("SELECT endpoint FROM paginabezoeken")] == ["login"]


def test_een_pagina_die_niet_mag_telt_niet_mee(client, db):
    _maak_vrijwilliger(db, "zonder_kassa", "voorraad")
    _login(client, "zonder_kassa")
    assert client.get("/kassa/tellen").status_code == 302
    assert db.execute("SELECT COUNT(*) AS n FROM paginabezoeken WHERE endpoint = 'kassa_tellen'").fetchone()["n"] == 0


def test_oude_doorverwijzingen_worden_overgeslagen(db):
    """Tot 2.38.0 kwam een doorverwijzing wel in paginabezoeken, zonder account."""
    _bezoek(db, "dashboard", aantal=412)
    _bezoek(db, "dashboard", _admin(db), aantal=78)
    _bezoek(db, "kiosk_prijzen_scherm", aantal=5)  # een tv heeft nooit een account, maar laat de pagina wel echt zien
    s = bereken_gebruiksstatistieken(db)
    assert s["totaal"] == 78 and _per_naam(s["paginas"]) == {"Overzicht": 78}
    assert s["accounts"][0]["naam"] == "admin" and s["accounts"][0]["aantal"] == 78
    assert _per_naam(s["schermen"]) == {"Prijzenscherm": 5}


def test_een_pagina_dieper_telt_bij_de_pagina_uit_het_menu(db):
    admin = _admin(db)
    _bezoek(db, "producten_lijst", admin, aantal=2)
    _bezoek(db, "product_detail", admin, aantal=3)
    _bezoek(db, "account_voorkeuren", admin)
    s = bereken_gebruiksstatistieken(db)
    assert _per_naam(s["paginas"]) == {"Producten": 5, "Mijn voorkeuren": 1}
    assert {p["naam"]: p["groep"] for p in s["paginas"]} == {"Producten": "Producten", "Mijn voorkeuren": None}


def test_wat_niemand_heeft_geopend_staat_apart(db):
    s = bereken_gebruiksstatistieken(db)
    assert sum(len(g["paginas"]) for g in s["niet_geopend"]) == len(NAV_ITEMS)
    _bezoek(db, "kluis_tellen", _admin(db), dagen_geleden=2)
    _bezoek(db, "bestellijst", _admin(db), dagen_geleden=40)
    _bezoek(db, "tellen")  # een oude doorverwijzing: niemand zag de pagina
    niet = {g["groep"]: g["paginas"] for g in bereken_gebruiksstatistieken(db, 30)["niet_geopend"]}
    assert "Kluis tellen" not in niet["Geld"] and "Kluis geschiedenis" in niet["Geld"]
    assert "Bestellijst" in niet["Bestellen"] and "Voorraad tellen" in niet["Voorraad"]
    niet = {g["groep"]: g["paginas"] for g in bereken_gebruiksstatistieken(db, 90)["niet_geopend"]}
    assert "Bestellijst" not in niet["Bestellen"]


def test_de_app_en_de_site_staan_los_van_elkaar(db):
    admin = _admin(db)
    _bezoek(db, "api_app_zoeken", admin, aantal=4)
    _bezoek(db, "tellingen_overzicht", admin, aantal=2)
    s = bereken_gebruiksstatistieken(db)
    assert s["totaal"] == 6 and s["op_de_site"] == 2
    assert _per_naam(s["app"]) == {"Zoeken": 4} and _per_naam(s["paginas"]) == {"Tellingen": 2}


def test_de_statistiek_op_een_lege_site(ingelogde_client, db):
    db.execute("DELETE FROM paginabezoeken")
    db.commit()
    tekst = ingelogde_client.get("/gebruiksstatistieken?dagen=7").data.decode()
    assert "nog niemand een pagina geopend" in tekst and "De inlogpagina is in deze periode niet geopend" in tekst
