"""2.29.0: een pagina leest de database in één keer (de bundel, database.Verbinding), en een paginabezoek wordt pas bewaard als
het antwoord verstuurd is."""

import sqlite3

import pytest

import backup
import bezoeken
import database
import rechten
import voorspelling
from conftest import stel_csrf_token_in as _csrf


@pytest.fixture
def pad(tmp_path):
    pad = tmp_path / "los.db"
    db = sqlite3.connect(pad)
    db.executescript("CREATE TABLE t (id INTEGER PRIMARY KEY, n INTEGER); INSERT INTO t (n) VALUES (1), (2), (3);")
    db.close()
    return pad


def _verbinding(pad, bundelen=True):
    db = sqlite3.connect(pad, factory=database.Verbinding, timeout=0)
    db.bundelen = bundelen
    return db


def _som(db):
    return db.execute("SELECT SUM(n) FROM t").fetchone()[0]


# ---------- De verbinding zelf ----------


def test_in_de_bundel_verandert_er_niets_en_daarna_kan_een_ander_weer_opslaan(pad):
    db, ander = _verbinding(pad), sqlite3.connect(pad, timeout=0)
    assert _som(db) == 6 and db.in_transaction
    ander.execute("UPDATE t SET n = n + 1")
    with pytest.raises(sqlite3.OperationalError, match="locked"):
        ander.commit()  # zolang de bundel open is: daarom alleen bij pagina's die snel klaar zijn
    assert _som(db) == 6
    db.laat_los()
    ander.commit()
    assert not db.in_transaction and _som(db) == 9


def test_zonder_bundelen_gaat_elke_vraag_los(pad):
    db = _verbinding(pad, bundelen=False)
    assert _som(db) == 6 and not db.in_transaction


def test_schrijven_sluit_de_bundel_eerst(pad):
    db, ander = _verbinding(pad), sqlite3.connect(pad, timeout=0)
    gezien = []
    db.set_trace_callback(gezien.append)
    _som(db)
    db.execute("UPDATE t SET n = 10 WHERE id = 1")
    assert [v.split()[0].rstrip(";") for v in gezien] == ["BEGIN", "SELECT", "COMMIT", "BEGIN", "UPDATE"]
    db.commit()
    assert ander.execute("SELECT SUM(n) FROM t").fetchone()[0] == 15


def test_lezen_tussendoor_bewaart_een_halve_wijziging_niet(pad):
    """De bundel mag een transactie waarin geschreven wordt nooit afsluiten: alles of niets."""
    db, ander = _verbinding(pad), sqlite3.connect(pad, timeout=0)
    _som(db)
    db.execute("UPDATE t SET n = 100 WHERE id = 1")
    assert _som(db) == 105
    db.execute("UPDATE t SET n = 100 WHERE id = 2")
    db.laat_los()
    assert db.in_transaction
    db.rollback()
    assert _som(db) == 6 and ander.execute("SELECT SUM(n) FROM t").fetchone()[0] == 6


def test_met_een_with_blok_blijft_het_ook_alles_of_niets(pad):
    db = _verbinding(pad)
    _som(db)
    with pytest.raises(ValueError), db:
        db.execute("UPDATE t SET n = 100 WHERE id = 1")
        db.execute("UPDATE t SET n = 100 WHERE id = 2")
        raise ValueError
    assert _som(db) == 6


def test_wijzigen_terwijl_je_nog_leest(pad):
    db = _verbinding(pad)
    for rij in db.execute("SELECT id, n FROM t ORDER BY id"):
        db.execute("UPDATE t SET n = ? WHERE id = ?", (rij[1] * 2, rij[0]))
    db.commit()
    assert _som(db) == 12


def test_executemany_executescript_en_een_losse_cursor_sluiten_de_bundel(pad):
    db = _verbinding(pad)
    _som(db)
    db.executemany("INSERT INTO t (n) VALUES (?)", [(4,), (5,)])
    db.commit()
    assert _som(db) == 15
    db.executescript("DELETE FROM t WHERE n > 3;")
    assert _som(db) == 6 and db.in_transaction
    cursor = db.cursor()
    assert not db.in_transaction and not db.bundelen
    cursor.execute("UPDATE t SET n = 0")
    db.rollback()
    assert _som(db) == 6


def test_een_lange_berekening_houdt_niemand_op(pad):
    db, ander = _verbinding(pad), sqlite3.connect(pad, timeout=0)
    _som(db)
    with db.zonder_bundel():
        assert _som(db) == 6 and not db.in_transaction
        ander.execute("UPDATE t SET n = 0 WHERE id = 3")
        ander.commit()
    assert _som(db) == 3 and db.in_transaction  # daarna weer gewoon


