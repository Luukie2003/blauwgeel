"""Start > Agenda: wat er in de kantine gebeurt, en sinds 2.31.0 ook waar je het allemaal instelt (zie activiteiten.py). Sinds
2.34.0 een kalender per maand en alle evenementen met voor wie het was (evenementen.py), en sinds 2.36.0 bij elke dag wat jij
ervan in je eigen agenda wilt (wedstrijd_agenda.py).

De formulieren voor een nieuw evenement, uitzonderingen, de vaste verkoopdagen en thuiswedstrijden gebruiken de bestaande
routes (routes/prognose.py, routes/dashboard.py) en komen met terug=agenda hier terug, bij de dag waar je was."""

import json
from datetime import date, datetime, timedelta

from flask import flash, jsonify, redirect, render_template, request, session, url_for

import agenda_doen
import evenementen
import feesten
import taakstatus
import wedstrijd_agenda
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
    wanneer,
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
VRAAG_DAGEN = 56  # zo lang vraagt de agenda nog voor wie een evenement was, en hoeveel mensen er waren
DAARNA = 3  # zo veel evenementen staan er bovenaan onder 'Daarna'


def teamagenda_stand(db):
    """Hoe het met de teamagenda's van voetbal.nl gaat: {aantal, tekst, ok}. Ook voor Agenda koppelen."""
    aantal = db.execute("SELECT COUNT(*) FROM agenda_feeds").fetchone()[0]
    try:
        taak = next((t for t in taakstatus.overzicht(db) if t["sleutel"] == "agenda"), None)
    except Exception:  # tabel bestaat nog niet (een lege database)
        taak = None
    if taak is None:
        return {"aantal": aantal, "tekst": None, "ok": True}
    tekst = f"laatst bijgewerkt {taakstatus.leesbaar(taak['laatst_gelukt'])}" if taak["laatst_gelukt"] else None
    return {"aantal": aantal, "tekst": tekst, "ok": taak["stand"] in ("ok", "wacht"), "melding": taak["melding"]}


def _kalender(db, vandaag, doen):
    """De maand die je bekijkt (?maand=2027-01, of ?dag=2027-01-16 voor een dag), met de dag die openstaat."""
    gekozen = lees_dag(request.args.get("dag"))
    maand = kies_maand(request.args.get("maand"), gekozen, vandaag)
    blad = bouw_maand(db, vandaag, maand, doen)
    return {"blad": blad, "seizoen": seizoensbalk(db, maand, vandaag),
            "gekozen_dag": begin_dag(blad, gekozen, vandaag).isoformat(), "vandaag": vandaag.isoformat()}


def _volgende_thuis(db, vandaag):
    """De eerstvolgende dag met een thuiswedstrijd die doorgaat, voor bovenaan: {"iso", "wanneer", "wedstrijden", "bardienst"}
    (die van jezelf, of None). None als er geen gepland is."""
    iso = db.execute(
        "SELECT MIN(datum) FROM wedstrijden WHERE thuis = 1 AND afgelast = 0 AND datum >= ?", (vandaag.isoformat(),)
    ).fetchone()[0]
    if iso is None:
        return None
    dag = date.fromisoformat(iso)
    mijn = wedstrijd_agenda.mijn_dagen(db, session["gebruiker_id"], dag, dag)[iso]
    return {"iso": iso, "wanneer": wanneer(dag, vandaag), "wedstrijden": [w for w in mijn["thuis"] if not w["afgelast"]],
            "bardienst": mijn["bardienst"]}


def _volgend_evenement(db, vandaag, beheerder):
    """Het eerstvolgende feest (een druk evenement) voor bovenaan, met voor een beheerder hoe ver het is, en wat er daarna komt.
    None als er niets gepland is."""
    feestjes = feesten.komend(db, vandaag)
    if not feestjes:
        return None
    eerste, *rest = feestjes
    klaargezet = feesten.is_klaargezet(db, eerste)
    return {
        **evenementen.beschrijf(eerste, klaargezet), "wanneer": wanneer(feesten.datum_van(eerste), vandaag),
        "voor": evenementen.voor_tekst(eerste["groep"]), "tijd": evenementen.tijd_tekst(eerste),
        "onderdelen": feesten.onderdelen(db, eerste) if beheerder and klaargezet else [],
        "daarna": rest[:DAARNA],
    }


