"""2.31.0: nooit meer op de prognose wachten. Terwijl er een nieuw model wordt uitgerekend, krijgt een ander verzoek het
vorige; wat de rooktest bij het live zetten uitrekent, neemt de site over; en na een nieuwe telling warmt de pagina het
model meteen op."""

import os
import pickle
import sqlite3
import threading
from datetime import date, datetime, timedelta

import pytest

import voorspelling
from test_seizoensrapport import _product, _weekelijkse_tellingen

NU = datetime(2026, 10, 8, 12, 0)


@pytest.fixture
def model(monkeypatch, db):
    """Bewaren aan (ook op schijf), een product met geschiedenis, en tellers van hoe vaak er echt gerekend wordt."""
    monkeypatch.setattr(voorspelling, "CACHE_AAN", True)
    voorspelling.wis_bewaarde_resultaten()
    pils = _product(db, "Pils", 2.0)
    _weekelijkse_tellingen(db, {pils: (70, 2.0)}, van=date(2026, 6, 27), tot=date(2026, 10, 3))
    aantal = {"model": 0, "prognose": 0}
    echt_model, echte_prognose = voorspelling._prognose_fit, voorspelling._maak_prognose

    def geteld_model(*a, **k):
        aantal["model"] += 1
        return echt_model(*a, **k)

    def geteld_prognose(*a, **k):
        aantal["prognose"] += 1
        return echte_prognose(*a, **k)

    monkeypatch.setattr(voorspelling, "_prognose_fit", geteld_model)
    monkeypatch.setattr(voorspelling, "_maak_prognose", geteld_prognose)
    yield {"aantal": aantal, "product": pils}
    voorspelling.wis_bewaarde_resultaten()


def _nieuwe_telling(db, product, datum="2026-10-07 23:00", verkocht=90):
    tid = db.execute("INSERT INTO tellingen (datum, naam) VALUES (?, 'x')", (datum,)).lastrowid
    db.execute(
        """INSERT INTO telling_regels (telling_id, product_id, voorraad_voor, geteld_aantal, verkocht, verkoopprijs)
           VALUES (?, ?, 150, 60, ?, 2.0)""", (tid, product, verkocht),
    )
    db.commit()


def _model_sleutel(db, nu=NU):
    return voorspelling._sleutel(db, "prognose-fit", nu, (), voorspelling.model_vingerafdruk, "altijd")


def _ander_proces_rekent(db):
    """Zoals een tweede serverproces dat net aan het nieuwe model begonnen is."""
    pad = voorspelling._bezig_pad(_model_sleutel(db))
    pad.parent.mkdir(exist_ok=True)
    pad.touch()
    return pad


def test_terwijl_een_ander_proces_rekent_krijg_je_het_vorige_model(db, model):
    eerst = voorspelling.maak_prognose(db, dagen=7, nu=NU)
    _nieuwe_telling(db, model["product"])
    bezig = _ander_proces_rekent(db)

    tussendoor = voorspelling.maak_prognose(db, dagen=7, nu=NU)
    assert model["aantal"]["model"] == 1  # niet zelf gerekend en niet gewacht
    assert tussendoor["model"] == eerst["model"]  # het vorige model
    voorspelling.maak_prognose(db, dagen=7, nu=NU)
    assert model["aantal"]["prognose"] == 3  # wat met het vorige model is gerekend, wordt niet bewaard

    bezig.unlink()  # het andere proces is klaar (of nooit begonnen): dan rekent dit verzoek het zelf
    na = voorspelling.maak_prognose(db, dagen=7, nu=NU)
    assert model["aantal"]["model"] == 2 and na["model"] != eerst["model"]
    voorspelling.maak_prognose(db, dagen=7, nu=NU)
    assert model["aantal"]["prognose"] == 4  # en dat wordt weer gewoon bewaard


def test_ook_een_ander_proces_krijgt_het_vorige_model(app, db, model):
    """Het vorige model staat ook op schijf: een proces dat het zelf nooit heeft uitgerekend, kan het ook gebruiken."""
    eerst = voorspelling.maak_prognose(db, dagen=7, nu=NU)
    _nieuwe_telling(db, model["product"])
    _ander_proces_rekent(db)
    voorspelling.wis_bewaarde_resultaten()  # een ander proces: niets in het geheugen
    assert voorspelling.maak_prognose(db, dagen=7, nu=NU)["model"] == eerst["model"]
    assert model["aantal"]["model"] == 1


