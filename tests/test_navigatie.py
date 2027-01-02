"""Het menu en de tabbladen (navigatie.py): wat er in staat, voor wie, en dat elke pagina te bereiken en te vinden is."""

import re
from collections import Counter
from html import unescape
from urllib.parse import urlparse

import pytest
from werkzeug.security import generate_password_hash

from conftest import stel_csrf_token_in as _csrf
from test_club_van_20_aanmeldingen import _aanmelding

from database import WACHTWOORD_HASH_METHODE
from navigatie import NAV_GROEP_ICOON, NAV_GROEP_VOLGORDE, NAV_ITEMS, bouw_menu, volledige_naam, zoekt_op

# Wat er tot 2.38.0 in het menu stond: de naam van toen en het adres.
OUDE_MENU = [
    ("Overzicht", "/"), ("Agenda", "/agenda"), ("Feesten", "/feesten"), ("Prikbord", "/bijzonderheden"),
    ("Timer op de tv", "/timer"), ("Taken", "/taken"),
    ("Voorraadoverzicht", "/voorraadoverzicht"), ("In/uit boeken", "/boeken"), ("Mutatieoverzicht", "/geschiedenis"),
    ("Voorraad tellen", "/tellen"), ("Tellingen", "/tellingen"), ("Kaartjes printen", "/kaartjes"),
    ("Bestellijst", "/bestellijst"), ("Prognose", "/prognose"), ("Boodschappenlijst", "/boodschappenlijst"),
    ("Bestellingen", "/bestellingen"), ("Factuur inboeken", "/facturen"), ("Leveranciers", "/leveranciers"),
    ("Producten", "/producten"), ("Barcodes", "/barcodes"), ("Prijslijst", "/prijslijst"),
    ("Prijzen aanpassen", "/producten/prijzen"), ("Minimumvoorraad", "/producten/minimumvoorraad"),
    ("Gegevenscontrole", "/producten/gegevenscontrole"), ("Verbruiksvoorwerpen", "/verbruiksvoorwerpen"),
    ("Kassa tellen", "/kassa/tellen"), ("Kassa geschiedenis", "/kassa/geschiedenis"),
    ("Afdracht / toevoeging", "/kassa/mutatie/nieuw"), ("Omzet en kassa", "/kassa/omzet-en-kassa"),
    ("Kluis tellen", "/kluis/tellen"), ("Kluis geschiedenis", "/kluis/geschiedenis"), ("Storting / opname", "/kluis/mutatie/nieuw"),
    ("Keuken", "/keuken"), ("Tellen", "/keuken/tellen"), ("Inboeken", "/keuken/inboeken"), ("Muteren", "/keuken/muteren"),
    ("Tellingen", "/keuken/tellingen"), ("Prijzen", "/keuken/prijzen"), ("Instellingen", "/keuken/instellingen"),
    ("Nu", "/kiosk"), ("Dia's", "/kiosk/sponsoren-leden"), ("Diashow", "/kiosk/diashow"),
    ("Prijzenscherm", "/kiosk/prijzen/instellingen"), ("Sponsoren", "/kiosk/sponsorlogos"), ("Tv's", "/kiosk/tvs"),
    ("Leden & betalingen", "/club-van-20"), ("Aanmeldingen", "/club-van-20/aanmeldingen"), ("Projecten", "/club-van-20/projecten"),
    ("Scherm & werving", "/club-van-20/instellingen"), ("Importeren / exporteren", "/club-van-20/importeren"),
    ("Stemmen", "/stemmen"), ("Bierbibliotheek", "/stemmen/bieren"),
    ("Alle rapporten", "/rapporten"), ("Verkooprapport", "/verkooprapport"), ("Omzet per seizoen", "/rapporten/seizoenen"),
    ("Seizoen in cijfers", "/rapporten/seizoen-in-cijfers"), ("Compacte uitdraai", "/rapporten/uitdraai"),
    ("Omzet per bardienst", "/rapporten/bardiensten"), ("Marge", "/rapporten/marge"), ("Inkoop en verkoop", "/rapporten/inkoop-verkoop"),
    ("Merkanalyse", "/rapporten/merk"), ("Derving", "/rapporten/derving"), ("Niet-lopers", "/rapporten/niet-lopers"),
    ("Weekoverzicht", "/week-overzicht"), ("Wedstrijden", "/wedstrijden"),
    ("Accounts beheren", "/accounts"), ("Noodstop", "/beheer/noodstop"), ("Systeemstatus", "/beheer/systeemstatus"),
    ("Club instellingen", "/club-instellingen"), ("Logboek", "/logboek"), ("Back-ups", "/backups"), ("Opslag", "/opslag"),
    ("Instellingen", "/instellingen"), ("Gebruiksstatistieken", "/gebruiksstatistieken"), ("Foutmeldingen", "/fouten"),
]