def _zet_mijn(db, dagen):
    """Zet bij elke dag de wedstrijden, thuis en uit, en de evenementen met wat jij ervan in je eigen agenda wilt ('mijn', zie
    wedstrijd_agenda.mijn_dagen), of None als er die dag niets is."""
    mijn = wedstrijd_agenda.mijn_dagen(db, session["gebruiker_id"], min(d["dag"] for d in dagen), max(d["dag"] for d in dagen))
    for d in dagen:
        d["mijn"] = mijn.get(d["datum"])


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
        beheerder = session.get("gebruiker_rol") == "beheerder"
        voorraad = heeft_sectie_toegang(session.get("gebruiker_rol"), session.get("gebruiker_secties"), "voorraad")
        doen = agenda_doen.te_doen(db, session.get("gebruiker_id"), beheerder, voorraad)
        context = {**_kalender(db, vandaag, doen), "dagen": dagen, "dagen_keuzes": DAGEN_KEUZES,
                   "gekoppeld": wedstrijd_agenda.is_gekoppeld(db, session["gebruiker_id"])}
        kalenderdagen = [d for w in context["blad"]["weken"] for d in w["dagen"]]
        if request.args.get("deel") == "maand":  # bladeren op de kalender (static/agenda.js)
            _zet_mijn(db, kalenderdagen)
            return render_template("_agenda_deel.html", **context)
        telling = laatste_telling(db)
        geweest = []
        if telling is not None:
            eerste = min(vandaag, max(eerste_dag_na(telling), vandaag - timedelta(days=GEWEEST_MAX_DAGEN)))
            geweest = bouw_agenda(db, vandaag, van=eerste, tot=vandaag - timedelta(days=1))
        weken = bouw_agenda(db, vandaag, dagen, doen=doen)
        in_lijsten = [d for w in geweest + weken for d in w["dagen"]]
        _zet_mijn(db, kalenderdagen + in_lijsten)
        op_kalender = {d["datum"] for d in kalenderdagen}
        context.update(
            volgende_thuis=_volgende_thuis(db, vandaag), volgend_evenement=_volgend_evenement(db, vandaag, beheerder),
            weken=weken, geweest=geweest, laatste_telling=telling,
            # Dagen uit de lijsten die niet op dit kalenderblad staan: ook die klik je aan voor het paneel ernaast.
            andere_dagen=[d for d in in_lijsten if d["datum"] not in op_kalender],
        )
        if voorraad:
            from routes.prognose import verkoop_context

            alles = evenementen.lijst(db, vandaag)
            grens = (vandaag - timedelta(days=VRAAG_DAGEN)).isoformat()
            verkoop = verkoop_context(db)
            for o in verkoop["onbeslist"]:  # met de namen zoals ze verder op de Agenda staan
                die_dag = wedstrijd_agenda.wedstrijden_met_keuze(db, session["gebruiker_id"], o["datum"], o["datum"])
                o["namen"] = wedstrijd_agenda.namen_samen([w for w in die_dag if w["thuis"] and not w["afgelast"]])
            context.update(
                verkoop=verkoop,
                evenementen=alles,
                vragen=[
                    (vraag, e) for e in alles["geweest"] if e["datum"] >= grens for vraag, open_ in (
                        ("wie", not e["groep"]), ("mensen", e["soort"] == "druk" and e["personen"] is None)) if open_
                ],
                stand=evenementen.per_naam(db, vandaag),
                types=evenementen.TYPES,
                raad_volgorde=evenementen.RAAD_VOLGORDE,
                teams=agenda_teams(db),
                overig_team=OVERIG_TEAM,
                teamagenda=teamagenda_stand(db),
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
        mag_tv = heeft_sectie_toegang(session.get("gebruiker_rol"), session.get("gebruiker_secties"), "kantine_tv")
        velden, fout = evenementen.uit_formulier(db, request.form, vandaag, bestaand, mag_tv)
        if fout:
            flash(fout, "error")
            return redirect(terug_url(url_for("agenda"), dag=feesten.datum_van(bestaand)))
        dag = date.fromisoformat(velden["datum"])
        diensten = len(feesten.bardiensten_van(db, bestaand)) if velden["datum"] != bestaand["datum"] else 0
        evenementen.wijzig(db, bestaand, velden, vandaag)
        flash(f"{velden['naam']} is opgeslagen.", "success")
        if velden["op_tv"] != bestaand["op_tv"]:
            flash(*evenementen.tv_bericht(db, evenement_id, datetime.now()))
        if diensten:
            oud = feesten.datum_van(bestaand)
            flash(f"De bardienst van {oud.day}-{oud.month} staat nog op die dag. Zet hem zo nodig over bij Kantine-tv, Bardienst.", "warning")
        return redirect(terug_url(url_for("agenda") + f"#dag-{dag.isoformat()}", dag=dag))

    @app.route("/agenda/evenement/<int:evenement_id>/tv", methods=["POST"])
    def agenda_evenement_tv(evenement_id):
        """Het affiche op de kantine-tv zetten, of eraf halen: het vinkje bovenaan de agenda en op de pagina van een feest. Voor
        wie over de tv gaat."""
        db = get_db()
        if feesten.vind(db, evenement_id) is None:
            flash("Dat evenement staat er niet (meer).", "error")
            return redirect(url_for("agenda"))
        db.execute("UPDATE evenementen SET op_tv = ? WHERE id = ?", (1 if request.form.get("op_tv") else 0, evenement_id))
        db.commit()
        flash(*evenementen.tv_bericht(db, evenement_id, datetime.now()))
        return redirect(terug_url(url_for("feest_detail", evenement_id=evenement_id, _anchor="affiche")))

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

    @app.route("/agenda/evenement/<int:evenement_id>/mensen", methods=["POST"])
    def agenda_evenement_mensen(evenement_id):
        """Alleen invullen hoeveel mensen er waren, of (onbekend=1) dat niemand het meer weet: dan vraagt de agenda er niet meer
        naar. De prognose leert ermee wat er per persoon verkocht wordt, zie voorspelling.basis.grootte_gewicht."""
        db = get_db()
        bestaand = feesten.vind(db, evenement_id)
        weet_niet = request.form.get("onbekend") == "1"
        personen = evenementen.WEET_NIET if weet_niet else evenementen.lees_personen(request.form.get("personen"))
        if bestaand is None or personen is None:
            tekst = "Dat evenement staat er niet (meer)." if bestaand is None else "Vul een aantal in, bijvoorbeeld 80."
            if is_ajax_verzoek():
                return jsonify({"ok": False, "melding": tekst})
            flash(tekst, "error")
            return redirect(terug_url(url_for("agenda")))
        db.execute("UPDATE evenementen SET personen = ? WHERE id = ?", (personen, evenement_id))
        db.commit()
        tekst = (f"{bestaand['naam']}: niet bekend hoeveel mensen er waren." if weet_niet else
                 f"{bestaand['naam']}: ongeveer {personen} {'persoon' if personen == 1 else 'mensen'}.")
        if is_ajax_verzoek():
            return jsonify({"ok": True, "melding": tekst, "personen": personen})
        flash(tekst, "success")
        return redirect(terug_url(url_for("agenda"), dag=feesten.datum_van(bestaand)))

    @app.route("/agenda/hulp/dag")
    def agenda_hulp_dag():
        """Bij het invullen (data-hulp in static/gedeeld.js): wat er op de gekozen dag al is."""
        dag = lees_dag(request.args.get("datum"))
        al = evenementen.die_dag(get_db(), dag.isoformat(), request.args.get("behalve", type=int)) if dag else None
        return render_template("_agenda_hulp.html", die_dag=al)

    @app.route("/agenda/hulp/vorige-keer")
    def agenda_hulp_vorige():
        """Bij het invullen: hoe het de vorige keer ging, met hoeveel mensen en wat er verkocht is. Het evenement dat het meest
        lijkt op wat er is ingevuld, of (evenement=) dat ene."""
        db = get_db()
        vandaag, dag = vandaag_amsterdam(), lees_dag(request.args.get("datum"))
        groep = evenementen.schoon_groep(db, evenementen.gekozen_groep(request.args))
        if request.args.get("evenement"):
            vorige = feesten.vind(db, request.args.get("evenement", type=int))
        else:
            vorige = evenementen.vorige_keer(
                db, min(vandaag, dag or vandaag).isoformat(), request.args.get("naam"), groep,
                "rustig" if request.args.get("soort") == "rustig" else "druk", request.args.get("type"),
                request.args.get("behalve", type=int))
        return render_template(
            "_agenda_hulp.html", vorige=evenementen.hoe_het_ging(db, vorige) if vorige else None, vandaag=vandaag.isoformat(),
            voor=evenementen.voor_tekst(groep) if vorige and groep and (vorige["groep"] or "").lower() == groep.lower() else "")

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
