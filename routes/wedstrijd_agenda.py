"""Je eigen wedstrijden in je telefoonagenda (2.32.0, zie wedstrijd_agenda.py): bij een thuiswedstrijd op de
Wedstrijden-pagina aanvinken dat je erbij bent, je eigen link maken of vervangen, en het iCalendar-bestand dat de
agenda-app met die link ophaalt. Dat laatste kan zonder inloggen (OPEN_ENDPOINTS): het token in de link is de sleutel."""

from flask import Response, abort, flash, jsonify, redirect, request, session, url_for

import wedstrijd_agenda
from database import get_db
from helpers.tijd import vandaag_amsterdam
from helpers.web import externe_url, is_ajax_verzoek


def register_routes(app):
    @app.route("/wedstrijden/<int:wedstrijd_id>/aanwezig", methods=["POST"])
    def wedstrijd_aanwezig_wisselen(wedstrijd_id):
        """Aanvinken (aanwezig=1) of uitvinken (aanwezig=0) dat jij bij deze thuiswedstrijd bent. Voor iedereen die is
        ingelogd, en alleen voor zichzelf."""
        db = get_db()
        terug = url_for("wedstrijden_overzicht") + f"#wedstrijd-{wedstrijd_id}"
        wedstrijd = db.execute("SELECT id, omschrijving, thuis FROM wedstrijden WHERE id = ?", (wedstrijd_id,)).fetchone()
        if wedstrijd is None or not wedstrijd["thuis"]:
            fout = "Die wedstrijd bestaat niet meer." if wedstrijd is None else "Alleen thuiswedstrijden kun je aanvinken."
            if is_ajax_verzoek():
                return jsonify({"ok": False, "fout": fout}), 404
            flash(fout, "error")
            return redirect(terug)
        aanwezig = request.form.get("aanwezig") == "1"
        wedstrijd_agenda.zet_aanwezig(db, session["gebruiker_id"], wedstrijd_id, aanwezig)
        db.commit()
        melding = (
            f"Je bent bij '{wedstrijd['omschrijving']}'." if aanwezig else f"'{wedstrijd['omschrijving']}' staat niet meer in je agenda."
        )
        if is_ajax_verzoek():
            return jsonify({"ok": True, "aanwezig": aanwezig, "melding": melding})
        flash(melding, "success")
        return redirect(terug)

    @app.route("/wedstrijden/agenda/link", methods=["POST"])
    def wedstrijden_agenda_link():
        """Je eigen link maken, of een nieuwe als de oude is uitgelekt: de oude werkt dan niet meer."""
        db = get_db()
        had_er_een = wedstrijd_agenda.link_token(db, session["gebruiker_id"]) is not None
        wedstrijd_agenda.maak_link(db, session["gebruiker_id"])
        db.commit()
        flash(
            "Je hebt een nieuwe link. De oude werkt niet meer: zet de nieuwe in je agenda-app en haal de oude agenda daar weg."
            if had_er_een
            else "Je link staat klaar. Zet hem hieronder in je agenda.",
            "success",
        )
        return redirect(url_for("wedstrijden_overzicht") + "#in-je-agenda")

    @app.route("/wedstrijden/agenda/<token>.ics")
    def wedstrijden_agenda_ics(token):
        """Het iCalendar-bestand bij een link. Een onbekend of vervangen token, of een geblokkeerd account: niet gevonden."""
        db = get_db()
        gebruiker = wedstrijd_agenda.gebruiker_bij_token(db, token)
        if gebruiker is None:
            abort(404)
        inhoud = wedstrijd_agenda.agenda_voor(
            db, gebruiker["id"], vandaag_amsterdam(), pagina_url=externe_url("wedstrijden_overzicht")
        )
        antwoord = Response(inhoud, mimetype="text/calendar")
        antwoord.headers["Content-Disposition"] = 'inline; filename="blauw-geel-wedstrijden.ics"'
        antwoord.headers["Cache-Control"] = "no-cache"
        return antwoord
