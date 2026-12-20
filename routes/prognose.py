"""De Prognose-pagina (Bestellen > Prognose): wat wordt er de komende dagen
verkocht, welke producten raken op en wat moet er besteld worden. De
rekenregels staan in voorspelling.py. Hier staat ook het instellen van de
verkoopdagen (standaard woensdag en zaterdag, met uitzonderingen per datum)."""

from datetime import date, timedelta

from flask import flash, redirect, render_template, request, session, url_for

import bestelvoorstel
import feesten
import seizoen_in_cijfers
import sluitperiode
from database import get_db
from helpers import bereken_komende_thuiswedstrijden, now_str
from helpers.tijd import vandaag_amsterdam
from helpers.web import terug_url
from voorspelling import (
    _WEEKDAG,
    berekening_uitleg,
    dag_is_open,
    lees_verkoopdagen,
    lees_wedstrijddagen,
    maak_prognose,
    terugblik,
    vat_terugblik_samen,
    verdeling,
    wedstrijden_op_gesloten_dagen,
)

HORIZONNEN = (3, 7, 14)
MAX_PERIODE_DAGEN = 366  # een uitzondering voor een periode (bijv. de winterstop) is hooguit een jaar
UITZONDERINGEN_TERUG_DAGEN = 56  # zo ver terug staan uitzonderingen nog in het overzicht


def _als_perioden(uitzonderingen):
    """Aaneengesloten dagen met dezelfde uitzondering (open of dicht, dezelfde opmerking) worden één periode, zoals een
    winterstop: [{datum (de eerste dag), tot (de laatste), dagen, open, opmerking, standaard_open}]. Een losse dag blijft
    een losse dag (tot is dan gelijk aan datum)."""
    perioden = []
    for u in uitzonderingen:
        vorige = perioden[-1] if perioden else None
        if (vorige and vorige["tot"] + timedelta(days=1) == u["datum"] and vorige["open"] == u["open"]
                and vorige["opmerking"] == u["opmerking"]):
            vorige["tot"] = u["datum"]
            vorige["dagen"] += 1
        else:
            perioden.append({**u, "tot": u["datum"], "dagen": 1})
    return perioden


def verkoop_context(db):
    """Alles voor het blokje "Verkoopdagen" (sinds 2.31.0 op de agenda, en samengevat op de Prognose-pagina)."""
    weekdagen, uitzonderingen = lees_verkoopdagen(db)
    wedstrijddagen = lees_wedstrijddagen(db) - weekdagen
    grens = (date.today() - timedelta(days=UITZONDERINGEN_TERUG_DAGEN)).isoformat()
    thuis = {r[0] for r in db.execute(
        "SELECT DISTINCT datum FROM wedstrijden WHERE thuis = 1 AND afgelast = 0 AND datum >= ?", (grens,)
    ).fetchall()}
    lijst = _als_perioden([
        {
            "datum": date.fromisoformat(r["datum"]),
            "open": bool(r["open"]),
            "opmerking": r["opmerking"],
            "standaard_open": dag_is_open(date.fromisoformat(r["datum"]), weekdagen, {}, wedstrijddagen, r["datum"] in thuis),
        }
        for r in db.execute(
            "SELECT datum, open, opmerking FROM verkoop_uitzonderingen WHERE datum >= ? ORDER BY datum", (grens,)
        ).fetchall()
    ])
    return {
        "weekdagen": weekdagen,
        "wedstrijddagen": wedstrijddagen,
        "dagnamen": [(i, naam) for i, naam in enumerate(_WEEKDAG)],
        "samenvatting": ", ".join(_WEEKDAG[i] for i in sorted(weekdagen)) + (
            "; " + ", ".join(_WEEKDAG[i] for i in sorted(wedstrijddagen)) + " alleen bij een thuiswedstrijd"
            if wedstrijddagen else ""
        ),
        "uitzonderingen": lijst,
        "onbeslist": wedstrijden_op_gesloten_dagen(db),
    }


def bekende_groepen(db):
    """De groepen die al eens bij een evenement zijn ingevuld (bijv. 'UC'), op naam."""
    return [r[0] for r in db.execute(
        "SELECT DISTINCT groep FROM evenementen WHERE groep IS NOT NULL AND groep != '' ORDER BY groep COLLATE NOCASE"
    ).fetchall()]


