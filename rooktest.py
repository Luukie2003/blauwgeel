"""Rooktest: opent alle pagina's van de site met de nieuwe code en een kopie van de echte database.

Bij het live zetten (uitrollen.py) start de server dit als los proces, nadat de nieuwe code is opgehaald maar voordat de
web-app herstart. Geeft een pagina een serverfout, dan zet de server de vorige versie terug: zo komt een fout die alleen
met de echte gegevens optreedt (zoals de inkoopprijs per krat in 1.44.1) niet meer live. De database zelf wordt niet
aangeraakt: alles gebeurt op een kopie in een tijdelijke map, en mail versturen staat uit.

    python3 rooktest.py /pad/naar/voorraad.db     -> één regel JSON: {"afgerond", "paginas", "doorverwezen", "fouten", "duur"}
"""

import json
import shutil
import sqlite3
import sys
import tempfile
import time
import traceback
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent

# Pagina's die je niet zomaar opent: ze loggen uit, wisselen de weergave, starten een download of horen bij het uitrollen.
OVERSLAAN = {"logout", "uitloggen", "weergave_wisselen", "uitrollen_endpoint", "status_pagina", "service_worker", "favicon_ico", "static"}
OVERSLAAN_DELEN = ("pdf", "csv", "download", "export", "uitlog", "xlsx", "zip")
MAX_FOUTEN = 10
CACHE_MAP = "voorspelling_cache"  # de bewaarde uitkomsten van het voorspelmodel, naast de database (zie voorspelling)

# Pagina's met een nummer in het adres (een product, een telling, ...) opent de rooktest met echte nummers uit de
# database: per soort een of een paar voorbeelden. Een nummer dat niet bestaat geeft hooguit een doorverwijzing.
VOORBEELDEN = {
    # Zes soorten productpagina's: het product dat het vaakst geteld is, een fust, een gearchiveerd product, een product
    # met barcodes, een keukenproduct en het eerste gewone actieve product. Meer maakt de rooktest alleen langzamer
    # (elke productpagina laat ook het voorspelmodel rekenen).
    "product_id": """SELECT DISTINCT id FROM (
            SELECT product_id AS id FROM (SELECT product_id, COUNT(*) AS n FROM telling_regels GROUP BY product_id
                                          ORDER BY n DESC LIMIT 1)
            UNION ALL SELECT MIN(id) FROM producten WHERE glazen_per_fust > 0
            UNION ALL SELECT MIN(id) FROM producten WHERE gearchiveerd = 1
            UNION ALL SELECT MIN(product_id) FROM artikelen
            UNION ALL SELECT MIN(id) FROM producten WHERE categorie = 'Keuken'
            UNION ALL SELECT MIN(id) FROM producten WHERE COALESCE(gearchiveerd, 0) = 0 AND actief = 1
        ) WHERE id IS NOT NULL LIMIT 6""",
    "telling_id": "SELECT id FROM tellingen ORDER BY datum DESC, id DESC LIMIT 2",
    "bestelling_id": "SELECT id FROM bestellingen ORDER BY id DESC LIMIT 2",
    "artikel_id": "SELECT id FROM artikelen ORDER BY id LIMIT 1",
    "leverancier_id": "SELECT id FROM leveranciers ORDER BY id LIMIT 1",
    "lid_id": "SELECT id FROM club_van_20_leden ORDER BY id DESC LIMIT 1",
    "project_id": "SELECT id FROM club_van_20_projecten ORDER BY id DESC LIMIT 1",
    "actie_id": "SELECT id FROM kiosk_acties ORDER BY id DESC LIMIT 1",
    "bardienst_id": "SELECT id FROM kiosk_bardiensten ORDER BY id DESC LIMIT 1",
    "sjabloon_id": "SELECT id FROM kiosk_sjablonen_custom ORDER BY id DESC LIMIT 1",
    "sponsor_id": "SELECT id FROM kiosk_sponsoren ORDER BY id DESC LIMIT 1",
    "item_id": "SELECT id FROM verbruiksvoorwerpen ORDER BY id DESC LIMIT 1",
    "stemvraag_id": "SELECT id FROM stemvragen ORDER BY id DESC LIMIT 1",
    "taak_id": "SELECT id FROM taken ORDER BY id DESC LIMIT 1",
    # Het eerste feest dat komt, en het laatste dat geweest is (feesten.py): de pagina verschilt.
    "evenement_id": """SELECT id FROM (
            SELECT * FROM (SELECT id FROM evenementen WHERE COALESCE(soort, 'druk') != 'rustig' AND datum >= DATE('now')
                           ORDER BY datum LIMIT 1)
            UNION SELECT * FROM (SELECT id FROM evenementen WHERE COALESCE(soort, 'druk') != 'rustig' AND datum < DATE('now')
                                 ORDER BY datum DESC LIMIT 1))""",
}
# Waar dezelfde naam bij een ander soort pagina naar een andere tabel wijst (begin van de endpointnaam -> {naam: sql}).
VOORBEELDEN_PER_SOORT = {
    "kassa_": {"telling_id": "SELECT id FROM kassa_tellingen ORDER BY id DESC LIMIT 2"},
    "kluis_": {"telling_id": "SELECT id FROM kluis_tellingen ORDER BY id DESC LIMIT 2"},
    "kiosk_sponsorlogo": {"sponsor_id": "SELECT id FROM kiosk_sponsorlogos ORDER BY id DESC LIMIT 1"},
    # De agenda van iemands wedstrijden (2.32.0): de agenda-apps halen hem zonder inloggen op, dus een fout merkt niemand.
    "wedstrijden_agenda_ics": {"token": "SELECT token FROM wedstrijd_agenda_links ORDER BY aangemaakt_op DESC LIMIT 1"},
}