def _tekst(html):
    """De tekst van een link, zonder het getal dat erachter kan staan."""
    zonder_getal = re.sub(r'<span class="nav-badge".*?</span>', "", html, flags=re.S)
    return unescape(re.sub(r"\s+", " ", re.sub(r"<[^>]+>", " ", zonder_getal))).strip()


def _zijbalk(html):
    return html.split('id="app-zijbalk"')[1].split("</nav>")[0]


def _menu(html):
    """{onderdeel: [regels]} uit het menu van een pagina. Een onderdeel dat meteen een link is, is zijn eigen enige regel."""
    uit = {}
    for groep in re.split(r'<div class="zijbalk-groep[ "]', _zijbalk(html))[1:]:
        naam = unescape(re.search(r'data-groep="([^"]+)"', groep).group(1))
        uit[naam] = [_tekst(link) for link in re.findall(r"<a [^>]*>(.*?)</a>", groep, flags=re.S)]
    return uit


def _tabs(html):
    """(de tabbladen boven de pagina, het tabblad dat openstaat); ([], None) als de pagina er geen heeft."""
    if '<nav class="tabbladen"' not in html:
        return [], None
    balk = html.split('<nav class="tabbladen"')[1].split("</nav>")[0]
    links = re.findall(r"<a ([^>]*)>(.*?)</a>", balk, flags=re.S)
    open_ = [_tekst(tekst) for kenmerken, tekst in links if 'aria-current="page"' in kenmerken]
    assert len(open_) == 1, "er hoort precies één tabblad open te staan"
    return [_tekst(tekst) for _, tekst in links], open_[0]


def _inloggen(client, db, secties, rol="vrijwilliger"):
    db.execute(
        "INSERT INTO gebruikers (naam, wachtwoord_hash, rol, secties, aangemaakt_op) VALUES ('tester', ?, ?, ?, '2026-01-01 10:00')",
        (generate_password_hash("geheim123", method=WACHTWOORD_HASH_METHODE), rol, secties),
    )
    db.commit()
    client.post("/login", data={"naam": "tester", "wachtwoord": "geheim123", "csrf_token": _csrf(client)})


def _pagina(client, adres):
    resp = client.get(adres)
    assert resp.status_code == 200, f"{adres} geeft {resp.status_code}"
    return resp.data.decode()


# ---------- Wat er in het menu staat ----------


def test_elke_groep_heeft_een_pictogram_en_een_plek_in_de_volgorde():
    for item in NAV_ITEMS:
        assert item["groep"] in NAV_GROEP_VOLGORDE and item["groep"] in NAV_GROEP_ICOON, item["groep"]


def test_elke_pagina_hoort_bij_precies_een_item(app):
    eindpunten = Counter(endpoint for item in NAV_ITEMS for endpoint in item["endpoints"])
    assert [endpoint for endpoint, aantal in eindpunten.items() if aantal > 1] == []
    assert set(eindpunten) <= {regel.endpoint for regel in app.url_map.iter_rules()}
    for item in NAV_ITEMS:
        assert item["url_endpoint"] in item["endpoints"] and set(item.get("tab_ook_op", ())) <= set(item["endpoints"]), item["label"]