def groep_voor(db, naam, ingevuld):
    """De groep van een nieuw evenement: wat is ingevuld, of anders een bekende groep waarmee de naam begint
    ('UC Activiteit' -> 'UC'). Een bekende groep krijgt altijd dezelfde schrijfwijze als eerder."""
    bekend = bekende_groepen(db)
    groep = " ".join((ingevuld or "").split())[:40]
    if groep:
        return next((g for g in bekend if g.lower() == groep.lower()), groep)
    woorden = naam.lower().split()
    for g in sorted(bekend, key=len, reverse=True):  # de langste eerst: 'UC JO17' wint van 'UC'
        if woorden[: len(g.split())] == g.lower().split():
            return g
    return None


def alle_evenementen(db):
    """De evenementen vanaf acht weken geleden: [{id, datum (date), naam, soort, groep, geweest, feest (er is al iets voor
    klaargezet bij Start > Feesten)}]."""
    grens = (date.today() - timedelta(days=UITZONDERINGEN_TERUG_DAGEN)).isoformat()
    return [
        {"id": r["id"], "datum": date.fromisoformat(r["datum"]), "naam": r["naam"], "soort": r["soort"] or "druk",
         "groep": r["groep"], "geweest": r["datum"] < date.today().isoformat(), "feest": feesten.is_klaargezet(db, r)}
        for r in db.execute("SELECT * FROM evenementen WHERE datum >= ? ORDER BY datum, id", (grens,)).fetchall()
    ]


