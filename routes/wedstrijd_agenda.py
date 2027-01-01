"""Je eigen agenda met wedstrijden, bardiensten en evenementen (2.36.0, zie wedstrijd_agenda.py): de pagina Agenda koppelen, de
vinkjes per dag en per evenement (daar en op de Agenda), en het iCalendar-bestand dat je agenda-app met je eigen link ophaalt.
Dat laatste kan zonder inloggen (OPEN_ENDPOINTS): het token in de link is de sleutel. De rest is voor iedereen die is ingelogd,
en altijd alleen voor zichzelf.

Een vinkje wordt meteen bewaard (static/mijn_agenda.js): het antwoord is dan een stukje pagina met alles wat erdoor verandert
(templates/_mijn_agenda_antwoord.html). Zonder JavaScript is het een gewoon formulier dat terugkomt waar je was."""

from datetime import timedelta

from flask import Response, abort, flash, redirect, render_template, request, session, url_for

import wedstrijd_agenda
from activiteiten import kies_dagen, lees_dag
from database import get_db
from helpers.tijd import _MAANDEN_KORT, vandaag_amsterdam
from helpers.web import externe_url, is_ajax_verzoek, terug_url
from routes.activiteiten import teamagenda_stand
from wedstrijd_agenda import ALLE_TEAMS

VOORUIT_DAGEN = 56  # zo ver vooruit staan de dagen op Agenda koppelen; de rest met één klik
VOORBEELD = 6  # zo veel afspraken staan er bij "Zo staat het in je agenda"
EVENEMENTEN = "evenementen"  # het vinkje voor alle evenementen, tussen die van de teams ('thuis|<team>')


def _toestel():
    """Waar je op kijkt ('iphone', 'mac', 'google' of 'windows'), zodat de goede uitleg openstaat. Een Android-telefoon is
    'google': daar gaat het via Google Agenda."""
    browser = request.user_agent.string
    for stuk, toestel in (("Android", "google"), ("iPhone", "iphone"), ("iPad", "iphone"), ("Macintosh", "mac"), ("Windows", "windows")):
        if stuk in browser:
            return toestel
    return ""


def _volgen(db, gebruiker_id, vandaag):
    """De tabel met teams: [{"team", "naam", "thuis", "uit"}] met bij thuis en uit {"aan", "vast"}. Staat "Alle teams" aan, dan
    staan de losse teams daar vast op aan."""
    gekozen = wedstrijd_agenda.volgt(db, gebruiker_id)
    rijen = []
    for team in [ALLE_TEAMS, *wedstrijd_agenda.teams_om_te_volgen(db, vandaag)]:
        rij = {"team": team, "naam": "Alle teams" if team == ALLE_TEAMS else wedstrijd_agenda.team_naam(team)}
        for waar in ("thuis", "uit"):
            vast = team != ALLE_TEAMS and (ALLE_TEAMS, waar) in gekozen
            rij[waar] = {"aan": vast or (team, waar) in gekozen, "vast": vast}
        rijen.append(rij)
    return rijen


def _tijd(afspraak):
    """Hoe laat een afspraak is, zoals het bij het voorbeeld staat."""
    if afspraak["soort"] == "evenement":
        return afspraak["evenement"]["tijd"] or "hele dag"
    return f"{afspraak['begin']:%H:%M} tot {afspraak['eind']:%H:%M}" if afspraak["begin"] else "aanvang nog niet bekend"


def _voorbeeld(dagen, vandaag):
    """De eerstvolgende afspraken zoals ze in de agenda-app komen, en hoeveel het er samen zijn."""
    alles = wedstrijd_agenda.afspraken(dagen, vandaag)
    eerste = [
        {
            "soort": a["soort"], "titel": wedstrijd_agenda.titel(a), "iso": a["datum"].isoformat(), "nr": a["datum"].day,
            "maand": _MAANDEN_KORT[a["datum"].month - 1], "tijd": _tijd(a),
        }
        for a in alles[:VOORBEELD]
    ]
    return {"afspraken": eerste, "meer": len(alles) - len(eerste)}