def te_openen(app):
    """(endpoint, url) van elke pagina zonder variabele delen in het adres die je met GET opent."""
    from flask import url_for

    paginas = []
    with app.test_request_context("/"):
        for regel in sorted(app.url_map.iter_rules(), key=lambda r: r.rule):
            if "GET" not in regel.methods or regel.arguments or regel.endpoint in OVERSLAAN:
                continue
            if any(deel in regel.endpoint for deel in OVERSLAAN_DELEN):
                continue
            paginas.append((regel.endpoint, url_for(regel.endpoint)))
    return paginas


def te_openen_met_nummer(app, db):
    """(endpoint, url) van de GET-pagina's met nummers in het adres, ingevuld met voorbeelden uit de database. Een
    pagina waarvoor geen voorbeeld is (bijv. nog geen enkele bestelling), slaat de rooktest over."""
    from flask import url_for

    def voorbeelden(endpoint, naam):
        sql = next((s[naam] for begin, s in VOORBEELDEN_PER_SOORT.items() if endpoint.startswith(begin) and naam in s),
                   VOORBEELDEN.get(naam))
        if sql is None:
            return []
        try:
            return [r[0] for r in db.execute(sql).fetchall()]
        except sqlite3.Error:  # een tabel die (in deze database) nog niet bestaat
            return []

    paginas = []
    with app.test_request_context("/"):
        for regel in sorted(app.url_map.iter_rules(), key=lambda r: r.rule):
            if "GET" not in regel.methods or not regel.arguments or regel.endpoint in OVERSLAAN:
                continue
            if any(deel in regel.endpoint for deel in OVERSLAAN_DELEN):
                continue
            # Alleen pagina's met één nummer erin; een code of token in het adres (bijv. een wachtwoordlink) niet.
            if len(regel.arguments) != 1:
                continue
            naam = next(iter(regel.arguments))
            for waarde in voorbeelden(regel.endpoint, naam):
                paginas.append((regel.endpoint, url_for(regel.endpoint, **{naam: waarde})))
    return paginas


def _kopieer(bron, map_):
    """Een volledige, consistente kopie van de database (ook als de site er net in schrijft). Met dezelfde naam als de
    echte database, zodat wat het voorspelmodel op de kopie bewaart, ook voor de echte geldt (zie
    voorspelling._vorige_pad)."""
    doel = Path(map_) / Path(bron).name
    with sqlite3.connect(f"file:{bron}?mode=ro", uri=True) as van, sqlite3.connect(doel) as naar:
        van.backup(naar)
    return doel