def test_het_menu_van_de_beheerder_telt_22_regels(ingelogde_client):
    menu = _menu(_pagina(ingelogde_client, "/"))
    assert menu == {
        "Overzicht": ["Overzicht"],
        "Agenda": ["Agenda"],
        "Prikbord": ["Prikbord"],
        "Voorraad": ["Tellen", "Tellingen", "In/uit boeken", "Voorraad"],
        "Bestellen": ["Bestellijst", "Prognose", "Bestellingen", "Leveranciers"],
        "Producten": ["Producten", "Prijzen"],
        "Geld": ["Kassa", "Kluis", "Omzet en kassa"],
        "Keuken": ["Keuken"],
        "Kantine-tv": ["Kantine-tv"],
        "Club van 20": ["Club van 20"],
        "Stemmen": ["Stemmen"],
        "Rapporten": ["Rapporten"],
        "Beheer": ["Beheer"],
    }
    assert list(menu) == NAV_GROEP_VOLGORDE
    assert sum(len(regels) for regels in menu.values()) == 22


def test_een_vrijwilliger_zonder_onderdelen_heeft_een_kort_menu(client, db):
    _inloggen(client, db, "")
    assert list(_menu(_pagina(client, "/"))) == ["Overzicht", "Agenda", "Prikbord", "Timer op de tv", "Rapporten"]


def test_vrijwilliger_met_kassa_ziet_de_kassa_maar_niet_de_kluis(client, db):
    _inloggen(client, db, "kassa")
    html = _pagina(client, "/kassa/tellen")
    # Van Geld is er maar één regel over: dan staat die regel zelf in het menu.
    assert list(_menu(html)) == ["Overzicht", "Agenda", "Prikbord", "Kassa", "Timer op de tv", "Rapporten"]
    assert _tabs(html) == (["Tellen", "Geschiedenis", "Afdracht / toevoeging"], "Tellen")
    assert "/kluis/" not in html and "/kassa/omzet-en-kassa" not in html


def test_vrijwilliger_met_alleen_voorraad_heeft_geen_geld_en_geen_bardienstrapport(client, db):
    _inloggen(client, db, "voorraad")
    menu = _menu(_pagina(client, "/"))
    assert menu["Voorraad"] == ["Tellen", "Tellingen", "In/uit boeken", "Voorraad"]
    assert "Geld" not in menu and "Kassa" not in menu and "Keuken" not in menu and "Beheer" not in menu
    assert "Omzet per bardienst" not in _pagina(client, "/rapporten")


def test_wat_alleen_voor_beheerders_is_staat_ook_niet_op_een_tabblad(ingelogde_client, app, db):
    """Tot 2.38.0 zag een vrijwilliger Minimumvoorraad in het menu, terwijl die pagina alleen voor beheerders is."""
    assert _tabs(_pagina(ingelogde_client, "/producten"))[0] == ["Producten", "Barcodes", "Minimum", "Controle", "Verbruik"]
    assert _tabs(_pagina(ingelogde_client, "/prijslijst"))[0] == ["Prijslijst", "Aanpassen", "Turfkaartjes"]
    vrijwilliger = app.test_client()
    _inloggen(vrijwilliger, db, "voorraad")
    assert _tabs(_pagina(vrijwilliger, "/producten"))[0] == ["Producten", "Barcodes", "Verbruik"]
    assert _tabs(_pagina(vrijwilliger, "/prijslijst"))[0] == ["Prijslijst", "Turfkaartjes"]
    assert _tabs(_pagina(vrijwilliger, "/agenda")) == ([], None)  # zonder Feesten is er niets te kiezen