def _context(db, alles=False, delen=("volgen", "voorbeeld", "lijst")):
    """Wat de pagina Agenda koppelen (of een deel ervan) laat zien."""
    gebruiker_id, vandaag = session["gebruiker_id"], vandaag_amsterdam()
    dagen = wedstrijd_agenda.mijn_dagen(db, gebruiker_id, vandaag)
    tot = (vandaag + timedelta(days=VOORUIT_DAGEN)).isoformat()
    context = {"vandaag": vandaag.isoformat(), "alles": alles, "delen": delen}
    if "volgen" in delen:
        context["teams"] = _volgen(db, gebruiker_id, vandaag)
        context["volgt_evenementen"] = wedstrijd_agenda.volgt_evenementen(db, gebruiker_id) is not None
    if "voorbeeld" in delen:
        context["voorbeeld"] = _voorbeeld(dagen, vandaag)
    if "lijst" in delen:
        context["lijst"] = [d for iso, d in dagen.items() if alles or iso <= tot]
        context["later"] = len(dagen) - len(context["lijst"])
    return context


def _antwoord(db, melding, mijn=None, evenement=None):
    """Na een vinkje: de wedstrijden van die dag (mijn) of het evenement opnieuw, en op Agenda koppelen ook het voorbeeld."""
    waar = "koppelen" if request.form.get("terug") == "koppelen" else "agenda"
    context = _context(db, delen=("voorbeeld",)) if waar == "koppelen" else {"vandaag": vandaag_amsterdam().isoformat(), "delen": ()}
    return render_template(
        "_mijn_agenda_antwoord.html", **context, melding=melding, waar=waar, dagen=kies_dagen(request.form.get("dagen")),
        gekoppeld=wedstrijd_agenda.is_gekoppeld(db, session["gebruiker_id"]), mijn=mijn, evenement=evenement,
    )


