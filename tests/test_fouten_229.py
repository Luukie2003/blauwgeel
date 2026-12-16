"""Fouten die bij het nalopen van de hele site boven kwamen (2.29.0): de waarde van fusten in het voorraadoverzicht, de omzet
zonder telfouten op elke pagina hetzelfde, de app in het logboek, het live beeld van een gekoppelde tv, datums met een tijd
erachter en bedragen met een komma."""

import re
from datetime import datetime, timedelta
from pathlib import Path

import pytest
from conftest import stel_csrf_token_in as _csrf
from pdf_tekst import pdf_tekst
from test_app_api import _post, app_client  # noqa: F401 (app_client is een fixture)
from test_inkoop_verkoop import _telling
from test_kiosk_tvs import TOKEN, _gekoppeld
from test_producten_prijzen import _product

from app import app as module_app
from helpers.geld import euros, komma
from helpers.tijd import dagen_geleden, format_datum_kort
from rechten import IN_EEN_KADER
from routes.logboek import APP_ACTIES

SJABLONEN = Path(__file__).resolve().parent.parent / "templates"
TABLET = {"User-Agent": "Mozilla/5.0 (Linux; Android 13; wv) KantineTablet/3.2.0"}
HANDTERMINAL = {"User-Agent": "Mozilla/5.0 (Linux; Android 11; TC21; wv) KantineHandterminal/3.2.0"}


# ---------- Voorraadwaarde ----------


@pytest.fixture
def fusten(db):
    """Alleen 12 fusten van 60 glazen à € 2,00 in huis. De verkoopprijs van het fust zelf stond op € 0,62 (wat een glas
    kost): daarmee telden 12 fusten voor € 7,44 in plaats van € 1.440."""
    db.execute("UPDATE producten SET voorraad = 0")
    pid = _product(db, "Fust Proefbier", verkoop=0.62, inkoop=120, voorraad=12)
    db.execute("UPDATE producten SET eenheid = 'Fust', glazen_per_fust = 60, prijs_per_glas = 2.0 WHERE id = ?", (pid,))
    db.commit()
    return pid


def test_een_fust_telt_voor_al_zijn_glazen(ingelogde_client, fusten):
    pagina = ingelogde_client.get("/voorraadoverzicht").data.decode()
    assert "€ 1.440,00" in pagina and "€ 120,00" in pagina and "7,44" not in pagina
    assert "60 glazen van € 2,00" in pagina  # waar de prijs vandaan komt
    regel = next(r for r in ingelogde_client.get("/voorraadoverzicht/csv").data.decode("utf-8-sig").splitlines() if "Proefbier" in r)
    assert ";120,00;1440,00;" in regel


def test_de_pdfs_rekenen_een_fust_hetzelfde(ingelogde_client, fusten):
    assert "€ 1.440,00" in pdf_tekst(ingelogde_client.get("/voorraadoverzicht/pdf").data)
    assert "1.440" in pdf_tekst(ingelogde_client.get("/rapporten/uitdraai/pdf?voorraad=1").data)


# ---------- Omzet zonder telfouten ----------


@pytest.fixture
def telfout(db):
    """Gisteren 20 verkocht volgens de telling, vandaag staan er 5 meer dan kon: er zijn er 15 verkocht, voor € 30."""
    nu = datetime.now()
    pid = _product(db, "Telfoutbier", verkoop=2.0, voorraad=35)
    for dagen, regel in ((3, (0, 50, 2.0)), (2, (50, 30, 2.0)), (1, (30, 35, 2.0))):
        _telling(db, (nu - timedelta(days=dagen)).strftime("%Y-%m-%d 12:00"), {pid: regel})
    return pid


def _periode():
    nu = datetime.now()
    return f"van={(nu - timedelta(days=6)):%Y-%m-%d}&tot={nu:%Y-%m-%d}"


def test_verkooprapport_marge_en_inkoop_tonen_dezelfde_omzet(ingelogde_client, db, telfout):
    pagina = ingelogde_client.get(f"/verkooprapport?{_periode()}").data.decode()
    assert "Totaal in periode: <strong>€ 30,00</strong>" in pagina
    regel = next(r for r in ingelogde_client.get(f"/verkooprapport/csv?{_periode()}").data.decode("utf-8-sig").splitlines()
                 if "Telfoutbier" in r)
    assert ";15;" in regel and "30,00" in regel
    assert "€ 30,00" in pdf_tekst(ingelogde_client.get(f"/verkooprapport/pdf?{_periode()}").data)


