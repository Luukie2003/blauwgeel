"""Start > Agenda: wat er in de kantine gebeurt, en sinds 2.31.0 ook waar je het allemaal instelt (zie activiteiten.py). Sinds
2.34.0 een kalender per maand met het eerstvolgende feest erboven, en alle evenementen met voor wie het was (evenementen.py).

De formulieren voor een nieuw evenement, uitzonderingen, de vaste verkoopdagen en thuiswedstrijden gebruiken de bestaande
routes (routes/prognose.py, routes/dashboard.py) en komen met terug=agenda hier terug, bij de dag waar je was."""

import json
from datetime import date, timedelta

from flask import flash, jsonify, redirect, render_template, request, session, url_for

import evenementen
import feesten
import taakstatus
from activiteiten import (
    DAGEN_KEUZES,
    begin_dag,
    bouw_agenda,
    bouw_maand,
    eerste_dag_na,
    kies_dagen,
    kies_maand,
    laatste_telling,
    lees_dag,
    seizoensbalk,
    zet_dag,
)
from database import get_db
from helpers.tijd import vandaag_amsterdam
from helpers.toegang import heeft_sectie_toegang
from helpers.web import is_ajax_verzoek, terug_url
from helpers.wedstrijden import OVERIG_TEAM, agenda_teams
from voorspelling import _WEEKDAG, maak_prognose, verdeling

GEWEEST_MAX_DAGEN = 42  # zo ver terug laat de agenda de dagen sinds de laatste telling hooguit zien
VERWACHT_DAGEN = 28  # zo ver vooruit staat de verwachte omzet op de kalender
VRAAG_DAGEN = 56  # zo lang vraagt de agenda nog voor wie een evenement was
DAARNA = 3  # zo veel feesten staan er op het affiche onder 'Daarna'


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


def _kalender(db, vandaag):
    """De maand die je bekijkt (?maand=2027-01, of ?dag=2027-01-16 voor een dag), met de dag die openstaat."""
    gekozen = lees_dag(request.args.get("dag"))
    maand = kies_maand(request.args.get("maand"), gekozen, vandaag)
    blad = bouw_maand(db, vandaag, maand)
    return {"blad": blad, "seizoen": seizoensbalk(db, maand, vandaag),
            "gekozen_dag": begin_dag(blad, gekozen, vandaag).isoformat(), "vandaag": vandaag.isoformat()}


def _affiche(db, vandaag, beheerder):
    """Het eerstvolgende feest (een druk evenement) voor het affiche bovenaan, met voor een beheerder hoe ver het is, en wat er
    daarna komt. None als er niets gepland is."""
    feestjes = feesten.komend(db, vandaag)
    if not feestjes:
        return None
    eerste, *rest = feestjes
    klaargezet = feesten.is_klaargezet(db, eerste)
    dag = feesten.datum_van(eerste)
    return {
        **evenementen.beschrijf(eerste, klaargezet), "dagen": (dag - vandaag).days,
        "voor": evenementen.voor_tekst(eerste["groep"]), "tijd": evenementen.tijd_tekst(eerste),
        "onderdelen": feesten.onderdelen(db, eerste) if beheerder and klaargezet else [],
        "daarna": rest[:DAARNA],
    }


