"""De looproute op de site (2.33.0): per plek (bar en voorraadhok) de producten op volgorde zetten, eruit halen of erbij
doen. Scannen in de volgorde waarin je loopt gaat met de Zebra (zie api_app_looproute). De regels staan in looproute.py."""

from flask import abort, flash, redirect, render_template, request, url_for

import looproute
from database import get_db
from routes.logboek import logboek_overslaan

IN_EEN_ZIN = {"bar": "de bar", "hok": "het voorraadhok"}


def opgeslagen_melding(plek, aantal):
    """De melding na het opslaan, op de site en in de app."""
    return f"De looproute van {IN_EEN_ZIN[plek]} is opgeslagen: {aantal} product{'' if aantal == 1 else 'en'} op volgorde."


def register_routes(app):
    @app.route("/tellen/looproute", methods=["GET", "POST"])
    def looproute_pagina():
        """GET: beide routes, om te schuiven. POST: 'bar' en 'hok' de product-id's op volgorde; alleen een plek waar iets
        aan veranderd is (gewijzigd_<plek> = 1) wordt opgeslagen, zodat een plek zonder route er niet vanzelf een krijgt."""
        db = get_db()
        if request.method == "POST":
            meldingen, leeg = [], False
            for plek in looproute.PLEKKEN:
                if request.form.get(f"gewijzigd_{plek}") != "1":
                    continue
                aantal = looproute.bewaar(db, plek, request.form.getlist(plek, type=int))
                if aantal:
                    meldingen.append(opgeslagen_melding(plek, aantal))
                else:
                    leeg = True
            db.commit()
            if meldingen:
                flash(" ".join(meldingen), "success")
            else:
                logboek_overslaan()
            if leeg:
                flash("Een route zonder producten kan niet. Met 'Route wissen' ga je weer alle producten langs.", "warning")
            elif not meldingen:
                flash("Er is niets veranderd aan de looproute.", "info")
            return redirect(url_for("looproute_pagina"))
        ingedeeld = looproute.indeling(db)
        niet = {plek: {p["id"] for p in d["niet"]} for plek, d in ingedeeld.items()}
        return render_template(
            "looproute.html",
            indeling=ingedeeld,
            plekken=looproute.PLEKKEN,
            in_een_zin=IN_EEN_ZIN,
            nergens=[p for p in ingedeeld["hok"]["niet"] if p["id"] in niet["bar"]],
        )

    @app.route("/tellen/looproute/<plek>/wissen", methods=["POST"])
    def looproute_wissen(plek):
        if plek not in looproute.PLEKKEN:
            abort(404)
        db = get_db()
        looproute.wis(db, plek)
        db.commit()
        flash(f"De looproute van {IN_EEN_ZIN[plek]} is gewist. Je gaat daar weer alle producten langs, per categorie op naam.", "success")
        return redirect(url_for("looproute_pagina"))