def draai(bron_db):
    begin = time.monotonic()
    map_ = tempfile.mkdtemp(prefix="rooktest-")
    try:
        try:
            kopie = _kopieer(bron_db, map_)
        except sqlite3.Error as fout:  # geen database om mee te testen: dat zegt niets over de nieuwe code
            return {"afgerond": False, "paginas": 0, "doorverwezen": 0, "fouten": [f"database kopiëren mislukt: {fout}"]}
        # Wat de site al heeft uitgerekend, mag de rooktest ook gebruiken (dezelfde gegevens): is er aan het voorspelmodel
        # niets veranderd, dan hoeft hij het niet opnieuw uit te rekenen. Na afloop gaat het andersom (zie hieronder).
        echte_cache = Path(bron_db).resolve().parent / CACHE_MAP
        try:
            shutil.copytree(echte_cache, Path(map_) / CACHE_MAP, ignore=shutil.ignore_patterns("*.bezig", "*.tmp"))
        except OSError:
            pass
        try:
            sys.path.insert(0, str(BASE_DIR))
            import mail

            mail.MAIL_BESCHIKBAAR = False  # een rooktest stuurt nooit mail
            from app import create_app

            app = create_app(database_path=str(kopie))
            app.config.update(TESTING=True, SESSION_COOKIE_SECURE=False, FOUTMELDING_MAIL=False)
        except Exception as fout:  # de nieuwe code start niet eens: dat moet terug
            return {"afgerond": True, "paginas": 0, "doorverwezen": 0, "fouten": [f"de site start niet: {type(fout).__name__}: {fout}"],
                    "duur": round(time.monotonic() - begin, 1)}
        with sqlite3.connect(kopie) as db:
            # Staat de noodstop aan (zie noodstop.py), dan zou elke pagina 'afgesloten' geven: in deze kopie gaat hij
            # uit, zodat een herstel nog live kan. De echte site blijft gewoon dicht.
            try:
                db.execute("UPDATE instellingen SET noodstop_actief = 0")
            except sqlite3.OperationalError:
                pass
            db.row_factory = sqlite3.Row
            beheerder = db.execute(
                "SELECT id, naam, rol, secties, sessie_versie FROM gebruikers WHERE rol = 'beheerder' AND actief = 1 ORDER BY id LIMIT 1"
            ).fetchone()
        if beheerder is None:
            return {"afgerond": False, "paginas": 0, "doorverwezen": 0, "fouten": ["geen actieve beheerder om mee te testen"]}
        client = app.test_client()
        with client.session_transaction() as sessie:
            sessie.update(
                gebruiker_id=beheerder["id"], gebruiker_naam=beheerder["naam"], gebruiker_rol=beheerder["rol"],
                gebruiker_secties=beheerder["secties"], sessie_versie=beheerder["sessie_versie"] or 0,
            )
        with sqlite3.connect(kopie) as db:
            met_nummer = te_openen_met_nummer(app, db)
        paginas, doorverwezen, fouten = 0, 0, []
        for endpoint, url in te_openen(app) + met_nummer:
            try:
                antwoord = client.get(url)
                if antwoord.status_code >= 500:
                    fouten.append(f"{url}: HTTP {antwoord.status_code}")
                elif 300 <= antwoord.status_code < 400:
                    doorverwezen += 1
                antwoord.close()
            except Exception as fout:  # TESTING: een fout in een pagina komt hier als uitzondering binnen
                regels = traceback.format_exception(fout)
                fouten.append(f"{url}: {type(fout).__name__}: {fout} ({regels[-2].strip()[:160] if len(regels) > 1 else ''})")
            paginas += 1
            if len(fouten) >= MAX_FOUTEN:
                break
        # Geen fouten: dan gaat de nieuwe code live, en wat de rooktest daarmee heeft uitgerekend (het voorspelmodel, de
        # terugtoets) gaat naar de echte site. Zo hoeft na het live zetten niemand een minuut op de prognose te wachten.
        overgenomen = 0
        if not fouten:
            try:
                import voorspelling

                overgenomen = voorspelling.neem_bewaarde_over(Path(map_) / CACHE_MAP, echte_cache)
            except Exception as fout:  # alleen een gemiste kans: de site rekent het dan zelf
                print(f"[rooktest] uitkomsten overnemen mislukt: {fout}", file=sys.stderr)
        return {
            "afgerond": True,
            "paginas": paginas,
            "doorverwezen": doorverwezen,
            "fouten": fouten,
            "duur": round(time.monotonic() - begin, 1),
            "overgenomen": overgenomen,
        }
    finally:
        shutil.rmtree(map_, ignore_errors=True)


if __name__ == "__main__":
    try:
        uitkomst = draai(sys.argv[1])
    except Exception as fout:  # de rooktest zelf kon niet draaien: dat is iets anders dan een kapotte pagina
        uitkomst = {"afgerond": False, "paginas": 0, "doorverwezen": 0, "fouten": [f"rooktest kon niet draaien: {fout}"]}
    print(json.dumps(uitkomst))