def test_terwijl_een_ander_verzoek_rekent_krijg_je_het_vorige_model(app, db, model, monkeypatch):
    eerst = voorspelling._bewaard(db, "prognose-fit", NU, (), lambda: voorspelling._prognose_fit(db, NU),
                                  voorspelling.model_vingerafdruk, tijdvak="altijd")
    _nieuwe_telling(db, model["product"])
    begonnen, doorgaan = threading.Event(), threading.Event()
    uitkomst = {}

    def traag_model():
        begonnen.set()
        doorgaan.wait(10)
        return {"beschikbaar": False, "nieuw": True}

    def rekenen():
        conn = sqlite3.connect(app.config["DATABASE"])
        conn.row_factory = sqlite3.Row
        try:
            uitkomst["nieuw"] = voorspelling._bewaard(conn, "prognose-fit", NU, (), traag_model,
                                                      voorspelling.model_vingerafdruk, tijdvak="altijd")
        finally:
            conn.close()

    draad = threading.Thread(target=rekenen)
    draad.start()
    try:
        assert begonnen.wait(10)
        tussendoor = voorspelling._bewaard(db, "prognose-fit", NU, (), lambda: pytest.fail("mag niet zelf rekenen"),
                                           voorspelling.model_vingerafdruk, tijdvak="altijd")
        assert tussendoor == eerst
    finally:
        doorgaan.set()
        draad.join(10)
    assert uitkomst["nieuw"] == {"beschikbaar": False, "nieuw": True}
    assert voorspelling._BEZIG == {}
    assert not list((voorspelling._schijf_pad(_model_sleutel(db)).parent).glob("*.bezig"))
    # Daarna krijgt iedereen het nieuwe.
    assert voorspelling._bewaard(db, "prognose-fit", NU, (), lambda: pytest.fail("al uitgerekend"),
                                 voorspelling.model_vingerafdruk, tijdvak="altijd") == uitkomst["nieuw"]


def test_zonder_vorig_model_wordt_er_gewoon_gerekend(db, model):
    _ander_proces_rekent(db)
    assert voorspelling.maak_prognose(db, dagen=7, nu=NU)["beschikbaar"]
    assert model["aantal"]["model"] == 1


def test_een_achtergelaten_bezig_bestand_telt_niet_mee(db, model):
    """Een proces dat onderweg is gestopt, laat zijn bestandje achter: na BEZIG_MAX_SECONDEN rekent een ander het zelf."""
    voorspelling.maak_prognose(db, dagen=7, nu=NU)
    _nieuwe_telling(db, model["product"])
    bezig = _ander_proces_rekent(db)
    oud = datetime.now().timestamp() - voorspelling.BEZIG_MAX_SECONDEN - 5
    os.utime(bezig, (oud, oud))
    voorspelling.maak_prognose(db, dagen=7, nu=NU)
    assert model["aantal"]["model"] == 2


def test_het_vorige_model_van_een_andere_database_wordt_nooit_gebruikt(app, db, model, tmp_path):
    """Twee databases in dezelfde map (zoals bij het ontwikkelen): de een krijgt nooit het model van de ander."""
    import shutil

    voorspelling.maak_prognose(db, dagen=7, nu=NU)
    shutil.copyfile(app.config["DATABASE"], tmp_path / "andere.db")
    andere = sqlite3.connect(tmp_path / "andere.db")
    andere.row_factory = sqlite3.Row
    try:
        _nieuwe_telling(andere, model["product"])
        _ander_proces_rekent(andere)
        voorspelling.maak_prognose(andere, dagen=7, nu=NU)
    finally:
        andere.close()
    assert model["aantal"]["model"] == 2  # zelf gerekend, niet het vorige model van test.db


def test_het_opruimen_laat_geen_wijzer_naar_een_weggegooid_bestand(db, model):
    voorspelling.maak_prognose(db, dagen=7, nu=NU)
    map_ = voorspelling._schijf_pad(_model_sleutel(db)).parent
    wijzers = list(map_.glob("*.vorige"))
    assert wijzers  # een wijzer naar het laatste model (zie MAG_VOORLOPIG)
    for pad in map_.glob("*.pkl"):
        pad.unlink()
    voorspelling._ruim_schijf_op(map_)
    assert not list(map_.glob("*.vorige"))


# ---------- De rooktest geeft zijn uitkomsten door ----------