def test_teamagendas_is_delegeerbaar_zonder_de_rest_van_beheer(client, db):
    _inloggen(client, db, "club")
    html = _pagina(client, "/club-instellingen")
    assert _menu(html)["Teamagenda's"] == ["Teamagenda's"] and "Beheer" not in _menu(html)
    assert 'class="cs-terug"' not in html  # er is geen Beheer om naar terug te gaan


def test_de_timer_is_voor_iedereen(client, ingelogde_client, app, db):
    vrijwilliger = app.test_client()
    _inloggen(vrijwilliger, db, "voorraad")
    html = _pagina(vrijwilliger, "/timer")
    assert _menu(html)["Timer op de tv"] == ["Timer op de tv"] and _tabs(html) == ([], None)
    tabs, open_ = _tabs(_pagina(ingelogde_client, "/timer"))
    assert tabs == ["Nu", "Dia's", "Diashow", "Prijzenscherm", "Sponsoren", "Tv's", "Timer"] and open_ == "Timer"


# ---------- Waar je bent ----------


@pytest.mark.parametrize("adres, regel, tab", [
    ("/", "Overzicht", None),
    ("/agenda", "Agenda", "Kalender"),
    ("/agenda/koppelen", "Agenda", None),  # een pagina dieper: wel in het menu, geen tabbladen
    ("/taken", "Prikbord", "Taken"),
    ("/tellen", "Tellen", None),
    ("/geschiedenis", "Voorraad", "Mutaties"),
    ("/prognose/winterstop", "Prognose", "Winterstop"),
    ("/facturen", "Bestellingen", "Facturen"),
    ("/producten/prijzen", "Prijzen", "Aanpassen"),
    ("/kluis/geschiedenis", "Kluis", "Geschiedenis"),
    ("/keuken/tellen", "Keuken", "Tellen"),
    ("/kiosk/prijzen/acties", "Kantine-tv", "Prijzenscherm"),
    ("/club-van-20/projecten", "Club van 20", "Projecten"),
    ("/stemmen/bieren", "Stemmen", "Bierbibliotheek"),
    ("/rapporten/derving", "Rapporten", None),
    ("/logboek", "Beheer", None),
])
def test_het_menu_wijst_aan_waar_je_bent(ingelogde_client, adres, regel, tab):
    html = _pagina(ingelogde_client, adres)
    links = re.findall(r'<a [^>]*class="([^"]*)"[^>]*>(.*?)</a>', _zijbalk(html), flags=re.S)
    assert [_tekst(tekst) for klassen, tekst in links if "actief" in klassen.split()] == [regel]
    assert _tabs(html)[1] == tab
    # Op een telefoon is het menu dicht: dan staat de naam op de knop.
    assert _tekst(re.search(r'id="zijbalk-toggle"[^>]*>(.*?)</button>', html, flags=re.S).group(1)) == regel


def test_van_een_rapport_en_van_beheer_ga_je_terug_naar_het_overzicht(ingelogde_client):
    for adres, overzicht, naam in (("/rapporten/marge", "/rapporten", "Rapporten"), ("/opslag", "/beheer", "Beheer")):
        link = re.search(r'<a href="([^"]+)" class="cs-terug">(.*?)</a>', _pagina(ingelogde_client, adres), flags=re.S)
        assert link.group(1) == overzicht and _tekst(link.group(2)) == naam
        assert 'class="cs-terug"' not in _pagina(ingelogde_client, overzicht)


def test_alleen_de_groep_waar_je_bent_staat_open(ingelogde_client):
    zijbalk = _zijbalk(_pagina(ingelogde_client, "/kassa/geschiedenis"))
    uitgeklapt = dict(re.findall(r'data-groep="([^"]+)">\s*<button [^>]*aria-expanded="(true|false)"', zijbalk))
    assert uitgeklapt == {"Voorraad": "false", "Bestellen": "false", "Producten": "false", "Geld": "true"}