def test_omzet_en_kassa_rekent_de_telfout_er_weer_af(db, telfout):
    from helpers.kas import _voorraad_omzet_tussen

    nu = datetime.now()
    begin = (nu - timedelta(days=4)).strftime("%Y-%m-%d 00:00")
    assert _voorraad_omzet_tussen(db, begin, nu.strftime("%Y-%m-%d 23:59")) == pytest.approx(30)


# ---------- De app in het logboek ----------


def _logboek(db, endpoint):
    return [(r["actie"], r["omschrijving"], r["gebruiker_naam"])
            for r in db.execute("SELECT * FROM logboek WHERE endpoint = ? ORDER BY id", (endpoint,))]


def test_alle_acties_uit_de_app_bestaan():
    onbekend = set(APP_ACTIES) - {r.endpoint for r in module_app.url_map.iter_rules()}
    assert not onbekend, f"Onbekende endpoints in APP_ACTIES: {onbekend}"


def test_geld_verplaatsen_in_de_app_staat_een_keer_in_het_logboek(app_client, db):  # noqa: F811
    stuur = {"type": "afdracht", "bedrag": "50", "ontvanger": "Kluis", "verzoek_id": "geld-1"}
    eerste = app_client.post("/api/app/kassa/mutatie", json=stuur, headers={**app_client.kop, **HANDTERMINAL})
    assert eerste.status_code == 200
    # De verbinding viel weg en de app stuurt hetzelfde nog een keer: niet dubbel geboekt, en niet dubbel in het logboek.
    app_client.post("/api/app/kassa/mutatie", json=stuur, headers={**app_client.kop, **HANDTERMINAL})
    ((actie, tekst, naam),) = _logboek(db, "api_app_kassa_mutatie")
    assert actie == "Kassa afdracht/toevoeging geboekt" and naam == "admin"
    assert "€ 50,00" in tekst and tekst.endswith("(via de handterminal)")


def test_een_geweigerde_actie_staat_niet_in_het_logboek(app_client, db):  # noqa: F811
    assert _post(app_client, "/api/app/kassa/mutatie", type="afdracht", bedrag="-5").status_code == 400
    assert _logboek(db, "api_app_kassa_mutatie") == []


def test_inloggen_in_de_app_een_keer_per_dag_in_het_logboek(app, db):
    client = app.test_client()
    for _ in range(3):
        assert client.post("/api/tablet-code/inloggen", json={"code": "999999"}, headers=TABLET).get_json()["geldig"]
    assert _logboek(db, "tablet_code_inloggen") == [("Ingelogd in de app", "via de tablet", "admin")]
    assert not client.post("/api/tablet-code/inloggen", json={"code": "111111"}, headers=TABLET).get_json()["geldig"]
    assert len(_logboek(db, "tablet_code_inloggen")) == 1


def test_een_prijs_in_de_app_met_de_oude_en_de_nieuwe(app_client, db):  # noqa: F811
    pid = _product(db, "Prijsbier", verkoop=2.0)
    nu = db.execute("SELECT * FROM producten WHERE id = ?", (pid,)).fetchone()
    stuur = {"naam": "Prijsbier", "min_voorraad": nu["min_voorraad"], "besteleenheid": nu["besteleenheid"] or "",
             "besteleenheid_factor": nu["besteleenheid_factor"] or 1}
    assert _post(app_client, f"/api/app/producten/{pid}/instellingen", verkoopprijs="2,50", **stuur).status_code == 200
    ((actie, tekst, _),) = _logboek(db, "api_app_product_instellingen")
    assert actie == "Product bewerkt" and tekst == "Prijsbier: verkoopprijs € 2,00 → € 2,50 (via de handterminal)"
    # Nog een keer opslaan zonder iets te veranderen: geen tweede regel.
    assert _post(app_client, f"/api/app/producten/{pid}/instellingen", verkoopprijs="2,50", **stuur).status_code == 200
    assert len(_logboek(db, "api_app_product_instellingen")) == 1


def test_het_logboek_toont_de_acties_uit_de_app(ingelogde_client, app_client, db):  # noqa: F811
    _post(app_client, "/api/app/kassa/mutatie", type="afdracht", bedrag="25", ontvanger="Kluis")
    pagina = ingelogde_client.get("/logboek").data.decode()
    assert "Kassa afdracht/toevoeging geboekt" in pagina and "api_app_" not in pagina


