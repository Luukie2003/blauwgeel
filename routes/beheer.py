"""Beheer (2.38.0): alles van het beheer op één pagina, met per onderdeel meteen hoe het ervoor staat. De onderdelen zelf
staan niet meer in het menu (navigatie.py, "onder"); ze hebben een link terug hierheen.

De technische standen (de geplande taken, de back-ups, de opslag, foutmeldingen en de noodstop) ziet alleen de
systeembeheerder, het account dat eigenaar is, net als de technische meldingen. Alles wat hier staat is al ergens bewaard:
de pagina meet zelf niets."""

from datetime import date, datetime

from flask import current_app, render_template, session

import backup as backup_module
import noodstop
import taakstatus
from database import get_db
from foutenlog import recente_open_fouten
from helpers import format_laatst_actief
from opslag import laatst_gemeten

# Per blok de onderdelen: (endpoint, naam of None voor de naam uit het menu, wat je er doet, plek op die pagina).
BLOKKEN = [
    ("Instellen", [
        ("club_instellingen", None, "De wedstrijden van voetbal.nl die vanzelf in de Agenda komen.", None),
        ("instellingen_pagina", "Mededeling op de site", "Een balk bovenaan elke pagina, voor iedereen die is ingelogd.", "mededeling"),
        ("instellingen_pagina", "Mail en privacy", "Waar meldingen naartoe gaan, en bij wie je terechtkunt met een privacyvraag.", "mail"),
    ]),
    ("Mensen", [
        ("accounts_lijst", None, "Wie kan inloggen, en wat iemand mag.", None),
        ("logboek", None, "Wie wat heeft gedaan, en wanneer.", None),
    ]),
    ("Techniek", [
        ("systeemstatus", None, "Wat de server vanzelf doet, zoals het weerbericht ophalen.", None),
        ("backups_lijst", None, "Een kopie van alle gegevens maken, downloaden of terugzetten.", None),
        ("opslag_pagina", None, "Hoeveel ruimte de site gebruikt, en wat het meeste inneemt.", None),
        ("fouten_lijst", None, "Wat er misging als iemand een foutpagina kreeg.", None),
        ("gebruiksstatistieken", None, "Hoe vaak elke pagina wordt geopend, en welke helemaal niet.", None),
        ("noodstop_pagina", None, "De hele site en de schermen in één keer afsluiten.", None),
    ]),
]


def _aantal(n, een, meer):
    return f"{n} {een if n == 1 else meer}"


def _dag(moment, nu=None):
    """'vandaag', 'gisteren' of 'op 28-12'."""
    dagen = ((nu or datetime.now()).date() - moment.date()).days
    return {0: "vandaag", 1: "gisteren"}.get(dagen, f"op {moment.day}-{moment.month}")


def _stand_taken(db):
    standen = [taak["stand"] for taak in taakstatus.overzicht(db)]
    if "probleem" in standen:
        return {"kleur": "rood", "tekst": _aantal(standen.count("probleem"), "taak loopt niet", "taken lopen niet")}
    if "mislukt" in standen:
        return {"kleur": "oranje", "tekst": _aantal(standen.count("mislukt"), "taak mislukte de laatste keer", "taken mislukten de laatste keer")}
    if set(standen) == {"wacht"}:
        return {"kleur": "grijs", "tekst": "nog niet gedraaid"}
    return {"kleur": "groen", "tekst": "alles gelukt"}


def _stand_backup():
    status = backup_module.bereken_backup_status()
    if status["ok"]:
        return {"kleur": "groen", "tekst": f"{_dag(status['laatste'])} gelukt"}
    return {"kleur": "rood", "tekst": "let op", "uitleg": status["tekst"]}


def _stand_opslag(db):
    meting = laatst_gemeten(db)  # de bewaarde meting, zonder de schijf af te lopen
    if meting is None:
        return {"kleur": "grijs", "tekst": "nog niet gemeten"}
    return {"kleur": {"ok": "groen", "kritiek": "rood"}.get(meting["niveau"], "oranje"), "tekst": f"{meting['percentage']:.0f}% vol"}


