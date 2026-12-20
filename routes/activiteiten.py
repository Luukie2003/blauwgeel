"""Start > Agenda: wat er in de kantine gebeurt, en sinds 2.31.0 ook waar je het allemaal instelt (zie activiteiten.py).
De formulieren voor evenementen, uitzonderingen, de vaste verkoopdagen en thuiswedstrijden gebruiken de bestaande
routes (routes/prognose.py, routes/dashboard.py) en komen met terug=agenda hier terug, bij de dag waar je was."""

import json
from datetime import date, timedelta

from flask import flash, redirect, render_template, request, session, url_for

import taakstatus
from activiteiten import DAGEN_KEUZES, bouw_agenda, eerste_dag_na, kies_dagen, laatste_telling, zet_dag
from database import get_db
from helpers.tijd import vandaag_amsterdam
from helpers.toegang import heeft_sectie_toegang
from helpers.web import terug_url
from helpers.wedstrijden import OVERIG_TEAM, agenda_teams
from voorspelling import _WEEKDAG, maak_prognose

GEWEEST_MAX_DAGEN = 42  # zo ver terug laat de agenda de dagen sinds de laatste telling hooguit zien


def _teamagenda(db):
    """Hoe het met de teamagenda's gaat, voor het blokje onderaan: {aantal, tekst, ok} of None."""
    aantal = db.execute("SELECT COUNT(*) FROM agenda_feeds").fetchone()[0]
    try:
        taak = next((t for t in taakstatus.overzicht(db) if t["sleutel"] == "agenda"), None)
    except Exception:  # tabel bestaat nog niet (een lege database)
        taak = None
    if taak is None:
        return {"aantal": aantal, "tekst": None, "ok": True}
    tekst = f"laatst bijgewerkt {taakstatus.leesbaar(taak['laatst_gelukt'])}" if taak["laatst_gelukt"] else None
    return {"aantal": aantal, "tekst": tekst, "ok": taak["stand"] in ("ok", "wacht"), "melding": taak["melding"]}


def register_routes(app):
    @app.route("/agenda")
    def agenda():
        db = get_db()
        vandaag = vandaag_amsterdam()
        dagen = kies_dagen(request.args.get("dagen"))
        telling = laatste_telling(db)
        geweest, eerste = [], vandaag
        if telling is not None:
            eerste = min(vandaag, max(eerste_dag_na(telling), vandaag - timedelta(days=GEWEEST_MAX_DAGEN)))
            geweest = bouw_agenda(db, vandaag, van=eerste, tot=vandaag - timedelta(days=1))
        context = {"weken": bouw_agenda(db, vandaag, dagen), "geweest": geweest, "laatste_telling": telling,
                   "dagen": dagen, "dagen_keuzes": DAGEN_KEUZES}
        if heeft_sectie_toegang(session.get("gebruiker_rol"), session.get("gebruiker_secties"), "voorraad"):
            from routes.prognose import alle_evenementen, bekende_groepen, verkoop_context

            context.update(
                verkoop=verkoop_context(db),
                # Wat vóór de dagen hierboven ligt (de acht weken ervoor), om een verkeerde dag nog recht te zetten.
                eerdere_evenementen=[e for e in alle_evenementen(db) if e["datum"] < eerste],
                evenement_groepen=bekende_groepen(db),
                teams=agenda_teams(db),
                overig_team=OVERIG_TEAM,
                teamagenda=_teamagenda(db),
            )
        return render_template("agenda.html", **context)

    @app.route("/agenda/dag", methods=["POST"])
    def agenda_dag():
        """Eén dag dicht zetten (er is niets verkocht, ook niet bij een evenement) of toch open (er is wel verkocht), zie
        activiteiten.zet_dag."""
        try:
            dag = date.fromisoformat((request.form.get("datum") or "").strip())
        except ValueError:
            flash("Kies een geldige datum.", "error")
            return redirect(terug_url(url_for("agenda")))
        open_ = request.form.get("status") == "open"
        db = get_db()
        zet_dag(db, dag, open_)
        db.commit()
        wanneer = f"{_WEEKDAG[dag.weekday()].capitalize()} {dag.day}-{dag.month}-{dag.year}"
        flash(
            f"{wanneer} staat open: daar is verkocht." if open_ else
            f"{wanneer} staat dicht: daar is niets verkocht, ook niet als er een evenement op staat.",
            "success",
        )
        return redirect(terug_url(url_for("agenda") + f"#dag-{dag.isoformat()}"))

    @app.route("/agenda/omzet")
    def agenda_omzet():
        """De verwachte omzet per dag voor de agenda, apart opgehaald (het voorspelmodel rekent soms enkele seconden).
        Geeft een verborgen element met {datum: omzet}; de pagina zet de bedragen bij de dagen."""
        dagen = kies_dagen(request.args.get("dagen"))
        omzet = {}
        try:
            prognose = maak_prognose(get_db(), dagen=min(dagen, 28))
            if prognose["beschikbaar"]:
                omzet = {d["datum"].isoformat(): round(d["omzet"]) for d in prognose["dagen_overzicht"] if d["open"]}
        except Exception as fout:  # de agenda mag hier nooit door stukgaan
            print(f"[agenda] prognose mislukt: {fout}")
        return f'<span hidden id="agenda-omzet" data-omzet="{json.dumps(omzet).replace(chr(34), "&quot;")}"></span>'