def test_een_los_blok_bundelt_alleen_zichzelf(pad):
    db = _verbinding(pad, bundelen=False)
    with db.bundel():
        _som(db)
        assert db.in_transaction
    assert not db.in_transaction and not db.bundelen
    db.bundelen = True
    with db.bundel():
        _som(db)
    assert db.in_transaction and db.bundelen  # binnen een pagina die al bundelt, blijft de bundel gewoon open


def test_wat_is_lezen():
    for sql in ("SELECT 1", "\n        select * from t", "PRAGMA database_list", "PRAGMA journal_mode"):
        assert database._leest_alleen(sql), sql
    for sql in ("UPDATE t SET n = 1", "INSERT INTO t DEFAULT VALUES", "PRAGMA user_version = 3", "BEGIN IMMEDIATE",
                "WITH x AS (SELECT 1) DELETE FROM t", "-- uitleg\nSELECT 1", "VACUUM"):
        assert not database._leest_alleen(sql), sql


# ---------- Op de site ----------


class _Meter(database.Verbinding):
    """Telt hoe vaak een verzoek de database opnieuw moet vastpakken: elke bundel en elke losse leesvraag."""

    vastgepakt = []

    def execute(self, sql, *args, **kwargs):
        was_bezig = self.in_transaction
        uitkomst = super().execute(sql, *args, **kwargs)
        if not was_bezig and database._leest_alleen(sql):
            _Meter.vastgepakt.append(" ".join(sql.split())[:60])
        return uitkomst


@pytest.fixture
def meter(monkeypatch):
    monkeypatch.setattr(database, "Verbinding", _Meter)
    _Meter.vastgepakt.clear()
    return _Meter.vastgepakt


@pytest.mark.parametrize("pagina", ["/", "/bestellijst", "/producten", "/voorraadoverzicht", "/tellingen", "/kiosk/prijzen",
                                    "/kiosk/prijzen/versie", "/kiosk/welkom", "/noodstop/status", "/api/app/start"])
def test_een_gewone_pagina_pakt_de_database_een_keer_vast(ingelogde_client, meter, pagina):
    ingelogde_client.get(pagina)  # de eerste keer kan er nog iets klaargezet worden
    meter.clear()
    assert ingelogde_client.get(pagina).status_code == 200
    assert len(meter) == 1, meter


def test_een_pagina_die_lang_kan_duren_bundelt_alleen_het_inloggen(app, ingelogde_client, monkeypatch):
    gezien = {}

    def kijk():
        db = database.get_db()
        db.execute("SELECT COUNT(*) FROM producten").fetchone()
        gezien.update(bundelen=db.bundelen, bezig=db.in_transaction)
        return "ok"

    for endpoint in ("compacte_uitdraai", "dashboard"):
        monkeypatch.setitem(app.view_functions, endpoint, kijk)
    assert ingelogde_client.get("/rapporten/uitdraai").status_code == 200
    assert gezien == {"bundelen": False, "bezig": False}
    ingelogde_client.get("/")
    assert gezien == {"bundelen": True, "bezig": True}


def test_opslaan_gaat_zonder_bundel(app, ingelogde_client, monkeypatch):
    gezien = []
    monkeypatch.setitem(app.view_functions, "boeken", lambda: gezien.append(database.get_db().bundelen) or "ok")
    ingelogde_client.get("/boeken")
    ingelogde_client.post("/boeken", data={"csrf_token": _csrf(ingelogde_client)})
    assert gezien == [True, False]


def test_na_het_verzoek_is_de_database_vrij(ingelogde_client, db):
    ingelogde_client.get("/kiosk/prijzen/versie")
    assert not db.in_transaction and not db.bundelen


def test_bij_een_serverfout_gaat_de_bundel_dicht(app, ingelogde_client, monkeypatch):
    import mail
    import uitrollen

    gezien = []

    def stuk():
        database.get_db().execute("SELECT 1 FROM producten").fetchone()
        raise RuntimeError("stuk")

    monkeypatch.setitem(app.view_functions, "dashboard", stuk)
    monkeypatch.setitem(app.config, "PROPAGATE_EXCEPTIONS", False)
    monkeypatch.setitem(app.config, "FOUTMELDING_MAIL", True)
    monkeypatch.setattr(mail, "stuur_mail", lambda *a, **k: None)
    monkeypatch.setattr(uitrollen, "huidige_commit", lambda: gezien.append(database.get_db().in_transaction))
    assert ingelogde_client.get("/").status_code == 500
    assert gezien == [False]


def test_de_lijst_met_snelle_paginas_klopt(app):
    openen = {r.endpoint for r in app.url_map.iter_rules() if "GET" in r.methods}
    assert rechten.KORT_LEZEN <= openen
    traag = ("pdf", "csv", "download", "export", "webpagina", "opslag", "opwarmen", "resultaat", "uitrollen", "backup")
    assert not [e for e in rechten.KORT_LEZEN if any(deel in e for deel in traag)]
    # Wat het voorspelmodel laat rekenen en apart wordt opgehaald, hoort er ook niet in.
    assert not rechten.KORT_LEZEN & {"dashboard_omzettrend", "dashboard_wedstrijddag", "dashboard_terugkoppeling",
                                     "bestellijst_prognose", "bestellijst_stand", "product_detail_verkoop", "tellingen_cijfers"}