def _stand_fouten(db):
    open_fouten = recente_open_fouten(db)
    return {"kleur": "oranje", "tekst": f"{open_fouten} deze week"} if open_fouten else {"kleur": "groen", "tekst": "geen deze week"}


def _stand_noodstop(db):
    toestand = noodstop.toestand(db)
    if toestand["actief"]:
        return {"kleur": "rood", "tekst": "alles is afgesloten"}
    return {"kleur": "groen", "tekst": "alles is open"}


def standen(db, eigenaar):
    """{endpoint of (endpoint, plek): {"tekst", "kleur", "uitleg"}}. Een kleur hebben alleen de onderdelen die goed of fout
    kunnen gaan, en die ziet alleen de eigenaar; de rest is gewoon informatie. uitleg vervangt de vaste zin."""
    uit = {}
    wedstrijden = db.execute(
        "SELECT COUNT(*) FROM wedstrijden WHERE datum >= ? AND afgelast_bron IS NOT 'weg'", (date.today().isoformat(),)
    ).fetchone()[0]
    if db.execute("SELECT 1 FROM agenda_feeds LIMIT 1").fetchone():
        uit["club_instellingen"] = {"tekst": _aantal(wedstrijden, "wedstrijd", "wedstrijden") if wedstrijden else "geen wedstrijden gepland"}
    else:
        uit["club_instellingen"] = {"tekst": "nog niet gekoppeld"}

    rij = db.execute("SELECT banner_tekst FROM instellingen WHERE id = 1").fetchone()
    tekst = rij["banner_tekst"] if rij else None
    uit["instellingen_pagina", "mededeling"] = {"tekst": "staat aan", "uitleg": f"“{tekst}”"} if tekst else {"tekst": "staat uit"}

    uit["accounts_lijst"] = {"tekst": _aantal(db.execute("SELECT COUNT(*) FROM gebruikers WHERE actief = 1").fetchone()[0], "account", "accounts")}
    laatste = db.execute("SELECT datum FROM logboek ORDER BY id DESC LIMIT 1").fetchone()
    if laatste:
        uit["logboek"] = {"tekst": f"laatste {format_laatst_actief(laatste['datum'])}"}

    if eigenaar:
        uit["systeemstatus"] = _stand_taken(db)
        uit["backups_lijst"] = _stand_backup()
        uit["opslag_pagina"] = _stand_opslag(db)
        uit["fouten_lijst"] = _stand_fouten(db)
        uit["noodstop_pagina"] = _stand_noodstop(db)
    return uit


def blokken(items, stand):
    """[{"naam", "onderdelen": [{"naam", "endpoint", "plek", "uitleg", "stand"}]}] voor de pagina's die dit account mag zien
    (items, zie app.py), met per onderdeel de stand uit standen()."""
    namen = {item["url_endpoint"]: item["label"] for item in items}
    uit = []
    for blok, onderdelen in BLOKKEN:
        rijen = []
        for endpoint, naam, uitleg, plek in onderdelen:
            if endpoint not in namen:
                continue
            s = stand.get((endpoint, plek) if plek else endpoint)
            rijen.append({
                "naam": naam or namen[endpoint], "endpoint": endpoint, "plek": plek, "stand": s,
                "uitleg": (s or {}).get("uitleg") or uitleg,
            })
        if rijen:
            uit.append({"naam": blok, "onderdelen": rijen})
    return uit


def register_routes(app):
    @app.route("/beheer")
    def beheer_overzicht():
        db = get_db()
        eigenaar = noodstop.is_eigenaar(db, session.get("gebruiker_id"))
        stand = standen(db, eigenaar)
        return render_template(
            "beheer.html",
            blokken=blokken(current_app.extensions["zichtbare_nav_items"](), stand),
            eigenaar=eigenaar,
            aandacht=sum(s.get("kleur") in ("oranje", "rood") for s in stand.values()),
        )