def _schrijf(pad, inhoud):
    with open(pad, "wb") as f:
        pickle.dump(inhoud, f)


def _lees(pad):
    with open(pad, "rb") as f:
        return pickle.load(f)


def test_neem_bewaarde_over(tmp_path):
    van, naar = tmp_path / "van", tmp_path / "naar"
    van.mkdir()
    naar.mkdir()
    _schrijf(van / "a.pkl", "nieuw a")
    _schrijf(van / "b.pkl", "nieuw b")
    (van / "x.vorige").write_text("a.pkl")
    (van / "x.bezig").touch()
    _schrijf(van / voorspelling._TOETS_BESTAND, {"k1": "nieuw", "k2": "nieuw"})
    _schrijf(naar / "b.pkl", "eigen b")
    _schrijf(naar / voorspelling._TOETS_BESTAND, {"k0": "eigen", "k1": "oud"})

    assert voorspelling.neem_bewaarde_over(van, naar) == 3  # a.pkl, x.vorige en de terugtoets
    assert _lees(naar / "a.pkl") == "nieuw a"
    assert _lees(naar / "b.pkl") == "eigen b"  # dezelfde naam is dezelfde uitkomst: laten staan
    assert (naar / "x.vorige").read_text() == "a.pkl"
    assert not (naar / "x.bezig").exists()
    assert _lees(naar / voorspelling._TOETS_BESTAND) == {"k0": "eigen", "k1": "nieuw", "k2": "nieuw"}
    assert voorspelling.neem_bewaarde_over(tmp_path / "bestaat-niet", naar) == 0


def test_na_het_live_zetten_staat_het_model_meteen_klaar(app, db, model, tmp_path):
    """Zoals bij het live zetten: de rooktest rekent op een kopie (met dezelfde naam, in een andere map), de site neemt het
    over en hoeft na de herstart (een nieuw proces, niets in het geheugen) niet opnieuw te rekenen."""
    import rooktest

    rook = tmp_path / "rooktest"
    rook.mkdir()
    kopie_pad = rooktest._kopieer(app.config["DATABASE"], rook)
    assert kopie_pad.name == os.path.basename(app.config["DATABASE"])
    kopie = sqlite3.connect(kopie_pad)
    kopie.row_factory = sqlite3.Row
    try:
        voorspelling.maak_prognose(kopie, dagen=7, nu=NU)
    finally:
        kopie.close()
    assert model["aantal"]["model"] == 1

    echte_map = voorspelling._schijf_pad(_model_sleutel(db)).parent
    assert voorspelling.neem_bewaarde_over(rook / "voorspelling_cache", echte_map) > 0
    voorspelling.wis_bewaarde_resultaten()  # de herstart
    voorspelling.maak_prognose(db, dagen=7, nu=NU)
    assert model["aantal"]["model"] == 1 and model["aantal"]["prognose"] == 1

    # Komt er tijdens het live zetten een telling bij, dan is het model van de rooktest het vorige model.
    _nieuwe_telling(db, model["product"])
    _ander_proces_rekent(db)
    voorspelling.wis_bewaarde_resultaten()
    voorspelling.maak_prognose(db, dagen=7, nu=NU)
    assert model["aantal"]["model"] == 1


def test_de_echte_rooktest_neemt_zijn_uitkomsten_mee(app, db, model, monkeypatch):
    import mail
    import rooktest

    monkeypatch.setattr(mail, "MAIL_BESCHIKBAAR", False)
    echte_map = voorspelling._schijf_pad(_model_sleutel(db)).parent
    uitkomst = rooktest.draai(app.config["DATABASE"])
    assert uitkomst["afgerond"] and uitkomst["fouten"] == []
    assert uitkomst["overgenomen"] > 0 and list(echte_map.glob("*.pkl"))


# ---------- Na een nieuwe telling meteen opwarmen ----------


def test_het_teken_voor_het_opwarmen_verandert_bij_een_nieuwe_telling(ingelogde_client, db):
    def teken():
        tekst = ingelogde_client.get("/bestellijst").data.decode()
        return tekst.split("var teken = ", 1)[1].split(";", 1)[0]

    voor = teken()
    assert voor == teken()
    pils = _product(db, "Pils", 2.0)
    _nieuwe_telling(db, pils, datum=(datetime.now() - timedelta(hours=1)).strftime("%Y-%m-%d %H:%M"))
    assert teken() != voor