def register_routes(app):
    @app.route("/agenda/koppelen")
    def agenda_koppelen():
        """Kiezen wat er in je eigen agenda komt, en die agenda in je telefoon zetten. De link wordt bij het eerste bezoek
        gemaakt."""
        db, gebruiker_id = get_db(), session["gebruiker_id"]
        token = wedstrijd_agenda.link_token(db, gebruiker_id)
        if token is None:
            token = wedstrijd_agenda.maak_link(db, gebruiker_id)
            db.commit()
        link = externe_url("wedstrijden_agenda_ics", token=token)
        return render_template(
            "agenda_koppelen.html", **_context(db, alles=request.args.get("alles") == "1"), link=link,
            webcal="webcal://" + link.split("://", 1)[1], opgehaald=wedstrijd_agenda.opgehaald_op(db, gebruiker_id),
            gekoppeld=wedstrijd_agenda.is_gekoppeld(db, gebruiker_id), toestel=_toestel(), teamagenda=teamagenda_stand(db),
        )

    @app.route("/agenda/koppelen/volgen", methods=["POST"])
    def agenda_volgen():
        """Alle thuis- of uitwedstrijden van een team (of van alle teams) in je agenda, of niet meer, en net zo alle
        evenementen. Een vinkje is 'thuis|<team>' of EVENEMENTEN; getoond zijn de vinkjes die in het formulier stonden."""
        def lees(veld):
            return {(team, waar) for waar, _, team in (w.partition("|") for w in request.form.getlist(veld)) if waar in ("thuis", "uit")}

        db, gebruiker_id, vandaag = get_db(), session["gebruiker_id"], vandaag_amsterdam()
        bekend = {ALLE_TEAMS, *wedstrijd_agenda.teams_om_te_volgen(db, vandaag)}
        getoond = {(team, waar) for team, waar in lees("getoond") if team in bekend}
        wedstrijd_agenda.zet_volgen(db, gebruiker_id, getoond, lees("volg"), vandaag)
        if EVENEMENTEN in request.form.getlist("getoond"):
            wedstrijd_agenda.zet_volgen_evenementen(db, gebruiker_id, EVENEMENTEN in request.form.getlist("volg"), vandaag)
        db.commit()
        if is_ajax_verzoek():
            return render_template("_mijn_agenda_antwoord.html", **_context(db, alles=request.form.get("alles") == "1"), waar="koppelen",
                                   gekoppeld=True, melding="Opgeslagen. Je agenda is bijgewerkt.")
        flash("Opgeslagen. Je agenda haalt het vanzelf op.", "success")
        return redirect(url_for("agenda_koppelen"))

    @app.route("/agenda/mijn/<datum>", methods=["POST"])
    def agenda_mijn_dag(datum):
        """De vinkjes bij de wedstrijden van één dag: in mijn agenda, ik heb bardienst, of (hele_dag) bardienst bij alle
        thuiswedstrijden van die dag. Zie wedstrijd_agenda.zet_dag."""
        dag = lees_dag(datum)
        if dag is None:
            abort(404)
        db, gebruiker_id = get_db(), session["gebruiker_id"]
        if request.form.get("hele_dag") in ("0", "1"):
            wedstrijd_agenda.zet_hele_dag(db, gebruiker_id, dag, request.form["hele_dag"] == "1")
        else:
            vinkjes = {veld: set(request.form.getlist(veld, type=int)) for veld in ("getoond", "agenda", "bardienst")}
            wedstrijd_agenda.zet_dag(db, gebruiker_id, dag, **vinkjes)
        db.commit()
        mijn = wedstrijd_agenda.mijn_dagen(db, gebruiker_id, dag, dag).get(dag.isoformat())
        melding = _dag_melding(mijn, dag)
        if is_ajax_verzoek():
            return _antwoord(db, melding, mijn=mijn)
        flash(melding, "success")
        return redirect(terug_url(url_for("agenda") + f"#dag-{dag.isoformat()}", dag=dag))

    @app.route("/agenda/mijn/evenement/<int:evenement_id>", methods=["POST"])
    def agenda_mijn_evenement(evenement_id):
        """Het vinkje bij een evenement: wel of niet in mijn agenda."""
        db = get_db()
        evenement = wedstrijd_agenda.zet_evenement(db, session["gebruiker_id"], evenement_id, "agenda" in request.form)
        if evenement is None:
            abort(404)
        db.commit()
        melding = f"{evenement['naam']} staat {'' if evenement['in_agenda'] else 'niet meer '}in je agenda."
        if is_ajax_verzoek():
            return _antwoord(db, melding, evenement=evenement)
        flash(melding, "success")
        dag = lees_dag(evenement["datum"])
        return redirect(terug_url(url_for("agenda") + f"#dag-{dag.isoformat()}", dag=dag))

    @app.route("/agenda/koppelen/link", methods=["POST"])
    def agenda_link_nieuw():
        """Een nieuwe link als de oude is uitgelekt: de oude werkt dan niet meer."""
        db = get_db()
        wedstrijd_agenda.maak_link(db, session["gebruiker_id"])
        db.commit()
        flash("Je hebt een nieuwe link. De oude werkt niet meer: zet de nieuwe in je telefoon en haal de oude agenda daar weg.", "success")
        return redirect(url_for("agenda_koppelen") + "#telefoon")

    @app.route("/wedstrijden/agenda/<token>.ics")
    def wedstrijden_agenda_ics(token):
        """Het iCalendar-bestand bij een link. Een onbekend of vervangen token, of een geblokkeerd account: niet gevonden."""
        db = get_db()
        gebruiker = wedstrijd_agenda.gebruiker_bij_token(db, token)
        if gebruiker is None:
            abort(404)
        inhoud = wedstrijd_agenda.agenda_voor(
            db, gebruiker["id"], vandaag_amsterdam(), pagina_url=externe_url("agenda_koppelen")
        )
        if wedstrijd_agenda.noteer_opgehaald(db, gebruiker["id"]):
            db.commit()
        antwoord = Response(inhoud, mimetype="text/calendar")
        antwoord.headers["Content-Disposition"] = 'inline; filename="blauw-geel.ics"'
        antwoord.headers["Cache-Control"] = "no-cache"
        return antwoord


def _dag_melding(mijn, dag):
    """Welke wedstrijden er na een vinkje van die dag in je agenda staan, in één zin."""
    wanneer = f"{dag.day} {_MAANDEN_KORT[dag.month - 1]}"
    if mijn and mijn["bardienst"]:
        d = mijn["bardienst"]
        return f"Bardienst op {wanneer}" + (f", van {d['begin']:%H:%M} tot {d['eind']:%H:%M}." if d["begin"] else ".")
    aantal = sum(w["in_agenda"] and not w["afgelast"] for w in mijn["thuis"] + mijn["uit"]) if mijn else 0
    if not aantal:
        return f"Op {wanneer} staat er geen wedstrijd meer in je agenda."
    return f"Op {wanneer} {'staat er 1 wedstrijd' if aantal == 1 else f'staan er {aantal} wedstrijden'} in je agenda."