def register_routes(app):
    @app.template_global()
    def voor_wie_keuzes():
        """De namen voor de keuzelijst 'Voor wie' (templates/_voor_wie.html), op elke pagina waar je een evenement invult."""
        return evenementen.voor_wie_keuzes(get_db())

    app.jinja_env.filters["voor_wie"] = evenementen.voor_tekst

    @app.route("/agenda")
    def agenda():
        db = get_db()
        vandaag = vandaag_amsterdam()
        dagen = kies_dagen(request.args.get("dagen"))
        context = {**_kalender(db, vandaag), "dagen": dagen, "dagen_keuzes": DAGEN_KEUZES}
        if request.args.get("deel") == "maand":  # bladeren op de kalender (static/agenda.js)
            return render_template("_agenda_deel.html", **context)
        telling = laatste_telling(db)
        geweest = []
        if telling is not None:
            eerste = min(vandaag, max(eerste_dag_na(telling), vandaag - timedelta(days=GEWEEST_MAX_DAGEN)))
            geweest = bouw_agenda(db, vandaag, van=eerste, tot=vandaag - timedelta(days=1))
        weken = bouw_agenda(db, vandaag, dagen)
        op_kalender = {d["datum"] for w in context["blad"]["weken"] for d in w["dagen"]}
        context.update(
            affiche=_affiche(db, vandaag, session.get("gebruiker_rol") == "beheerder"),
            weken=weken, geweest=geweest, laatste_telling=telling,
            # Dagen uit de lijsten die niet op dit kalenderblad staan: ook die klik je aan voor het paneel ernaast.
            andere_dagen=[d for w in geweest + weken for d in w["dagen"] if d["datum"] not in op_kalender],
        )
        if heeft_sectie_toegang(session.get("gebruiker_rol"), session.get("gebruiker_secties"), "voorraad"):
            from routes.prognose import verkoop_context

            alles = evenementen.lijst(db, vandaag)
            grens = (vandaag - timedelta(days=VRAAG_DAGEN)).isoformat()
            context.update(
                verkoop=verkoop_context(db),
                evenementen=alles,
                zonder_naam=[e for e in alles["geweest"] if not e["groep"] and e["datum"] >= grens],
                stand=evenementen.per_naam(db, vandaag),
                types=evenementen.TYPES,
                raad_volgorde=evenementen.RAAD_VOLGORDE,
                teams=agenda_teams(db),
                overig_team=OVERIG_TEAM,
                teamagenda=_teamagenda(db),
            )
        return render_template("agenda.html", **context)

    @app.route("/agenda/dag", methods=["POST"])
    def agenda_dag():
        """Eén dag dicht zetten (er is niets verkocht, ook niet bij een evenement) of toch open (er is wel verkocht), zie
        activiteiten.zet_dag."""
        dag = lees_dag(request.form.get("datum"))
        if dag is None:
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

    @app.route("/agenda/evenement/<int:evenement_id>", methods=["POST"])
    def agenda_evenement_wijzigen(evenement_id):
        """Een evenement veranderen: naam, dag, voor wie, wat voor iets, tijden, hoeveel mensen en hoe druk. Staat er al iets
        klaar bij Feesten (dia's, taken), dan schuift dat mee en kan alleen een beheerder het."""
        db = get_db()
        bestaand = feesten.vind(db, evenement_id)
        if bestaand is None:
            flash("Dat evenement staat er niet (meer).", "error")
            return redirect(terug_url(url_for("agenda")))
        if session.get("gebruiker_rol") != "beheerder" and feesten.is_klaargezet(db, bestaand):
            flash(f"{bestaand['naam']} staat klaar bij Start, Feesten. Een beheerder kan het wijzigen.", "error")
            return redirect(terug_url(url_for("agenda"), dag=feesten.datum_van(bestaand)))
        vandaag = vandaag_amsterdam()
        velden, fout = evenementen.uit_formulier(db, request.form, vandaag, bestaand)
        if fout:
            flash(fout, "error")
            return redirect(terug_url(url_for("agenda"), dag=feesten.datum_van(bestaand)))
        dag = date.fromisoformat(velden["datum"])
        diensten = len(feesten.bardiensten_van(db, bestaand)) if velden["datum"] != bestaand["datum"] else 0
        evenementen.wijzig(db, bestaand, velden, vandaag)
        flash(f"{velden['naam']} is opgeslagen.", "success")
        if diensten:
            oud = feesten.datum_van(bestaand)
            flash(f"De bardienst van {oud.day}-{oud.month} staat nog op die dag. Zet hem zo nodig over bij Kantine-tv, Bardienst.", "warning")
        return redirect(terug_url(url_for("agenda") + f"#dag-{dag.isoformat()}", dag=dag))

    @app.route("/agenda/evenement/<int:evenement_id>/voor-wie", methods=["POST"])
    def agenda_evenement_voor_wie(evenement_id):
        """Alleen 'voor wie' invullen, meteen bij het kiezen (ook achteraf, en ook bij een feest dat klaarstaat)."""
        db = get_db()
        bestaand = feesten.vind(db, evenement_id)
        groep = evenementen.schoon_groep(db, evenementen.gekozen_groep(request.form))
        if bestaand is None or groep is None:
            tekst = "Dat evenement staat er niet (meer)." if bestaand is None else "Kies voor wie het was, of typ een nieuwe naam."
            if is_ajax_verzoek():
                return jsonify({"ok": False, "melding": tekst})
            flash(tekst, "error")
            return redirect(terug_url(url_for("agenda")))
        db.execute("UPDATE evenementen SET groep = ? WHERE id = ?", (groep, evenement_id))
        db.commit()
        tekst = f"{bestaand['naam']} {'was' if bestaand['datum'] < vandaag_amsterdam().isoformat() else 'is'} {evenementen.voor_tekst(groep)}."
        if is_ajax_verzoek():
            return jsonify({"ok": True, "melding": tekst, "naam": groep, "tekst": evenementen.voor_tekst(groep)})
        flash(tekst, "success")
        return redirect(terug_url(url_for("agenda"), dag=feesten.datum_van(bestaand)))

    @app.route("/agenda/naam", methods=["POST"])
    def agenda_naam_wijzigen():
        """Een naam uit 'Voor wie' anders schrijven, bij alle evenementen tegelijk; bestaat de nieuwe naam al, dan worden ze één."""
        db = get_db()
        oud = (request.form.get("oud") or "").strip()
        naam, aantal, samen = evenementen.hernoem(db, oud, request.form.get("nieuw"))
        db.commit()
        if not aantal:
            flash("Vul een nieuwe naam in." if not naam else "Die naam staat er niet (meer).", "error")
        elif samen:
            flash(f"{oud} en {naam} zijn nu samen {naam}.", "success")
        else:
            flash(f"{oud} heet nu {naam}, bij {aantal} {'evenement' if aantal == 1 else 'evenementen'}.", "success")
        return redirect(terug_url(url_for("agenda") + "#voor-wie"))

    @app.route("/agenda/omzet")
    def agenda_omzet():
        """De bedragen voor de agenda, apart opgehaald (het voorspelmodel rekent soms enkele seconden). Geeft een verborgen
        element met de verwachte omzet per dag (data-omzet), wat er ongeveer verkocht is op de dagen die geweest zijn
        (data-geweest) en per evenement (data-evenementen); static/agenda.js zet ze op hun plek."""
        db = get_db()
        verwacht, geweest, per_evenement = {}, {}, {}
        try:
            prognose = maak_prognose(db, dagen=VERWACHT_DAGEN)
            if prognose["beschikbaar"]:
                verwacht = {d["datum"].isoformat(): round(d["omzet"]) for d in prognose["dagen_overzicht"] if d["open"]}
            data = verdeling(db)
            if data is not None:
                geweest = {dag.isoformat(): round(bedrag) for dag, bedrag in data["omzet"].items() if bedrag >= 1}
                rijen = db.execute("SELECT id, datum, begin_tijd, eind_tijd FROM evenementen").fetchall()
                per_evenement = {nummer: round(bedrag) for nummer, bedrag in feesten.omzetten(db, rijen).items()}
        except Exception as fout:  # de agenda mag hier nooit door stukgaan
            print(f"[agenda] omzet mislukt: {fout}")
        velden = " ".join(
            f'data-{naam}="{json.dumps(bedragen).replace(chr(34), "&quot;")}"'
            for naam, bedragen in (("omzet", verwacht), ("geweest", geweest), ("evenementen", per_evenement))
        )
        return f'<span hidden id="agenda-omzet" {velden}></span>'
