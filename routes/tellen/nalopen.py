"""Vóór het tellen: de dagen sinds de laatste telling nalopen (2.31.0).

De prognose leert uit elke telling hoeveel er per soort dag verkocht wordt (een trainingsavond, een thuiswedstrijd, een
feest). Klopt de agenda niet -- was de kantine een dag toch dicht, of was er een feest dat er niet op stond -- dan leert
ze het verkeerde. Daarom vraagt het tellen eerst: op welke dagen is er sinds de vorige telling verkocht? Wat er volgens de
agenda open was, staat aangevinkt; uitvinken zet die dag dicht (zie activiteiten.zet_dag), en een dag met verkoop die
er niet bij staat (het feestje van UC in de winterstop) zet je erbij als evenement. Daarna vraagt het een paar uur niet
meer (zie activiteiten.moet_nalopen). Hetzelfde staat in de app, zie routes/app_api_meer.py (api_app_tellen_dagen)."""

from datetime import date, datetime, timedelta

from flask import flash, redirect, render_template, request, session, url_for

from activiteiten import markeer_nagelopen, moet_nalopen, zet_dag
from database import get_db
from helpers.tijd import now_str
from voorspelling import _WEEKDAG, dagen_sinds_laatste_telling

NALOPEN_OPMERKING = "Bij het tellen nagelopen"
VERDER = {"lopen": "tellen_lopen_starten", "tellen": "tellen"}
NET_GETELD_UREN = 12  # zo kort na een telling is er nog niets na te lopen


def nalopen_nodig(db):
    """De dagen om na te lopen (zie voorspelling.dagen_sinds_laatste_telling), of None als dat niet hoeft: er is nog
    nooit geteld, het is net al gedaan, of er is net (minder dan twaalf uur geleden) geteld. Ook zonder open dagen vraagt
    het wel: dan kan er nog een feest in de winterstop zijn geweest."""
    if not moet_nalopen(db):
        return None
    gegevens = dagen_sinds_laatste_telling(db)
    if not gegevens or not gegevens["keuzedagen"] or datetime.now() - gegevens["telling"] < timedelta(hours=NET_GETELD_UREN):
        return None
    return gegevens


def sla_nalopen_op(db, formulier, gebruiker_naam):
    """Wat er bij het nalopen is aangevinkt (formulier: request.form, of de velden uit de app): per dag of er verkocht is
    ('dag' de getoonde dagen, 'open_<datum>' = '1' bij een vinkje) en eventueel een dag met verkoop erbij (nieuw_datum,
    nieuw_naam, nieuw_groep, nieuw_soort). Alleen dagen uit de periode tellen. Geeft (aantal dagen open of dicht gezet,
    het nieuwe evenement als tekst of None). Committen doet de aanroeper."""
    from routes.prognose import groep_voor  # hier, net als in routes/feesten.py: routes.prognose is een grote module

    gegevens = dagen_sinds_laatste_telling(db)
    if gegevens is None:
        markeer_nagelopen(db)
        return 0, None
    huidig = {d["iso"]: d["open"] for d in gegevens["dagen"]}
    gewijzigd = 0
    for iso in dict.fromkeys(formulier.getlist("dag")):
        if iso not in huidig:
            continue
        open_ = formulier.get(f"open_{iso}") == "1"
        if open_ != huidig[iso]:
            zet_dag(db, date.fromisoformat(iso), open_, NALOPEN_OPMERKING)
            gewijzigd += 1
    nieuw = None
    naam = " ".join((formulier.get("nieuw_naam") or "").split())[:80]
    iso = (formulier.get("nieuw_datum") or "").strip()
    if naam and iso in {k["iso"] for k in gegevens["keuzedagen"]}:
        soort = "rustig" if formulier.get("nieuw_soort") == "rustig" else "druk"
        groep = groep_voor(db, naam, formulier.get("nieuw_groep"))
        db.execute(
            "INSERT INTO evenementen (datum, naam, soort, groep, aangemaakt_door, aangemaakt_op) VALUES (?, ?, ?, ?, ?, ?)",
            (iso, naam, soort, groep, gebruiker_naam, now_str()),
        )
        db.execute("DELETE FROM verkoop_uitzonderingen WHERE datum = ? AND open = 0 AND bevestigd = 1", (iso,))
        dag = date.fromisoformat(iso)
        nieuw = f"{naam} op {_WEEKDAG[dag.weekday()]} {dag.day}-{dag.month}"
    markeer_nagelopen(db)
    return gewijzigd, nieuw


def nalopen_melding(gewijzigd, nieuw):
    """De melding na het nalopen, op de site en in de app."""
    delen = []
    if gewijzigd:
        delen.append(f"{gewijzigd} dag{'en' if gewijzigd > 1 else ''} aangepast")
    if nieuw:
        delen.append(f"{nieuw} staat erbij")
    if not delen:
        return "Dagen nagelopen, alles klopte."
    return "Dagen nagelopen: " + " en ".join(delen) + ". De prognose leert van de juiste dagen."


def register_routes(app):
    @app.route("/tellen/dagen", methods=["GET", "POST"])
    def tellen_dagen():
        """De stap vóór de looplijst (en de kaart bovenaan Voorraad tellen): op welke dagen is er sinds de vorige telling
        verkocht? ?verder= zegt waar je daarna heen gaat: de looplijst (lopen) of Voorraad tellen."""
        db = get_db()
        verder = request.values.get("verder") if request.values.get("verder") in VERDER else "tellen"
        if request.method == "POST":
            gewijzigd, nieuw = sla_nalopen_op(db, request.form, session.get("gebruiker_naam"))
            db.commit()
            flash(nalopen_melding(gewijzigd, nieuw), "success")
            return redirect(url_for(VERDER[verder]))
        gegevens = dagen_sinds_laatste_telling(db)
        if not gegevens or not gegevens["keuzedagen"]:
            if verder == "lopen":  # niets na te lopen: meteen door, en de looplijst vraagt het niet nog eens
                markeer_nagelopen(db)
                db.commit()
            return redirect(url_for(VERDER[verder]))
        from routes.prognose import bekende_groepen

        return render_template("tellen_dagen.html", nalopen=gegevens, verder=verder, evenement_groepen=bekende_groepen(db))
