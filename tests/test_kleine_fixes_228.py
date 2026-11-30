"""2.28.0: tellingen combineren tot één pdf, gebruiksstatistieken zonder eigen controles en plaatjes, en wat er al
besteld is op het overzicht."""

from test_producten_prijzen import _product

import uptime_check
from bezoeken import is_bot, soort_bezoek
from database.migraties import _m7_bereikbaarheid_is_geen_bezoek
from helpers.status import bouw_taken


def _telling(db, datum, regels):
    """regels: {product_id: verkocht}."""
    tid = db.execute("INSERT INTO tellingen (datum, naam) VALUES (?, 'T')", (datum,)).lastrowid
    for pid, verkocht in regels.items():
        db.execute(
            """INSERT INTO telling_regels (telling_id, product_id, voorraad_voor, geteld_aantal, verkocht, verkoopprijs)
               VALUES (?, ?, 20, ?, ?, 2.0)""",
            (tid, pid, 20 - verkocht, verkocht),
        )
    db.commit()
    return tid


# ---------- Tellingen combineren tot één pdf ----------


def test_twee_tellingen_combineren_geeft_een_pdf(ingelogde_client, db):
    pid = _product(db, "Combi-pils", subcategorie="Pils")
    a = _telling(db, "2026-11-20 22:00", {pid: 5})
    b = _telling(db, "2026-11-24 22:00", {pid: 7})
    antwoord = ingelogde_client.get(f"/tellingen/gecombineerd/pdf?ids={a}&ids={b}")
    assert antwoord.status_code == 200
    assert antwoord.mimetype == "application/pdf" and antwoord.data[:4] == b"%PDF"


# ---------- Gebruiksstatistieken ----------


def test_de_eigen_bereikbaarheidscontrole_telt_als_programma():
    assert is_bot(uptime_check.USER_AGENT)
    assert soort_bezoek("login", uptime_check.USER_AGENT) == "bot"
    assert is_bot("Python-urllib/3.13")  # zo heette de controle tot 2.28.0
    assert not is_bot("Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X) AppleWebKit/605.1.15 Safari/604.1")


def test_de_controle_stuurt_zijn_eigen_naam_mee(monkeypatch):
    gezien = {}

    class Antwoord:
        status = 200

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def urlopen(verzoek, timeout):
        gezien["ua"] = verzoek.get_header("User-agent")
        return Antwoord()

    monkeypatch.setattr(uptime_check.urllib.request, "urlopen", urlopen)
    assert uptime_check.site_bereikbaar() == (True, None)
    assert gezien["ua"] == uptime_check.USER_AGENT


def test_oude_bezoeken_van_de_controle_worden_programma(db):
    for datum, gebruiker, soort in [
        ("2026-11-20 13:05", None, "direct"),  # de controle
        ("2026-11-20 14:06", None, "direct"),  # een herkansing
        ("2026-11-20 14:31", None, "direct"),  # een mens
        ("2026-11-20 15:05", None, "doorverwezen"),  # iemand die niet ingelogd was
    ]:
        db.execute(
            "INSERT INTO paginabezoeken (endpoint, gebruiker_id, weergave_modus, datum, soort) VALUES ('login', ?, 'desktop', ?, ?)",
            (gebruiker, datum, soort),
        )
    _m7_bereikbaarheid_is_geen_bezoek(db)
    soorten = [r[0] for r in db.execute("SELECT soort FROM paginabezoeken WHERE endpoint = 'login' ORDER BY datum")]
    assert soorten == ["bot", "bot", "direct", "doorverwezen"]


def test_een_dia_miniatuur_is_geen_bezoek(ingelogde_client, db):
    dia = db.execute(
        "INSERT INTO kiosk_sponsoren (titel, actief, aangemaakt_op) VALUES ('Testdia', 1, '2026-11-27 10:00')"
    ).lastrowid
    db.commit()
    ingelogde_client.get(f"/kiosk/dias/{dia}/miniatuur")
    assert db.execute("SELECT COUNT(*) FROM paginabezoeken WHERE endpoint = 'kiosk_dia_miniatuur'").fetchone()[0] == 0


# ---------- Wat er al besteld is ----------


def _open_bestelling(db, *pids):
    bid = db.execute("INSERT INTO bestellingen (status, aangemaakt_op) VALUES ('besteld', '2026-11-25 10:00')").lastrowid
    for pid in pids:
        db.execute("INSERT INTO bestelregels (bestelling_id, product_id, aantal_besteld) VALUES (?, ?, 24)", (bid, pid))
    db.commit()


def test_het_overzicht_zegt_wat_er_al_besteld_is(ingelogde_client, db):
    db.execute("UPDATE producten SET min_voorraad = 0")
    besteld = _product(db, "Al besteld cola", categorie="Fris", voorraad=2, min_voorraad=24)
    _product(db, "Nog niet besteld sinas", categorie="Fris", voorraad=3, min_voorraad=24)
    _open_bestelling(db, besteld)
    html = ingelogde_client.get("/").data.decode()
    assert "onder het minimum, 1 al besteld" in html
    rij = html.split("Al besteld cola")[1].split("</td>")[0]
    assert "besteld" in rij
    taken = bouw_taken(db, "beheerder", None)
    minimum = [t for t in taken if "onder het minimum" in t["titel"]]
    assert len(minimum) == 1 and minimum[0]["titel"].startswith("1 product ")


def test_alles_al_besteld_geeft_geen_taak(db):
    db.execute("UPDATE producten SET min_voorraad = 0")
    pid = _product(db, "Besteld bier", voorraad=1, min_voorraad=24)
    _open_bestelling(db, pid)
    assert not [t for t in bouw_taken(db, "beheerder", None) if "onder het minimum" in t["titel"]]