def test_menu_klapt_in_als_accordeon_via_javascript():
    js = open("static/gedeeld.js").read()
    assert "één groep tegelijk open" in js
    assert "andere === knop && openen" in js  # alle andere groepen dicht, deze open


def test_een_wachtende_aanmelding_telt_in_het_menu_en_op_het_tabblad(ingelogde_client, db):
    assert "nav-badge" not in _pagina(ingelogde_client, "/club-van-20")
    _aanmelding(db)
    html = _pagina(ingelogde_client, "/club-van-20")
    balk = html.split('<nav class="tabbladen"')[1].split("</nav>")[0]
    for deel in (_zijbalk(html), balk):
        assert re.findall(r'<span class="nav-badge"[^>]*>(\d+)</span>', deel) == ["1"]


# ---------- Alles is te bereiken en te vinden ----------


def _bereikbaar(client):
    """Alle adressen waar je vanaf het menu komt: de regels, de tabbladen, en de links op Rapporten en Beheer. Elke pagina
    moet gewoon opengaan, zonder doorverwijzing."""
    gezien, nog = set(), ["/"]
    while nog:
        adres = nog.pop()
        if adres in gezien:
            continue
        gezien.add(adres)
        html = _pagina(client, adres)
        stukken = [_zijbalk(html)]
        if '<nav class="tabbladen"' in html:
            stukken.append(html.split('<nav class="tabbladen"')[1].split("</nav>")[0])
        if adres in ("/rapporten", "/beheer"):
            stukken += re.findall(r'<ul class="cs-rapportlijst.*?</ul>', html, flags=re.S)
        nog += [urlparse(link).path for stuk in stukken for link in re.findall(r'href="([^"]+)"', stuk)]
    return gezien


def test_elke_pagina_van_het_oude_menu_is_nog_te_bereiken(ingelogde_client):
    assert {adres for _, adres in OUDE_MENU} - _bereikbaar(ingelogde_client) == set()


@pytest.mark.parametrize("secties", ["", "voorraad", "kassa", "keuken", "stemmen", "kantine_tv", "club_van_20", "club",
                                     "voorraad,kassa,keuken,stemmen,kantine_tv,club_van_20,club"])
def test_een_vrijwilliger_kan_alles_openen_wat_er_in_zijn_menu_staat(client, app, db, secties):
    _inloggen(client, db, secties)
    bereikt = _bereikbaar(client)
    with client.session_transaction() as sessie, app.test_request_context():
        from flask import session, url_for
        session.update(dict(sessie))
        zichtbaar = {url_for(item["url_endpoint"]) for item in app.extensions["zichtbare_nav_items"]()}
    assert bereikt == zichtbaar


def _zoek(client, term):
    resp = client.get("/zoeken/live", query_string={"q": term})
    groepen = {g["titel"]: g["resultaten"] for g in resp.get_json()["groepen"]}
    return [urlparse(r["url"]).path for r in groepen.get("Pagina's", [])]


@pytest.mark.parametrize("naam, adres", [
    ("Systeemstatus", "/beheer/systeemstatus"), ("club instellingen", "/club-instellingen"), ("Kaartjes printen", "/kaartjes"),
    ("bijzonderheden", "/bijzonderheden"), ("dashboard", "/"), ("Accounts beheren", "/accounts"), ("alle rapporten", "/rapporten"),
    ("geplande taken", "/beheer/systeemstatus"), ("turfkaartjes", "/kaartjes"), ("teamagenda", "/club-instellingen"),
])
def test_de_zoekbalk_kent_de_oude_en_de_nieuwe_namen(ingelogde_client, naam, adres):
    assert adres in _zoek(ingelogde_client, naam)


