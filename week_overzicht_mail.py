"""Verstuurt het wekelijkse omzet-overzicht per e-mail aan iedereen die dat
heeft aangevinkt bij Mijn voorkeuren. Bedoeld om elke ochtend te draaien via
een PythonAnywhere Scheduled Task -- het script doet zelf niets op andere
dagen dan maandag, dus dagelijks inplannen op een vroeg tijdstip is prima:

    python3 week_overzicht_mail.py

Draait binnen de Flask-appcontext, dus met de virtualenv actief.
"""

from datetime import datetime

from flask import render_template

import mail
import taakstatus
from app import create_app
from database import get_db
from helpers import bereken_week_overzicht, euros

SITE_URL = "https://www.kantineblauwgeel.nl"


def bouw_mailtekst(overzicht):
    regels_top = "\n".join(
        f"  - {tv['product_naam']}: {tv['verkocht']} {tv['eenheid']} ({euros(tv['omzet'])})"
        for tv in overzicht["top_verkopers"]
    ) or "  (geen verkoop deze week)"

    regels_minimum = "\n".join(
        f"  - {p['naam']}: {p['voorraad']} / {p['min_voorraad']} {p['eenheid']}"
        for p in overzicht["onder_minimum"]
    ) or (f"  ({overzicht['stop'][0]})" if overzicht.get("stop") else "  (niets onder het minimum)")

    regels_bestellingen = "\n".join(
        f"  - aangemaakt {b['aangemaakt_op']} door {b['besteld_door'] or 'onbekend'}"
        for b in overzicht["open_bestellingen"]
    ) or "  (geen openstaande bestellingen)"

    regels_mededelingen = "\n".join(
        f"  - {m['datum']} ({m['naam'] or 'onbekend'}): {m['tekst']}"
        for m in overzicht["nieuwe_mededelingen"]
    ) or "  (geen nieuwe bijzonderheden deze week)"

    regels_zonder_prijs = "\n".join(
        f"  - {p['naam']}"
        + (", geen inkoopprijs" if p["inkoopprijs"] == 0 else "")
        + (", geen verkoopprijs" if p["verkoopprijs"] == 0 else "")
        for p in overzicht["zonder_prijs"]
    ) or "  (alle actieve producten hebben een in- en verkoopprijs)"

    verschil = ""
    if overzicht["verschil_percentage"] is not None:
        teken = "+" if overzicht["verschil_percentage"] >= 0 else ""
        verschil = f" ({teken}{overzicht['verschil_percentage']:.0f}% t.o.v. week ervoor)"

    waarschuwing = ""
    if overzicht["afwijkende_periode"]:
        waarschuwing = (
            "Let op: er is nog niet t/m zondag geteld, dus wat daarna verkocht is staat hier "
            "nog niet in -- de omzetvergelijking hieronder kan daardoor vertekend zijn.\n\n"
        )

    return (
        f"Weekoverzicht {overzicht['week_van']:%d-%m-%Y} t/m {overzicht['week_tot']:%d-%m-%Y}\n\n"
        f"{waarschuwing}"
        f"Omzet: {euros(overzicht['totale_omzet'])}{verschil}\n\n"
        f"Top verkopers:\n{regels_top}\n\n"
        f"Onder minimumvoorraad:\n{regels_minimum}\n\n"
        f"Openstaande bestellingen:\n{regels_bestellingen}\n\n"
        f"Bijzonderheden van deze week:\n{regels_mededelingen}\n\n"
        f"Producten zonder in- of verkoopprijs:\n{regels_zonder_prijs}\n\n"
        f"Volledig overzicht: {SITE_URL}/week-overzicht"
    )


def main(nu=None):
    """De taak van elke ochtend. De uitkomst komt ook bij de geplande taken (taakstatus.py)."""
    if (nu or datetime.now()).weekday() != 0:
        print("Geen maandag -- niets te doen.")
        taakstatus.registreer("weekoverzicht", True, "Geen maandag, niets te doen")
        return

    app = create_app()
    try:
        gelukt, melding = _verstuur(app)
    except Exception as fout:
        taakstatus.registreer("weekoverzicht", False, f"Gecrasht: {fout}", db_pad=app.config["DATABASE"])
        raise
    taakstatus.registreer("weekoverzicht", gelukt, melding, db_pad=app.config["DATABASE"])


def _verstuur(app):
    """(gelukt, wat er gebeurde in een zin) van het versturen op maandag."""
    # test_request_context (i.p.v. alleen app_context) omdat render_template
    # via de globale context_processor ook request/session raadpleegt -- dat
    # bestaat normaal alleen tijdens een echt HTTP-verzoek, niet in dit
    # losstaande script.
    with app.test_request_context():
        db = get_db()
        overzicht = bereken_week_overzicht(db)
        tekst = bouw_mailtekst(overzicht)
        html = render_template(
            "email_week_overzicht.html", overzicht=overzicht, site_url=SITE_URL
        )

        ontvangers = [
            r["email"]
            for r in db.execute(
                """SELECT email FROM gebruikers
                   WHERE mail_week_overzicht = 1 AND email IS NOT NULL AND email != ''"""
            ).fetchall()
        ]
        if not ontvangers:
            print("Niemand heeft het weekoverzicht per mail aangevinkt -- niets verstuurd.")
            return True, "Niemand heeft het weekoverzicht aangevinkt, niets verstuurd"

        onderwerp = (
            f"Weekoverzicht {overzicht['week_van']:%d-%m} t/m {overzicht['week_tot']:%d-%m}"
        )
        mislukt = 0
        for ontvanger in ontvangers:
            gelukt = mail.stuur_mail(onderwerp, tekst, naar=ontvanger, html=html)
            print(f"  {ontvanger}: {'verstuurd' if gelukt else 'mislukt'}")
            mislukt += not gelukt
        if mislukt:
            return False, f"{mislukt} van de {len(ontvangers)} mails niet verstuurd"
        return True, f"Verstuurd aan {len(ontvangers)} {'persoon' if len(ontvangers) == 1 else 'personen'}"


if __name__ == "__main__":
    main()
