"""Beheer > Geplande taken: wanneer elke taak (back-up, teamagenda's, weerbericht, weekoverzicht, bereikbaarheid) voor het
laatst heeft gedraaid en gelukt is (zie taakstatus.py). Alleen voor de systeembeheerder, het account dat eigenaar is (zie
noodstop.py). De andere technische standen staan op Beheer (routes/beheer.py)."""

from flask import flash, redirect, render_template, session, url_for

import mail
import noodstop
import taakstatus
from database import get_db


def register_routes(app):
    @app.route("/beheer/systeemstatus")
    def systeemstatus():
        db = get_db()
        if not noodstop.is_eigenaar(db, session.get("gebruiker_id")):
            flash("De geplande taken zijn alleen voor de systeembeheerder.", "error")
            return redirect(url_for("dashboard"))
        return render_template(
            "systeemstatus.html",
            taken=taakstatus.overzicht(db),
            ontvanger=mail.systeembeheerder_adres(db),
        )
