"""2.31.0: een nieuwe versie van de handterminal-app staat op de server (app_updates.py) en komt sinds 2.31.1 met een
downloadlink in de browser van de Zebra; en de app loopt net als de site vóór het tellen de dagen sinds de vorige telling
na (api_app_tellen_dagen)."""

import hashlib
import importlib.util
import json
import time
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from conftest import stel_csrf_token_in as _csrf
from test_secties_rechten import _login, _maak_vrijwilliger

import app_updates
import uitrollen

GEHEIM = "g" * 48
APK = b"PK\x03\x04" + b"nep-apk " * 500


@pytest.fixture
def geheim_aan(monkeypatch, tmp_path):
    pad = tmp_path / "uitrol_geheim.txt"
    pad.write_text(GEHEIM)
    monkeypatch.setattr(uitrollen, "GEHEIM_BESTAND", pad)


def _upload(client, naam="handterminal", versie="3.4.0", code="31", inhoud=APK, geheim=GEHEIM, ondertekend_als=None):
    tijdstip = int(time.time())
    getekend = ondertekend_als or (versie, code)
    return client.post(
        f"/uitrollen/app/{naam}", data=inhoud, content_type="application/vnd.android.package-archive",
        headers={
            "X-App-Versie": versie, "X-App-Code": code, "X-Uitrol-Tijd": str(tijdstip),
            "X-Uitrol-Handtekening": uitrollen.maak_handtekening(
                geheim, tijdstip, app_updates.te_ondertekenen(naam, getekend[0], getekend[1], inhoud)),
        },
    )


# ---------- Klaarzetten ----------


def test_bewaren_en_terugvinden(app):
    pad = app.config["DATABASE"]
    assert app_updates.info(pad, "handterminal") is None
    gegevens, nieuw = app_updates.bewaar(pad, "handterminal", "3.4.0", 31, APK, nu=datetime(2026, 12, 21, 10, 0))
    assert nieuw and gegevens == {"versie": "3.4.0", "code": 31, "grootte": len(APK),
                                  "sha256": hashlib.sha256(APK).hexdigest(), "geplaatst": "2026-12-21 10:00"}
    assert app_updates.info(pad, "handterminal") == gegevens
    assert app_updates.apk_pad(pad, "handterminal").read_bytes() == APK
    assert app_updates.bewaar(pad, "handterminal", "3.4.0", 31, APK)[1] is False  # precies dezelfde: niets te doen


@pytest.mark.parametrize("naam, versie, code, inhoud", [
    ("tablet", "3.4.0", 31, APK),  # (nog) geen app die zichzelf bijwerkt
    ("handterminal", "drie", 31, APK),
    ("handterminal", "3.4.0", 0, APK),
    ("handterminal", "3.4.0", 31, b"<html>geen apk</html>"),
    ("handterminal", "3.4.0", 31, b""),
])
def test_wat_geen_goede_apk_is_wordt_geweigerd(app, naam, versie, code, inhoud):
    with pytest.raises(ValueError):
        app_updates.bewaar(app.config["DATABASE"], naam, versie, code, inhoud)
    assert app_updates.info(app.config["DATABASE"], "handterminal") is None


def test_een_oudere_versie_komt_er_niet_overheen(app):
    pad = app.config["DATABASE"]
    app_updates.bewaar(pad, "handterminal", "3.4.0", 31, APK)
    with pytest.raises(ValueError):
        app_updates.bewaar(pad, "handterminal", "3.3.9", 30, APK + b"anders")
    assert app_updates.bewaar(pad, "handterminal", "3.4.1", 32, APK + b"nieuwer")[0]["versie"] == "3.4.1"


def test_een_half_vervangen_apk_wordt_niet_aangeboden(app):
    pad = app.config["DATABASE"]
    app_updates.bewaar(pad, "handterminal", "3.4.0", 31, APK)
    app_updates.apk_pad(pad, "handterminal").write_bytes(APK[:100])
    assert app_updates.info(pad, "handterminal") is None


# ---------- Vanaf het script dat live zet ----------


def test_klaarzetten_met_een_handtekening(client, app, geheim_aan):
    antwoord = _upload(client)
    assert antwoord.status_code == 200 and antwoord.get_json()["nieuw"] is True
    assert app_updates.info(app.config["DATABASE"], "handterminal")["versie"] == "3.4.0"
    assert client.get("/status").get_json()["apps"] == {"handterminal": "3.4.0"}
    assert _upload(client).get_json()["nieuw"] is False


