"""Vóór het tellen de dagen sinds de laatste telling nalopen (2.31.0): wat er volgens de agenda open was staat aangevinkt,
uitvinken zet die dag dicht, en een dag met verkoop die er niet bij staat (een feest in de winterstop) zet je erbij."""

from datetime import date, datetime, time, timedelta

from conftest import stel_csrf_token_in as _csrf

from activiteiten import moet_nalopen
from routes.tellen.nalopen import nalopen_nodig
from voorspelling import dagen_sinds_laatste_telling

VANDAAG = date.today()


def _telling(db, dagen_geleden=8, uur=18):
    db.execute("INSERT INTO tellingen (datum, naam) VALUES (?, 'Test')",
               (datetime.combine(VANDAAG - timedelta(days=dagen_geleden), time(uur, 0)).strftime("%Y-%m-%d %H:%M"),))
    db.commit()


def _laatste(weekdag):
    """De laatste dag vóór vandaag met deze weekdag (maandag = 0)."""
    return next(VANDAAG - timedelta(days=i) for i in range(1, 8) if (VANDAAG - timedelta(days=i)).weekday() == weekdag)


def test_zonder_telling_begint_de_looplijst_meteen(ingelogde_client, db):
    assert not moet_nalopen(db)
    assert ingelogde_client.get("/tellen/lopen/starten").headers["Location"] == "/tellen/lopen"


def test_de_looplijst_vraagt_eerst_op_welke_dagen_er_verkocht_is(ingelogde_client, db):
    _telling(db)
    resp = ingelogde_client.get("/tellen/lopen/starten")
    assert resp.headers["Location"] == "/tellen/dagen?verder=lopen"
    tekst = ingelogde_client.get("/tellen/dagen?verder=lopen").data.decode()
    woensdag = _laatste(2)
    assert "Eerst even: wanneer is er verkocht?" in tekst
    assert f'name="open_{woensdag.isoformat()}" value="1" checked' in tekst  # een vaste verkoopdag staat aangevinkt
    assert "Nog een dag met verkoop" in tekst
    assert "Eerst even: wanneer is er verkocht?" in ingelogde_client.get("/tellen").data.decode()  # ook bovenaan tellen


def test_uitvinken_en_een_feest_erbij_en_daarna_vraagt_het_niet_nog_eens(ingelogde_client, db):
    _telling(db)
    woensdag, zaterdag, vrijdag = _laatste(2), _laatste(5), _laatste(4)
    resp = ingelogde_client.post("/tellen/dagen", data={
        "csrf_token": _csrf(ingelogde_client), "verder": "lopen",
        "dag": [woensdag.isoformat(), zaterdag.isoformat()], f"open_{zaterdag.isoformat()}": "1",  # woensdag uitgevinkt
        "nieuw_datum": vrijdag.isoformat(), "nieuw_naam": "  Feest   UC ", "nieuw_groep": "UC", "nieuw_soort": "druk"})
    assert resp.headers["Location"] == "/tellen/lopen/starten"
    assert tuple(db.execute("SELECT open, opmerking, bevestigd FROM verkoop_uitzonderingen WHERE datum = ?",
                            (woensdag.isoformat(),)).fetchone()) == (0, "Bij het tellen nagelopen", 1)
    assert db.execute("SELECT COUNT(*) FROM verkoop_uitzonderingen WHERE datum = ?", (zaterdag.isoformat(),)).fetchone()[0] == 0
    assert tuple(db.execute("SELECT naam, soort, groep FROM evenementen WHERE datum = ?", (vrijdag.isoformat(),)).fetchone()) \
        == ("Feest UC", "druk", "UC")
    assert "Dagen sinds de vorige telling nagelopen" in [r[0] for r in db.execute("SELECT actie FROM logboek")]

    assert not moet_nalopen(db) and nalopen_nodig(db) is None
    assert ingelogde_client.get("/tellen/lopen/starten").headers["Location"] == "/tellen/lopen"
    assert "Eerst even" not in ingelogde_client.get("/tellen").data.decode()
    dagen = {d["iso"]: d for d in dagen_sinds_laatste_telling(db)["dagen"]}
    assert not dagen[woensdag.isoformat()]["open"] and dagen[vrijdag.isoformat()]["open"]
    assert "Feest UC (evenement)" in dagen[vrijdag.isoformat()]["wat"]


def test_alleen_dagen_uit_de_periode_tellen(ingelogde_client, db):
    _telling(db)
    buiten = VANDAAG - timedelta(days=30)
    ingelogde_client.post("/tellen/dagen", data={
        "csrf_token": _csrf(ingelogde_client), "dag": [buiten.isoformat()], "nieuw_datum": buiten.isoformat(), "nieuw_naam": "Oud"})
    assert db.execute("SELECT COUNT(*) FROM verkoop_uitzonderingen").fetchone()[0] == 0
    assert db.execute("SELECT COUNT(*) FROM evenementen").fetchone()[0] == 0


def test_ook_in_de_winterstop_vraagt_het_naar_een_feest(ingelogde_client, db):
    _telling(db)
    db.executemany("INSERT INTO verkoop_uitzonderingen (datum, open, opmerking) VALUES (?, 0, 'Winterstop')",
                   [((VANDAAG - timedelta(days=i)).isoformat(),) for i in range(10)])
    db.commit()
    gegevens = nalopen_nodig(db)
    assert gegevens is not None and gegevens["dagen"] == [] and gegevens["keuzedagen"]
    tekst = ingelogde_client.get("/tellen/dagen").data.decode()
    assert "Volgens de agenda was de kantine sinds de vorige telling dicht" in tekst
    assert '<details class="nalopen-erbij" open>' in tekst


def test_een_dag_die_je_dicht_zette_heet_niet_training(ingelogde_client, db):
    """2.31.2: een woensdag die op de agenda dicht was gezet, heette bij het nalopen 'training', ook in de winterstop."""
    _telling(db)
    woensdag = _laatste(2)
    winterstop = [(VANDAAG - timedelta(days=i)).isoformat() for i in range(10)]
    db.executemany("INSERT INTO verkoop_uitzonderingen (datum, open, opmerking, bevestigd) VALUES (?, 0, ?, ?)",
                   [(iso, "Winterstop", 0) for iso in winterstop if iso != woensdag.isoformat()]
                   + [(woensdag.isoformat(), "Op de agenda dicht gezet", 1)])
    db.commit()
    dagen = nalopen_nodig(db)["dagen"]
    assert [(d["iso"], d["open"], d["wat"]) for d in dagen] == [(woensdag.isoformat(), False, ["er is niets verkocht"])]
    assert '<span class="tekst-zacht">er is niets verkocht</span>' in ingelogde_client.get("/tellen/dagen").data.decode()
    app = ingelogde_client.get("/api/app/tellen/dagen").get_json()["dagen"]  # op de Zebra net zo
    assert [(d["open"], d["wat"]) for d in app] == [(False, "er is niets verkocht")]


def test_net_geteld_dan_valt_er_niets_na_te_lopen(ingelogde_client, db):
    db.execute("INSERT INTO tellingen (datum, naam) VALUES (?, 'Test')", (datetime.now().strftime("%Y-%m-%d %H:%M"),))
    db.commit()
    assert nalopen_nodig(db) is None
    assert ingelogde_client.get("/tellen/lopen/starten").headers["Location"] == "/tellen/lopen"
