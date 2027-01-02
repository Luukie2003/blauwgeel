"""Beheer > Gebruiksstatistieken: welke pagina's gebruikt worden en door wie, en welke niet. Alles komt uit paginabezoeken
(zie log_paginabezoek in app.py); er kijkt niemand van buiten mee.

Wat telt, is een pagina die iemand echt te zien kreeg. Tot 2.38.0 telde ook een pagina mee waarvoor je eerst nog moest
inloggen: bijna elk bezoek "zonder account" was zo'n doorverwijzing naar de inlogpagina. Die oude regels slaan we over
(zie _echt), de nieuwe komen er niet meer bij."""

from collections import Counter
from datetime import datetime, timedelta

from flask import render_template, request

from database import get_db
from navigatie import NAV_ITEMS
from rechten import KIOSK_SCHERMEN, OPEN_ENDPOINTS

STANDAARD_PERIODE_DAGEN = 30
PERIODES = (7, 30, 90)
INLOGGEN = {"login", "wachtwoord_vergeten", "wachtwoord_instellen"}

# De namen van wat niet in het menu staat. Wat hier ook niet bij staat, heet naar zijn functie (zie _label).
NAMEN = {
    "account_voorkeuren": "Mijn voorkeuren", "account_wachtwoord": "Wachtwoord wijzigen", "tablet_code_instellen": "Inlogcode instellen",
    "help_pagina": "Help", "tips_pagina": "Tips & functies",
    "kiosk_prijzen_scherm": "Prijzenscherm", "kiosk_scherm": "Diascherm", "kiosk_tv": "Prijzen en dia's om en om",
    "kiosk_tv_scherm": "Gekoppelde tv's", "kiosk_koppelen": "Een tv koppelen",
    "stem_pagina": "Stemmen", "stem_overzicht_publiek": "Alle stemmingen",
    "club_van_20_publiek": "Club van 20", "club_van_20_aanmelden": "Aanmelden voor de Club van 20",
    "club_van_20_aanmelden_bedankt": "Bedankt voor je aanmelding",
    "scan_landing": "QR-code op een schap", "scan_landing_verbruiksvoorwerp": "QR-code bij een verbruiksvoorwerp",
}
_MENU = {item["url_endpoint"]: item for item in NAV_ITEMS}
_PAGINA_VAN = {endpoint: item["url_endpoint"] for item in NAV_ITEMS for endpoint in item["endpoints"]}


def _label(endpoint):
    """De naam van een pagina: die uit het menu of uit NAMEN, en anders de naam van de functie, die is Nederlands."""
    if endpoint in _MENU:
        return _MENU[endpoint]["label"]
    return NAMEN.get(endpoint) or endpoint.removeprefix("api_app_").removeprefix("api_tablet_").replace("_", " ").capitalize()


def _echt(rij):
    """Heeft iemand deze pagina echt gezien? Zonder account kan dat alleen bij een pagina die voor iedereen open is."""
    return rij["gebruiker_id"] is not None or rij["endpoint"] in OPEN_ENDPOINTS


def _percentiel(waarden, fractie):
    waarden = sorted(waarden)
    return waarden[min(len(waarden) - 1, int(fractie * len(waarden)))] if waarden else None


def _snelheid(db, sinds):
    """De traagste pagina's (mediaan en de 10% traagste bezoeken) en wat er los van een paginabezoek traag was."""
    per_pagina = {}
    for r in db.execute(
        """SELECT endpoint, gebruiker_id, duur_ms FROM paginabezoeken
           WHERE datum >= ? AND duur_ms IS NOT NULL AND COALESCE(soort, '') != 'bot'""",
        (sinds,),
    ).fetchall():
        if _echt(r):
            per_pagina.setdefault(r["endpoint"], []).append(r["duur_ms"])
    paginas = sorted(
        (
            {"label": _label(e), "aantal": len(d), "mediaan": _percentiel(d, 0.5), "p90": _percentiel(d, 0.9)}
            for e, d in per_pagina.items()
            if len(d) >= 3
        ),
        key=lambda x: -x["mediaan"],
    )[:12]
    traag = [
        {"label": _label(r["endpoint"]), "aantal": r["aantal"], "gemiddeld": round(r["gemiddeld"]), "langste": r["langste"]}
        for r in db.execute(
            """SELECT endpoint, COUNT(*) AS aantal, AVG(duur_ms) AS gemiddeld, MAX(duur_ms) AS langste
               FROM trage_verzoeken WHERE datum >= ? GROUP BY endpoint ORDER BY aantal DESC, langste DESC LIMIT 10""",
            (sinds,),
        ).fetchall()
    ]
    return {"snelheid": paginas, "trage_verzoeken": traag}


def _inloggen(db, sinds):
    """Hoe vaak de inlogpagina is geopend, en door wie: een mens die niet (meer) ingelogd was, een mens die zelf naar
    de inlogpagina ging, of een programma (zoekmachine, linkvoorbeeld). Bezoeken van voor 1.45.0 hebben nog geen soort."""
    tellers = {"doorverwezen": 0, "direct": 0, "bot": 0, "onbekend": 0}
    for r in db.execute(
        """SELECT COALESCE(soort, 'onbekend') AS soort, COUNT(*) AS n FROM paginabezoeken
           WHERE datum >= ? AND endpoint = 'login' GROUP BY soort""",
        (sinds,),
    ).fetchall():
        tellers[r["soort"] if r["soort"] in tellers else "onbekend"] += r["n"]
    bots_totaal = db.execute(
        "SELECT COUNT(*) FROM paginabezoeken WHERE datum >= ? AND soort = 'bot'", (sinds,)
    ).fetchone()[0]
    return {**tellers, "totaal": sum(tellers.values()), "bots_totaal": bots_totaal}