def test_klaarzetten_zonder_geldige_handtekening_lukt_niet(client, app, geheim_aan, monkeypatch, tmp_path):
    assert _upload(client, geheim="x" * 48).status_code == 403
    # De handtekening dekt ook de versie: die achteraf veranderen kan niet.
    assert _upload(client, versie="9.9.9", code="99", ondertekend_als=("3.4.0", "31")).status_code == 403
    assert _upload(client, inhoud=b"<html>", ondertekend_als=None).status_code == 400
    assert app_updates.info(app.config["DATABASE"], "handterminal") is None
    monkeypatch.setattr(uitrollen, "GEHEIM_BESTAND", tmp_path / "bestaat-niet.txt")
    assert _upload(client).status_code == 404


# ---------- In de app ----------


def test_de_app_ziet_de_nieuwe_versie_en_krijgt_een_downloadlink(app, db):
    _maak_vrijwilliger(db, "hulp", "")  # ook zonder secties: iedereen die de Zebra gebruikt
    client = app.test_client()
    _login(client, "hulp")
    assert client.get("/api/app/start").get_json()["app_download"] is None
    assert client.get("/api/app/download/handterminal/link").status_code == 404

    app_updates.bewaar(app.config["DATABASE"], "handterminal", "3.4.1", 32, APK)
    download = client.get("/api/app/start").get_json()["app_download"]
    assert download["versie"] == "3.4.1" and download["code"] == 32
    link = client.get("/api/app/download/handterminal/link").get_json()
    assert link["versie"] == "3.4.1" and link["pad"].startswith("/app/download/handterminal.apk?t=")
    # De browser van het toestel heeft de inlog van de app niet: de link werkt zonder.
    antwoord = app.test_client().get(link["pad"])
    assert antwoord.status_code == 200 and antwoord.data == APK
    assert antwoord.mimetype == "application/vnd.android.package-archive"
    assert "Kantine-Handterminal-3.4.1.apk" in antwoord.headers["Content-Disposition"]
    assert client.get("/api/app/download/tablet/link").status_code == 404
    # Een link vragen of downloaden is geen bezoek aan een pagina.
    assert not db.execute("SELECT COUNT(*) FROM paginabezoeken WHERE endpoint IN ('api_app_download_link', 'app_download')"
                          ).fetchone()[0]


def test_niet_ingelogd_geen_downloadlink(app):
    app_updates.bewaar(app.config["DATABASE"], "handterminal", "3.4.1", 32, APK)
    antwoord = app.test_client().get("/api/app/download/handterminal/link")
    assert antwoord.status_code == 401 and b"?t=" not in antwoord.data


def test_een_downloadlink_werkt_alleen_voor_die_app_en_een_half_uur(app, monkeypatch):
    app_updates.bewaar(app.config["DATABASE"], "handterminal", "3.4.1", 32, APK)
    client = app.test_client()
    token = app_updates.maak_link(app.config["SECRET_KEY"], "handterminal")
    assert client.get(f"/app/download/handterminal.apk?t={token}").data == APK
    for pad in (
        "/app/download/handterminal.apk",
        "/app/download/handterminal.apk?t=rommel",
        f"/app/download/tablet.apk?t={token}",
        f"/app/download/handterminal.apk?t={app_updates.maak_link('een ander geheim', 'handterminal')}",
    ):
        antwoord = client.get(pad)
        assert antwoord.status_code == 403 and antwoord.data != APK, pad
        assert "verlopen" in antwoord.get_data(as_text=True)
    monkeypatch.setattr(app_updates, "LINK_GELDIG", -1)  # het half uur is om
    assert client.get(f"/app/download/handterminal.apk?t={token}").status_code == 403


# ---------- Het script dat live zet ----------