@pytest.mark.parametrize("cache", [True, False])
def test_het_voorspelmodel_rekent_zonder_bundel(app, monkeypatch, tmp_path, cache):
    monkeypatch.setattr(voorspelling, "CACHE_AAN", cache)
    monkeypatch.setattr(voorspelling, "SCHIJF_AAN", False)
    with app.test_request_context("/"):
        db = database.get_db()
        assert db.bundelen
        gezien = []

        def reken():
            db.execute("SELECT COUNT(*) FROM producten").fetchone()
            gezien.append((db.bundelen, db.in_transaction))
            return {"klaar": True}

        assert voorspelling._bewaard(db, "proef", voorspelling.datetime.now(), (), reken) == {"klaar": True}
        assert gezien == [(False, False)] and db.bundelen
        monkeypatch.setattr(voorspelling, "_licht_model", lambda db, nu: gezien.append((db.bundelen, db.in_transaction)) or
                            {"beschikbaar": False})
        voorspelling._VERWACHT_CACHE.clear()
        voorspelling.verwachte_verkoop_sinds_telling(db)
        assert gezien[-1] == (False, False)
        voorspelling._VERWACHT_CACHE.clear()


def test_voorspellen_kan_ook_met_een_gewone_verbinding(pad):
    with voorspelling._los(sqlite3.connect(pad)):
        pass


# ---------- Geen WAL ----------


def test_een_database_in_wal_modus_gaat_vanzelf_terug(app):
    db = sqlite3.connect(app.config["DATABASE"])
    assert db.execute("PRAGMA journal_mode = WAL").fetchone()[0] == "wal"
    db.close()
    with app.test_request_context("/"):
        assert database.get_db().execute("PRAGMA journal_mode").fetchone()[0] == "delete"


def test_een_oude_back_up_terugzetten_brengt_geen_wal_mee(pad, tmp_path, monkeypatch):
    oud = tmp_path / "voorraad-2026-08-28.db"
    db = sqlite3.connect(oud)
    db.execute("PRAGMA journal_mode = WAL")
    db.executescript("CREATE TABLE t (id INTEGER PRIMARY KEY, n INTEGER); INSERT INTO t (n) VALUES (7);")
    db.close()
    monkeypatch.setattr(backup, "BACKUP_MAP", tmp_path)
    monkeypatch.setattr(backup, "BRON", pad)
    assert backup.herstel_backup(oud.name)
    terug = sqlite3.connect(pad)
    assert terug.execute("PRAGMA journal_mode").fetchone()[0] == "delete"
    assert terug.execute("SELECT SUM(n) FROM t").fetchone()[0] == 7


# ---------- Het paginabezoek ----------


def _bezoeken(app, tabel="paginabezoeken"):
    db = sqlite3.connect(app.config["DATABASE"])
    try:
        return [r[0] for r in db.execute(f"SELECT endpoint FROM {tabel} ORDER BY id")]
    finally:
        db.close()


def test_een_bezoek_wordt_bewaard_na_het_antwoord(app, ingelogde_client):
    app.config["BEZOEK_METEEN"] = False
    antwoord = ingelogde_client.get("/tips")
    assert antwoord.status_code == 200 and "tips_pagina" not in _bezoeken(app)
    antwoord.close()  # zo sluit de server het af als alles verstuurd is
    assert _bezoeken(app)[-1] == "tips_pagina"


def test_een_traag_deel_van_een_pagina_ook(app, ingelogde_client, monkeypatch):
    import app as app_module

    app.config["BEZOEK_METEEN"] = False
    monkeypatch.setattr(app_module, "TRAAG_MS", 0)
    ingelogde_client.get("/noodstop/status").close()
    assert _bezoeken(app, "trage_verzoeken")[-1] == "noodstop_status"


def test_een_bezette_database_geeft_geen_fout(app, capsys, monkeypatch):
    bezet = sqlite3.connect(app.config["DATABASE"])
    bezet.execute("BEGIN EXCLUSIVE")
    echt = sqlite3.connect
    monkeypatch.setattr(bezoeken.sqlite3, "connect", lambda pad: echt(pad, timeout=0))
    bezoeken.leg_vast(app.config["DATABASE"], "INSERT INTO trage_verzoeken (endpoint, duur_ms, datum) VALUES (?, ?, ?)",
                      ("x", 1, "2026-12-16 10:00"))
    assert "niet bewaard" in capsys.readouterr().out
    bezet.close()