def test_een_prijs_archief_en_de_verkoopdagen_op_de_site_staan_er_ook_in(ingelogde_client, db):
    pid = _product(db, "Archiefbier", voorraad=0)
    ingelogde_client.post(f"/producten/{pid}/archiveren", data={"csrf_token": _csrf(ingelogde_client)})
    ((actie, tekst, naam),) = _logboek(db, "product_archiveren")
    assert actie == "Product gearchiveerd" and "Archiefbier" in tekst and naam == "admin"


# ---------- Het live beeld van de schermen ----------


def test_elke_pagina_die_in_een_kader_staat_mag_daar_ook_in():
    """Een iframe naar een pagina die dat niet mag, blijft leeg (dat was zo bij het live beeld van een gekoppelde tv)."""
    gebruikt = set()
    for pad in SJABLONEN.rglob("*.html"):
        tekst = pad.read_text(encoding="utf-8")
        if "<iframe" in tekst:
            gebruikt |= set(re.findall(r"<iframe[^>]*?url_for\(['\"](\w+)['\"]", tekst))
    assert len(gebruikt) >= 6 and gebruikt <= IN_EEN_KADER, gebruikt - IN_EEN_KADER
    assert IN_EEN_KADER <= {r.endpoint for r in module_app.url_map.iter_rules()}


def test_het_live_beeld_van_een_gekoppelde_tv(app, ingelogde_client):
    _gekoppeld(app, ingelogde_client)
    antwoord = ingelogde_client.get(f"/kiosk/t/{TOKEN}?voorbeeld=1")
    assert antwoord.status_code == 200 and antwoord.headers["X-Frame-Options"] == "SAMEORIGIN"
    assert ingelogde_client.get("/kiosk").headers["X-Frame-Options"] == "DENY"


def test_een_voorbeeld_telt_niet_als_bezoek(ingelogde_client, db):
    ingelogde_client.get("/kiosk/prijzen?voorbeeld=1")
    ingelogde_client.get("/kiosk/scherm?voorbeeld=1")
    assert db.execute("SELECT COUNT(*) FROM paginabezoeken WHERE endpoint IN ('kiosk_prijzen_scherm', 'kiosk_scherm')").fetchone()[0] == 0
    ingelogde_client.get("/kiosk/prijzen")
    assert db.execute("SELECT COUNT(*) FROM paginabezoeken WHERE endpoint = 'kiosk_prijzen_scherm'").fetchone()[0] == 1


# ---------- Datums ----------


def test_een_datum_met_een_tijd_erachter():
    assert format_datum_kort("2026-11-24 10:17") == "24-11-2026"  # was '24 10:17-11-2026'
    assert format_datum_kort("2026-11-24") == "24-11-2026" and format_datum_kort(None) == ""


def test_dagen_geleden_telt_op_de_kalender():
    ochtend = datetime(2026, 12, 16, 1, 30)
    assert dagen_geleden("2026-12-14 23:00", ochtend) == 2  # nog geen 48 uur, wel eergisteren
    assert dagen_geleden("2026-12-15 23:59", ochtend) == 1 and dagen_geleden("2026-12-16", ochtend) == 0


# ---------- Bedragen met een komma ----------


def test_bedragen():
    assert euros(1234.5) == "€ 1.234,50" and euros(2) == "€ 2,00" and euros(None) == "€ 0,00"
    assert komma(1234567.891) == "1.234.567,89" and komma(12.34, 1) == "12,3" and komma(1999.6, 0) == "2.000"
    assert komma(-0.001) == "0,00" and komma(-12.5) == "-12,50"  # geen '-0,00'


def test_geen_enkele_pagina_toont_een_bedrag_met_een_punt():
    """'%.2f' geeft € 2.00. Tonen gaat met komma() of euros(); met een punt mag alleen in wat de computer leest: de waarde
    van een invoerveld, een data-attribuut, een stijl of een link."""
    gevonden = []
    for pad in sorted(SJABLONEN.rglob("*.html")):
        for nr, regel in enumerate(pad.read_text(encoding="utf-8").splitlines(), 1):
            for m in re.finditer(r"%\.[12]f", regel):
                ervoor, erna = regel[:m.start()], regel[m.start():]
                in_attribuut = re.search(r"(value|data-[\w-]+|href|style)=\"[^\"]*$", ervoor) or "url_for(" in ervoor
                if not in_attribuut and not re.match(r"%\.[12]f['\"]\s*\|\s*format\([^|}]*\)+\s*(\|\s*replace|\)?\.replace)", erna):
                    gevonden.append(f"{pad.name}:{nr}: {regel.strip()[:110]}")
    assert not gevonden, "\n".join(gevonden)
