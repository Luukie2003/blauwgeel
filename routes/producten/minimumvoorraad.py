"""Producten > Minimumvoorraad (2.30.0): kloppen de minimums nog bij wat er verkocht wordt (zie minimums.py)."""

from flask import flash, redirect, render_template, request, url_for

import minimums
from database import get_db
from routes.logboek import MAX_OMSCHRIJVING, logboek_overslaan, schrijf_logboek


def _logregels(delen):
    """Wat er veranderde, verdeeld over regels die in het logboek passen: zo is elk oud minimum terug te vinden."""
    regels, regel = [], ""
    for deel in delen:
        if regel and len(regel) + len(deel) + 2 > MAX_OMSCHRIJVING:
            regels.append(regel)
            regel = ""
        regel = f"{regel}, {deel}" if regel else deel
    return regels + [regel] if regel else regels


def register_routes(app):
    @app.route("/producten/minimumvoorraad", methods=["GET", "POST"])
    def producten_minimumvoorraad():
        db = get_db()
        if request.method == "POST":
            nieuw = {}
            for pid in request.form.getlist("kies"):
                waarde = request.form.get(f"nieuw_{pid}", "").strip()
                if pid.isdigit() and waarde.isdigit():
                    nieuw[int(pid)] = int(waarde)
            veranderd = minimums.bewaar(db, nieuw)
            weg = minimums.zet_inactief(db, [int(pid) for pid in request.form.getlist("inactief") if pid.isdigit()])
            for regel in _logregels([f"{naam} {oud} → {minimum}" for naam, oud, minimum in veranderd]
                                    + [f"{naam} op inactief" for naam in weg]):
                schrijf_logboek(db, "producten_minimumvoorraad", regel)
            delen = []
            if veranderd:
                delen.append(f"{len(veranderd)} {'minimum' if len(veranderd) == 1 else 'minimums'} aangepast")
            if weg:
                delen.append(f"{len(weg)} {'product' if len(weg) == 1 else 'producten'} op inactief gezet")
            if not delen:
                logboek_overslaan()
            flash(f"{' en '.join(delen)}. De oude getallen staan in het logboek." if delen
                  else "Er is niets aangepast: vink aan wat je wilt overnemen.", "success" if delen else "error")
            return redirect(url_for("producten_minimumvoorraad"))
        return render_template("minimumvoorraad.html")

    @app.route("/producten/minimumvoorraad/resultaat")
    def minimumvoorraad_resultaat():
        """Het berekende deel: rekent met het voorspelmodel, dus pas na het laden van de pagina."""
        return render_template("_minimumvoorraad.html", uitkomst=minimums.overzicht(get_db()), tellingen=minimums.TELLINGEN)