def _zet_live():
    spec = importlib.util.spec_from_file_location("zet_live", Path(__file__).resolve().parent.parent / "scripts" / "zet_live.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _build(tmp_path, versie="3.4.0", code=31):
    map_ = tmp_path / "release"
    map_.mkdir()
    (map_ / "handterminal-release.apk").write_bytes(APK)
    (map_ / "output-metadata.json").write_text(json.dumps(
        {"elements": [{"versionCode": code, "versionName": versie, "outputFile": "handterminal-release.apk"}]}))
    return map_


def test_het_script_zet_alleen_een_goede_nieuwe_app_klaar(tmp_path, monkeypatch):
    zet_live = _zet_live()
    monkeypatch.setattr(zet_live, "APK_MAP", _build(tmp_path))
    monkeypatch.setattr(zet_live, "nieuwste_app_versie", lambda: "3.4.0")
    verstuurd = []

    class Antwoord:
        def __init__(self, verzoek):
            verstuurd.append(verzoek)

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def read(self):
            return b'{"ok": true}'

    monkeypatch.setattr(zet_live.urllib.request, "urlopen", lambda verzoek, timeout: Antwoord(verzoek))

    assert zet_live.zet_app_klaar(GEHEIM, {"apps": {"handterminal": "3.4.0"}}) is None  # staat er al
    monkeypatch.setattr(zet_live, "met_releasesleutel", lambda pad: False)
    assert "niet met de vaste sleutel" in zet_live.zet_app_klaar(GEHEIM, {"apps": {}})
    monkeypatch.setattr(zet_live, "met_releasesleutel", lambda pad: True)
    monkeypatch.setattr(zet_live, "nieuwste_app_versie", lambda: "3.5.0")
    assert "noemt 3.5.0 de nieuwste" in zet_live.zet_app_klaar(GEHEIM, {"apps": {}})
    assert verstuurd == []

    monkeypatch.setattr(zet_live, "nieuwste_app_versie", lambda: "3.4.0")
    assert zet_live.zet_app_klaar(GEHEIM, {"apps": {"handterminal": "3.3.0"}}).startswith("✓")
    (verzoek,) = verstuurd
    assert verzoek.full_url.endswith("/uitrollen/app/handterminal") and verzoek.data == APK
    kop = {k.lower(): v for k, v in verzoek.header_items()}
    assert uitrollen.controleer_handtekening(
        GEHEIM, kop["x-uitrol-tijd"], kop["x-uitrol-handtekening"], app_updates.te_ondertekenen("handterminal", "3.4.0", "31", APK))


def test_de_nieuwste_versie_volgens_de_site():
    from routes.app_api import HANDTERMINAL_APP_VERSIE

    assert _zet_live().nieuwste_app_versie() == HANDTERMINAL_APP_VERSIE


# ---------- Nalopen in de app ----------


def _telling(db, dagen_geleden=3):
    datum = (datetime.now() - timedelta(days=dagen_geleden)).strftime("%Y-%m-%d %H:%M")
    db.execute("INSERT INTO tellingen (datum, naam) VALUES (?, 'x')", (datum,))
    db.commit()


def _post(client, data):
    return client.post("/api/app/tellen/dagen", json=data, headers={"X-CSRF-Token": _csrf(client)})


def test_de_app_loopt_de_dagen_na(ingelogde_client, db):
    assert ingelogde_client.get("/api/app/tellen/dagen").get_json() == {"nodig": False}  # nog nooit geteld
    _telling(db, dagen_geleden=8)  # een hele week terug, dan zitten de vaste verkoopdagen er altijd bij
    assert ingelogde_client.get("/api/app/tellen").get_json()["nalopen"] is True
    data = ingelogde_client.get("/api/app/tellen/dagen").get_json()
    assert data["nodig"] and data["keuzedagen"] and {"iso", "label", "open", "wat", "eerste"} <= set(data["dagen"][0])
    assert " om " in data["geteld_tekst"]

    keuze = data["keuzedagen"][0]["iso"]
    verzoek = {"verzoek_id": "nalopen-1", "dagen": {d["iso"]: d["open"] for d in data["dagen"]},
               "nieuw": {"datum": keuze, "naam": "Feest UC", "groep": "UC", "soort": "druk"}}
    antwoord = _post(ingelogde_client, verzoek)
    assert antwoord.status_code == 200 and "Feest UC" in antwoord.get_json()["melding"]
    assert _post(ingelogde_client, verzoek).status_code == 200  # nog eens (geen verbinding gehad): niet dubbel
    assert db.execute("SELECT COUNT(*) FROM evenementen WHERE naam = 'Feest UC' AND datum = ?", (keuze,)).fetchone()[0] == 1
    assert ingelogde_client.get("/api/app/tellen/dagen").get_json() == {"nodig": False}  # net nagelopen
    assert ingelogde_client.get("/api/app/tellen").get_json()["nalopen"] is False
    assert db.execute("SELECT COUNT(*) FROM logboek WHERE actie = 'Dagen sinds de vorige telling nagelopen'").fetchone()[0]


def test_de_app_zet_een_dag_dicht(ingelogde_client, db):
    _telling(db, dagen_geleden=8)
    data = ingelogde_client.get("/api/app/tellen/dagen").get_json()
    open_dag = next((d for d in data["dagen"] if d["open"]), None)
    if open_dag is None:
        pytest.skip("geen open dag in deze week (verkoopdagen van de testdatabase)")
    _post(ingelogde_client, {"dagen": {open_dag["iso"]: False}, "nieuw": None})
    rij = db.execute("SELECT open, bevestigd FROM verkoop_uitzonderingen WHERE datum = ?", (open_dag["iso"],)).fetchone()
    assert tuple(rij) == (0, 1)


def test_nalopen_in_de_app_vraagt_de_voorraadsectie(app, db):
    _maak_vrijwilliger(db, "kassa", "kassa")
    client = app.test_client()
    _login(client, "kassa")
    assert client.get("/api/app/tellen/dagen").status_code == 403