def _optellen(rijen, waarvan=lambda endpoint: endpoint):
    """[{"endpoint", "naam", "groep", "aantal", "accounts", "laatst"}], de meeste bezoeken eerst. waarvan: bij welke pagina
    een endpoint hoort; een product bekijken telt zo bij Producten."""
    uit = {}
    for r in rijen:
        endpoint = waarvan(r["endpoint"])
        regel = uit.setdefault(endpoint, {"aantal": 0, "accounts": set(), "laatst": ""})
        regel["aantal"] += r["aantal"]
        regel["laatst"] = max(regel["laatst"], r["laatst"])
        if r["gebruiker_id"] is not None:
            regel["accounts"].add(r["gebruiker_id"])
    regels = [
        {**regel, "endpoint": e, "naam": _label(e), "groep": _MENU[e]["groep"] if e in _MENU else None, "accounts": len(regel["accounts"])}
        for e, regel in uit.items()
    ]
    return sorted(regels, key=lambda r: (-r["aantal"], r["naam"]))


def _niet_geopend(paginas):
    """[{"groep", "paginas": [naam, ...]}]: wat er in het menu staat, maar in deze periode door niemand is geopend."""
    geopend = {p["endpoint"] for p in paginas}
    per_groep = {}
    for item in NAV_ITEMS:
        if item["url_endpoint"] not in geopend:
            per_groep.setdefault(item["groep"], []).append(item["label"])
    return [{"groep": groep, "paginas": namen} for groep, namen in per_groep.items()]


def bereken_gebruiksstatistieken(db, dagen=STANDAARD_PERIODE_DAGEN, nu=None):
    """Hoe de site en de app worden gebruikt. 'paginas' en 'niet_geopend' gaan over de pagina's uit het menu, zoals iemand
    die is ingelogd ze opent; wat zonder account opengaat (de tv's, de stempagina) staat er apart bij."""
    nu = nu or datetime.now()
    sinds = (nu - timedelta(days=dagen - 1)).strftime("%Y-%m-%d 00:00")
    rijen = [
        r for r in db.execute(
            """SELECT endpoint, gebruiker_id, weergave_modus, date(datum) AS dag, COUNT(*) AS aantal, MAX(datum) AS laatst
               FROM paginabezoeken WHERE datum >= ? AND COALESCE(soort, '') != 'bot'
               GROUP BY endpoint, gebruiker_id, weergave_modus, dag""",
            (sinds,),
        ).fetchall() if _echt(r)
    ]
    open_paginas = [r for r in rijen if r["endpoint"] in OPEN_ENDPOINTS or r["endpoint"].startswith("api_tablet_")]
    app = [r for r in rijen if r["endpoint"].startswith("api_app_")]
    site = [r for r in rijen if r["endpoint"] not in OPEN_ENDPOINTS and not r["endpoint"].startswith(("api_app_", "api_tablet_"))]

    per_dag, per_account, laatst = Counter(), Counter(), {}
    for r in site + app:
        per_dag[r["dag"]] += r["aantal"]
        per_account[r["gebruiker_id"]] += r["aantal"]
        laatst[r["gebruiker_id"]] = max(laatst.get(r["gebruiker_id"], ""), r["laatst"])
    hoogste = max(per_dag.values(), default=0)
    reeks = [nu - timedelta(days=i) for i in range(dagen - 1, -1, -1)]
    balken = [
        {"datum_kort": f"{dag:%d-%m}", "aantal": per_dag[f"{dag:%Y-%m-%d}"],
         "hoogte_pct": per_dag[f"{dag:%Y-%m-%d}"] / hoogste * 100 if hoogste else 0}
        for dag in reeks
    ]

    namen = {r["id"]: r["naam"] for r in db.execute("SELECT id, naam FROM gebruikers").fetchall()}
    paginas = _optellen(site, lambda endpoint: _PAGINA_VAN.get(endpoint, endpoint))
    return {
        "dagen": dagen,
        "balken": balken,
        "drukste": max(balken, key=lambda b: b["aantal"]),
        "totaal": sum(per_dag.values()),
        "op_de_site": sum(r["aantal"] for r in site),
        "paginas": paginas,
        "niet_geopend": _niet_geopend(paginas),
        "accounts": [{"naam": namen.get(i, "?"), "aantal": n, "laatst": laatst[i]} for i, n in per_account.most_common()],
        "terminal_weergave": sum(r["aantal"] for r in site if r["weergave_modus"] == "pda"),
        "app": _optellen(app),
        "schermen": _optellen(r for r in open_paginas if r["endpoint"] in KIOSK_SCHERMEN or r["endpoint"].startswith("api_tablet_")),
        "voor_iedereen": _optellen(
            r for r in open_paginas if r["endpoint"] not in KIOSK_SCHERMEN | INLOGGEN and not r["endpoint"].startswith("api_tablet_")
        ),
        "inloggen": _inloggen(db, sinds),
        **_snelheid(db, sinds),
    }


def register_routes(app):
    @app.route("/gebruiksstatistieken")
    def gebruiksstatistieken():
        dagen = request.args.get("dagen", STANDAARD_PERIODE_DAGEN, type=int)
        if dagen not in PERIODES:
            dagen = STANDAARD_PERIODE_DAGEN
        return render_template(
            "gebruiksstatistieken.html", s=bereken_gebruiksstatistieken(get_db(), dagen), periodes=PERIODES
        )