def test_elke_oude_naam_vindt_zijn_pagina(app):
    adressen = {}
    for regel in app.url_map.iter_rules():
        if "GET" in regel.methods and not regel.arguments:
            adressen.setdefault(regel.endpoint, regel.rule)
    for naam, adres in OUDE_MENU:
        assert adres in [adressen[item["url_endpoint"]] for item in NAV_ITEMS if zoekt_op(item, naam)], naam


def test_een_naam_zegt_los_van_het_menu_ook_waar_het_over_gaat():
    """In de zoekresultaten, bij de favorieten en bij een taak staat een pagina zonder het menu eromheen."""
    namen = [volledige_naam(item) for item in NAV_ITEMS]
    assert len(set(namen)) == len(namen)
    assert {"Overzicht", "Prikbord", "Voorraad tellen", "Keuken tellen", "Geld → Omzet en kassa", "Kantine-tv → Dia's"} <= set(namen)


# ---------- bouw_menu zelf ----------


def test_een_regel_met_een_pagina_heet_zoals_die_pagina():
    alleen_de_timer = [item for item in NAV_ITEMS if item["url_endpoint"] == "timer_pagina"]
    menu = bouw_menu(alleen_de_timer, "timer_pagina")
    assert [(g["naam"], [r["naam"] for r in g["regels"]]) for g in menu["groepen"]] == [("Kantine-tv", ["Timer op de tv"])]
    assert menu["tabs"] == [] and menu["terug"] is None and menu["hier"] == "Timer op de tv"


def test_een_onbekende_pagina_geeft_een_menu_zonder_plek():
    menu = bouw_menu(NAV_ITEMS, "help_pagina")
    assert menu["hier"] is None and menu["tabs"] == [] and menu["terug"] is None
    assert not any(groep["actief"] for groep in menu["groepen"])


def test_een_rapport_staat_zelf_in_het_menu_als_het_overzicht_er_niet_is():
    alleen_teams = [item for item in NAV_ITEMS if item["url_endpoint"] == "club_instellingen"]
    menu = bouw_menu(alleen_teams, "club_instellingen")
    assert [r["naam"] for g in menu["groepen"] for r in g["regels"]] == ["Teamagenda's"] and menu["terug"] is None


# ---------- Wat er anders uitziet voor een vrijwilliger ----------


def test_een_vrijwilliger_heeft_geen_lege_kolom_met_knoppen(ingelogde_client, app, db):
    """De kolom met Bewerken en Archiveren was er bij een vrijwilliger wel, maar leeg: de lijnen van de tabel liepen scheef."""
    vrijwilliger = app.test_client()
    _inloggen(vrijwilliger, db, "voorraad")
    for client, met_knoppen in ((ingelogde_client, True), (vrijwilliger, False)):
        html = _pagina(client, "/producten")
        tabel = html.split('<table class="producten-tabel">')[1].split("</table>")[0]
        kop, eerste = tabel.split("<tbody>")[0], tabel.split("<tbody>")[1].split("</tr>")[0]
        assert ('class="tabel-acties"' in eerste) == met_knoppen
        assert len(re.findall(r"<th[ >]", kop)) == len(re.findall(r"<td[ >]", eerste))


def test_in_de_eenvoudige_weergave_staan_de_favorieten_ook_op_een_telefoon_in_het_menu(client, db):
    _inloggen(client, db, "voorraad")
    db.execute("UPDATE gebruikers SET eenvoudig = 1 WHERE naam = 'tester'")
    db.commit()
    favorieten = _zijbalk(_pagina(client, "/")).split('<ul class="zijbalk-favorieten">')[1].split("</ul>")[0]
    assert [_tekst(tekst) for tekst in re.findall(r"<a [^>]*>(.*?)</a>", favorieten, flags=re.S)] == [
        "Voorraad tellen", "In/uit boeken", "Bestellijst", "Prikbord"]
    smal = open("static/style.css").read().split("@media (max-width: 720px)")[1]
    assert ".app-zijbalk.open .zijbalk-favorieten { display: flex; }" in smal