def register_routes(app):
    def _horizon():
        dagen = request.args.get("dagen", 7, type=int)
        return dagen if dagen in HORIZONNEN else 7

    @app.route("/prognose")
    def prognose_pagina():
        """De pagina zelf: de instellingen en de thuiswedstrijden staan meteen klaar. De prognose komt uit het
        voorspelmodel en dat rekent op de server soms enkele seconden, dus die haalt de pagina na het laden apart op
        (zie prognose_resultaat)."""
        db = get_db()
        verkoop = verkoop_context(db)
        vandaag = vandaag_amsterdam()
        return render_template(
            "prognose.html",
            dagen=_horizon(),
            horizonnen=HORIZONNEN,
            categorie=request.args.get("categorie") or "",
            verkoop=verkoop,
            perioden=[u for u in verkoop["uitzonderingen"] if u["dagen"] > 1 and u["tot"] >= vandaag],
            thuiswedstrijden=bereken_komende_thuiswedstrijden(db, dagen=14, inclusief_afgelast=True),
            evenementen=alle_evenementen(db),
        )

    @app.route("/prognose/resultaat")
    def prognose_resultaat():
        """Het rekenwerk van de Prognose-pagina (verwachte omzet, dag voor dag, producten, wat het systeem heeft
        geleerd), apart opgehaald. Krijgt dezelfde ?dagen= en ?categorie= als de pagina."""
        db = get_db()
        dagen = _horizon()
        prognose = maak_prognose(db, dagen=dagen)
        categorie = request.args.get("categorie") or ""
        if prognose["beschikbaar"]:
            categorieen = sorted({p["product"]["categorie"] for p in prognose["producten"]})
            if categorie in categorieen:
                prognose = dict(
                    prognose,
                    producten=[p for p in prognose["producten"] if p["product"]["categorie"] == categorie],
                )
            else:
                categorie = ""
        else:
            categorieen = []
        # Het besteladvies is hetzelfde als op de bestellijst en bij het product (bestelvoorstel.adviezen): tot de
        # levering na de volgende bestelling, los van hoeveel dagen je hier bekijkt.
        adviezen = bestelvoorstel.adviezen(db)["producten"] if prognose["beschikbaar"] else {}
        fasen = sluitperiode.bestelfasen(db)
        stop = sluitperiode.melding(fasen, "op de bestellijst")
        alles_dicht = prognose["beschikbaar"] and not any(d["open"] for d in prognose["dagen_overzicht"])
        if alles_dicht and stop is None:  # dicht, maar te kort voor een winterstop
            stop = (f"De kantine is de komende {prognose['dagen']} dagen dicht", "Er wordt dan niets verkocht.")
        return render_template(
            "_prognose_resultaat.html",
            prognose=prognose,
            stop=stop,
            alles_dicht=alles_dicht,
            adviezen=adviezen,
            dagen=dagen,
            categorie=categorie,
            categorieen=categorieen,
        )

    @app.template_global()
    def voorspelling_teken():
        """Verandert bij elke nieuwe of weggehaalde telling. Is het anders dan bij het vorige opwarmen in dit tabblad, dan
        warmt de pagina het model meteen op en niet pas na 10 minuten (zie base.html): na een telling rekent het model
        opnieuw, en wie dan de bestellijst opent, krijgt zolang het vorige model (zie voorspelling.MAG_VOORLOPIG)."""
        try:
            rij = get_db().execute("SELECT COUNT(*), COALESCE(MAX(id), 0), COALESCE(MAX(datum), '') FROM tellingen").fetchone()
        except Exception:
            return ""
        return f"{rij[0]}-{rij[1]}-{rij[2]}"

    @app.route("/voorspelling/opwarmen")
    def voorspelling_opwarmen():
        """Laat het voorspelmodel en de verdeling (de omzet per dag) alvast rekenen en bewaren (zie voorspelling.warm_op),
        zodat Bestellijst, Prognose, Tellingen, de omzettrend en het product in de app daarna meteen openen. Elke pagina
        van de site en het startscherm van de handterminal-app roepen dit op de achtergrond aan (hooguit eens per 10
        minuten); staat alles al klaar, dan kost het bijna niets. Na een nieuwe telling rekent het hier, zodat niemand
        daar op hoeft te wachten. Geeft niets terug; mislukt het, dan merkt niemand er iets van (de pagina's rekenen het
        dan zelf wel)."""
        try:
            db = get_db()
            maak_prognose(db, dagen=7)
            verdeling(db)
            # Seizoen in cijfers rekent met dezelfde verdeling: na een telling of op een nieuwe dag hier op de
            # achtergrond bijwerken, zodat de Kantine-tv (die alleen leest) de nieuwe getallen krijgt.
            seizoen_in_cijfers.ververs(db)
        except Exception as fout:
            print(f"[voorspelling] voorverwarmen mislukt: {fout}")
        return "", 204

    @app.route("/prognose/verkoopdagen", methods=["POST"])
    def prognose_verkoopdagen():
        """Per weekdag: dicht, altijd open, of alleen open als er een thuiswedstrijd is. Oudere formulieren sturen
        alleen een vinkje ('on'): dat telt als altijd open."""
        keuzes = {i: request.form.get(f"dag_{i}", "") for i in range(7)}
        altijd = sorted(i for i, k in keuzes.items() if k in ("altijd", "on"))
        bij_wedstrijd = sorted(i for i, k in keuzes.items() if k == "wedstrijd")
        if not altijd:
            flash("Kies minstens één dag waarop de kantine altijd open is.", "error")
            return redirect(terug_url(url_for("agenda") + "#verkoopdagen"))
        db = get_db()
        db.execute(
            "UPDATE instellingen SET verkoopdagen = ?, verkoopdagen_wedstrijd = ? WHERE id = 1",
            (",".join(str(i) for i in altijd), ",".join(str(i) for i in bij_wedstrijd)),
        )
        db.commit()
        tekst = ", ".join(_WEEKDAG[i] for i in altijd)
        if bij_wedstrijd:
            tekst += "; alleen bij een thuiswedstrijd: " + ", ".join(_WEEKDAG[i] for i in bij_wedstrijd)
        flash(f"Verkoopdagen opgeslagen: {tekst}. De prognose rekent hier meteen mee.", "success")
        return redirect(terug_url(url_for("agenda") + "#verkoopdagen"))

    @app.route("/prognose/uitzondering", methods=["POST"])
    def prognose_uitzondering_toevoegen():
        """Een losse datum waarop je wel of juist niet verkoopt, afwijkend van de vaste dagen. Met 'tot' erbij geldt het
        voor elke dag van die periode, bijvoorbeeld de winterstop."""
        try:
            datum = date.fromisoformat((request.form.get("datum") or "").strip())
            tot_tekst = (request.form.get("tot") or "").strip()
            tot = date.fromisoformat(tot_tekst) if tot_tekst else datum
        except ValueError:
            flash("Kies een geldige datum.", "error")
            return redirect(terug_url(url_for("agenda") + "#verkoopdagen"))
        if tot < datum:
            flash("De einddatum ligt vóór de begindatum.", "error")
            return redirect(terug_url(url_for("agenda") + "#verkoopdagen"))
        dagen = (tot - datum).days + 1
        if dagen > MAX_PERIODE_DAGEN:
            flash(f"Een periode kan hooguit {MAX_PERIODE_DAGEN} dagen zijn.", "error")
            return redirect(terug_url(url_for("agenda") + "#verkoopdagen"))
        open_ = 1 if request.form.get("status") == "open" else 0
        opmerking = (request.form.get("opmerking") or "").strip()[:80] or None
        db = get_db()
        db.executemany(
            "INSERT OR REPLACE INTO verkoop_uitzonderingen (datum, open, opmerking) VALUES (?, ?, ?)",
            [((datum + timedelta(days=i)).isoformat(), open_, opmerking) for i in range(dagen)],
        )
        db.commit()
        if dagen == 1:
            wanneer = f"{_WEEKDAG[datum.weekday()].capitalize()} {datum.day}-{datum.month}-{datum.year} staat"
        else:
            wanneer = (f"{_WEEKDAG[datum.weekday()].capitalize()} {datum.day}-{datum.month}-{datum.year} t/m "
                       f"{_WEEKDAG[tot.weekday()]} {tot.day}-{tot.month}-{tot.year} ({dagen} dagen) staan")
        flash(f"{wanneer} als {'open' if open_ else 'gesloten'}.", "success")
        return redirect(terug_url(url_for("agenda") + "#verkoopdagen"))

    @app.route("/prognose/uitzondering/periode/verwijderen", methods=["POST"])
    def prognose_uitzondering_periode_verwijderen():
        """Een hele periode weer laten vervallen (bijv. de winterstop)."""
        try:
            van = date.fromisoformat((request.form.get("van") or "").strip())
            tot = date.fromisoformat((request.form.get("tot") or "").strip())
        except ValueError:
            return redirect(terug_url(url_for("agenda") + "#verkoopdagen"))
        db = get_db()
        db.execute("DELETE FROM verkoop_uitzonderingen WHERE datum >= ? AND datum <= ?", (van.isoformat(), tot.isoformat()))
        db.commit()
        flash("Periode verwijderd: die dagen volgen weer de vaste verkoopdagen.", "success")
        return redirect(terug_url(url_for("agenda") + "#verkoopdagen"))

    @app.route("/prognose/uitzondering/<datum>/verwijderen", methods=["POST"])
    def prognose_uitzondering_verwijderen(datum):
        try:
            iso = date.fromisoformat(datum).isoformat()
        except ValueError:
            return redirect(terug_url(url_for("agenda") + "#verkoopdagen"))
        db = get_db()
        db.execute("DELETE FROM verkoop_uitzonderingen WHERE datum = ?", (iso,))
        db.commit()
        flash("Uitzondering verwijderd: die dag volgt weer de vaste verkoopdagen.", "success")
        return redirect(terug_url(url_for("agenda") + "#verkoopdagen"))

    @app.route("/prognose/evenement", methods=["POST"])
    def prognose_evenement_toevoegen():
        """Een toernooi, feest of verhuur ('druk'), of een lunch, vergadering of teamactiviteit ('rustig'): de prognose
        rekent die dag als verkoopdag met een eigen effect per soort, dat ze na een paar keer zelf bijleert."""
        try:
            datum = date.fromisoformat((request.form.get("datum") or "").strip())
        except ValueError:
            flash("Kies een geldige datum.", "error")
            return redirect(terug_url(url_for("agenda") + "#toevoegen"))
        naam = " ".join((request.form.get("naam") or "").split())[:80]
        if not naam:
            flash("Geef het evenement een naam, bijvoorbeeld 'Jeugdtoernooi'.", "error")
            return redirect(terug_url(url_for("agenda") + "#toevoegen"))
        soort = "rustig" if request.form.get("soort") == "rustig" else "druk"
        db = get_db()
        groep = groep_voor(db, naam, request.form.get("groep"))
        db.execute(
            "INSERT INTO evenementen (datum, naam, soort, groep, aangemaakt_door, aangemaakt_op) VALUES (?, ?, ?, ?, ?, ?)",
            (datum.isoformat(), naam, soort, groep, session.get("gebruiker_naam"), now_str()),
        )
        # Stond die dag met de hand op dicht (er is niets verkocht)? Met een evenement erbij is er wel verkocht.
        db.execute("DELETE FROM verkoop_uitzonderingen WHERE datum = ? AND open = 0 AND bevestigd = 1", (datum.isoformat(),))
        db.commit()
        flash(
            f"{naam} op {_WEEKDAG[datum.weekday()]} {datum.day}-{datum.month}-{datum.year} telt mee in de prognose"
            + (" als rustige dag" if soort == "rustig" else "")
            + (f", bij {groep}." if groep else ".")
            + (" De dia's, de bardienst en de bestelling zet je klaar bij Start, Feesten."
               if soort == "druk" and datum >= date.today() and session.get("gebruiker_rol") == "beheerder" else ""),
            "success",
        )
        # Terug naar waar het vandaan kwam: de agenda (bij die dag), 'Was er iets bijzonders?' (2.28.0) op het overzicht
        # of bij Prognose en verkoop, of het nalopen vóór het tellen.
        return redirect(terug_url(url_for("agenda") + f"#dag-{datum.isoformat()}"))

    @app.route("/prognose/evenement/<int:evenement_id>/verwijderen", methods=["POST"])
    def prognose_evenement_verwijderen(evenement_id):
        db = get_db()
        evenement = feesten.vind(db, evenement_id)
        if evenement is not None and feesten.is_klaargezet(db, evenement):
            flash(f"{evenement['naam']} staat klaar bij Start, Feesten. Haal het daar weg.", "error")
        else:
            feesten.verwijder(db, evenement_id)
            flash("Evenement verwijderd.", "success")
        return redirect(terug_url(url_for("agenda") + "#toevoegen"))

    @app.route("/prognose/terugblik")
    def prognose_terugblik():
        """Bestellen > Prognose, tabblad Prognose en verkoop: per telling wat de prognose was en wat er werkelijk verkocht is. Het
        terugrekenen gebruikt het voorspelmodel, dus dat haalt de pagina na het laden apart op (zie data-lazy-bron)."""
        return render_template("prognose_terugblik.html")

    @app.route("/prognose/terugblik/resultaat")
    def prognose_terugblik_resultaat():
        db = get_db()
        perioden = terugblik(db)
        return render_template("_prognose_terugblik.html", perioden=perioden, samenvatting=vat_terugblik_samen(perioden),
                               berekening=berekening_uitleg(db) if perioden else None)

    def _stop_periode():
        perioden = sluitperiode.perioden(get_db(), vandaag_amsterdam())
        nr = request.args.get("nr", 0, type=int)
        nr = nr if 0 <= nr < len(perioden) else 0
        return perioden, nr, (perioden[nr] if perioden else None)

    @app.route("/prognose/winterstop")
    def prognose_stop():
        """Bestellen > Prognose, tabblad Winterstop: wat er voor en na een sluitperiode nodig is (sluitperiode.py). Het plan
        rekent met het voorspelmodel, dus dat haalt de pagina na het laden apart op."""
        perioden, nr, periode = _stop_periode()
        return render_template("prognose_stop.html", perioden=perioden, nr=nr, periode=periode, min_dagen=sluitperiode.MIN_DAGEN)

    @app.route("/prognose/winterstop/resultaat")
    def prognose_stop_resultaat():
        _perioden, _nr, periode = _stop_periode()
        if periode is None:
            return ""
        return render_template("_prognose_stop.html", plan=sluitperiode.plan(get_db(), periode), periode=periode)
