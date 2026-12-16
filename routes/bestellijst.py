import re

from flask import Response, flash, jsonify, redirect, render_template, request, session, url_for

import barcodes
import bestelvoorstel
import sluitperiode
from database import get_db
from helpers import (
    bereken_bestellijst_meldingen,
    bereken_voorspelde_tekorten,
    bestel_advies,
    bestel_suggesties,
    besteleenheid_factor,
    besteleenheid_naam,
    kleine_afbeelding,
    naar_besteleenheden,
    naar_voorraadeenheden,
    now_str,
    regels_per_bestelling,
    tv_melding,
    verwerk_auto_inactief,
    werk_uitverkocht_bij,
)
from helpers.tijd import vandaag_amsterdam
from inkoop_verkoop import LANG_WEKEN
import manco
from bestellen import (
    bestel_tekst,
    bestelling_gegevens,
    besteloverzicht,
    klaargezet_melding,
    maak_bestellingen,
    nalooplijst,
    verwachte_stand,
)
from keukenbeheer import KEUKEN_NIET_BESTELLEN
from leveranciers import GEEN, filter_suggesties, per_leverancier
from pdf import bestelling_pdf, bestellijst_pdf
from productkaart import KEUKEN_CATEGORIE


def zoek_product(db, tekst):
    """Een scan (of getypte naam) op de bestellijst: ([producten], melding). Een barcode (ook de doos van een bekend
    artikel), een QR-code van een schaplabel (/scan/12), of anders producten waarvan de naam alle woorden bevat."""
    tekst = (tekst or "").strip()
    if not tekst:
        return [], "Scan een barcode of typ (een deel van) de naam."
    qr = re.search(r"/(?:scan|producten)/(\d+)", tekst)
    if qr:
        p = db.execute("SELECT * FROM producten WHERE id = ?", (int(qr.group(1)),)).fetchone()
        return ([p], None) if p else ([], "Dit product bestaat niet meer.")
    uitkomst = barcodes.zoek_barcode(db, tekst)
    if uitkomst["geldig"]:
        artikel = uitkomst["artikel"] or uitkomst["suggestie"]
        if artikel is None:
            return [], f"Barcode {uitkomst['code']} hoort nog bij geen enkel product. Koppel hem eerst (Barcodes of de handterminal)."
        p = db.execute("SELECT * FROM producten WHERE id = ?", (artikel["product_id"],)).fetchone()
        return ([p], None) if p else ([], "Dit product bestaat niet meer.")
    woorden = tekst.lower().split()
    if tekst.isdigit():
        return [], uitkomst["melding"] or f"{tekst} is geen geldige barcode."
    voorwaarden = " AND ".join("lower(naam) LIKE ?" for _ in woorden)
    rijen = db.execute(
        f"SELECT * FROM producten WHERE {voorwaarden} ORDER BY actief DESC, naam COLLATE NOCASE LIMIT 9",
        [f"%{w}%" for w in woorden],
    ).fetchall()
    if not rijen:
        return [], f"Geen product gevonden voor '{tekst}'."
    # Precies de naam: dat is hem, ook als er meer zijn die erop lijken.
    precies = [p for p in rijen if p["naam"].lower() == tekst.lower()]
    return (precies[:1] if precies else rijen), None


def register_routes(app):

    @app.route("/bestellijst")
    def bestellijst():
        db = get_db()

        suggesties = bestel_suggesties(db)

        # Producten die je zelf kunt toevoegen aan de "voorgesteld"-bestelling
        # (bijv. iets dat nog niet krap is, maar toch meebesteld moet worden).
        # Producten die al voorgesteld zijn of al op een openstaande bestelling
        # staan, hoeven hier niet nogmaals in de keuzelijst.
        suggestie_ids = {p["id"] for p in suggesties}
        # Wat bij een vorige bestelling niet (of te weinig) geleverd is: dat komt hier terug tot het weer besteld is.
        manco_per_product = manco.open_manco_per_product(db)
        manco_extra = [regels[0] | {"tekort": sum(m["tekort"] for m in regels),
                                    "bestellingen": [m["bestelling_id"] for m in regels]}
                       for pid, regels in manco_per_product.items() if pid not in suggestie_ids]
        suggestie_ids |= set(manco_per_product)
        # Bij het product zelf gekozen aantal colli (bestelvoorstel.zet_bestelaantal): dat staat er meteen zo, ook als
        # het product niet onder het minimum zit.
        keuzes = {pid: b for pid, b in bestelvoorstel.bijstellingen(db).items() if bestelvoorstel.gekozen(b) is not None}
        gekozen_extra = [
            p for p in db.execute("SELECT * FROM producten WHERE id IN (%s) ORDER BY naam COLLATE NOCASE"
                                  % ",".join("?" * len(keuzes)), list(keuzes)).fetchall()
            if p["id"] not in suggestie_ids and keuzes[p["id"]]["eenheden"] > 0
        ] if keuzes else []
        suggestie_ids |= {p["id"] for p in gekozen_extra}
        product_ids_in_open_bestelling = {
            row["product_id"]
            for row in db.execute(
                """SELECT br.product_id FROM bestelregels br
                   JOIN bestellingen b ON b.id = br.bestelling_id
                   WHERE b.status = 'besteld'"""
            ).fetchall()
        }
        overige_producten = [
            p
            for p in db.execute(
                "SELECT * FROM producten WHERE actief = 1 AND categorie != ? ORDER BY categorie, naam", (KEUKEN_CATEGORIE,)
            ).fetchall()
            if p["id"] not in suggestie_ids and p["id"] not in product_ids_in_open_bestelling
        ]

        open_bestellingen = db.execute(
            """SELECT b.*, l.naam AS leverancier_naam FROM bestellingen b LEFT JOIN leveranciers l ON l.id = b.leverancier_id
               WHERE b.status = 'besteld' ORDER BY b.id DESC"""
        ).fetchall()
        recent_ontvangen = db.execute(
            """SELECT * FROM bestellingen WHERE status = 'ontvangen'
               ORDER BY id DESC LIMIT 5"""
        ).fetchall()
        regels_per_id = regels_per_bestelling(
            db, [b["id"] for b in open_bestellingen] + [b["id"] for b in recent_ontvangen]
        )
        open_bestellingen_met_regels = [
            (b, regels_per_id.get(b["id"], [])) for b in open_bestellingen
        ]
        recent_ontvangen_met_regels = [
            (b, regels_per_id.get(b["id"], [])) for b in recent_ontvangen
        ]

        return render_template(
            "bestellijst.html",
            suggesties=suggesties,
            overige_producten=overige_producten,
            meldingen=bereken_bestellijst_meldingen(db),
            manco_per_product=manco_per_product,
            manco_extra=manco_extra,
            keuzes=keuzes,
            gekozen_extra=gekozen_extra,
            open_bestellingen=open_bestellingen_met_regels,
            # De tekst per bestelling om naar de leverancier te sturen (kopieerknop).
            bestel_teksten={b["id"]: bestel_tekst(bestelling_gegevens(db, b["id"])) for b in open_bestellingen},
            recent_ontvangen=recent_ontvangen_met_regels,
            per_leverancier=per_leverancier(db, suggesties, vandaag_amsterdam()),
            stop=sluitperiode.melding(sluitperiode.bestelfasen(db)),
            leverancier_namen={r["id"]: r["naam"] for r in db.execute("SELECT id, naam FROM leveranciers").fetchall()},
        )

    @app.route("/bestellijst/voorspeld")
    def bestellijst_voorspeld():
        """De kaart 'Voorspelde tekorten' van de bestellijst, apart opgehaald: het voorspelmodel rekent op de server soms
        enkele seconden, dus de bestellijst zelf staat meteen klaar en deze kaart komt er na het laden bij (leeg als er
        geen tekorten verwacht worden)."""
        return render_template(
            "_bestellijst_voorspeld.html",
            voorspelde_tekorten=bereken_voorspelde_tekorten(get_db()),
        )

    @app.route("/bestellijst/prognose")
    def bestellijst_prognose():
        """De prognose bij 'Voorgesteld om te bestellen' (zie bestel_advies), apart opgehaald omdat het voorspelmodel
        soms enkele seconden rekent: de verwachte verkoop per voorgesteld product, een hoger aantal als de komende week
        meer vraagt, en wat er nog bij moet omdat het waarschijnlijk opraakt."""
        advies = bestel_advies(get_db())
        for p in advies["extra"]:
            p["foto"] = (url_for("static", filename="product_afbeeldingen/" + kleine_afbeelding(p["afbeelding"], "klein"))
                         if p["afbeelding"] else None)
        return jsonify(advies)

    @app.route("/bestellijst/zoek")
    def bestellijst_zoek():
        """Een scan op de bestellijst (?q=barcode, QR-link of naam): de producten om toe te voegen, met wat de tabel
        nodig heeft. Zie zoek_product."""
        db = get_db()
        producten, melding = zoek_product(db, request.args.get("q"))
        keuzes = bestelvoorstel.bijstellingen(db)
        open_bestelling = {
            r["product_id"]: r["bestelling_id"]
            for r in db.execute(
                """SELECT br.product_id, MAX(b.id) AS bestelling_id FROM bestelregels br
                   JOIN bestellingen b ON b.id = br.bestelling_id WHERE b.status = 'besteld' GROUP BY br.product_id"""
            ).fetchall()
        }
        return jsonify({
            "melding": melding,
            "producten": [{
                "id": p["id"], "naam": p["naam"], "eenheid": p["eenheid"], "actief": bool(p["actief"]),
                "voorraad": p["voorraad"], "min_voorraad": p["min_voorraad"] or 0,
                "besteleenheid": besteleenheid_naam(p), "factor": besteleenheid_factor(p),
                "foto": (url_for("static", filename="product_afbeeldingen/" + kleine_afbeelding(p["afbeelding"], "klein"))
                         if p["afbeelding"] else None),
                "gekozen": bestelvoorstel.gekozen(keuzes.get(p["id"])),
                "open_bestelling": open_bestelling.get(p["id"]),
            } for p in producten],
        })

    @app.route("/bestellijst/pdf")
    def bestellijst_pdf_route():
        """De bestellijst als pdf; met ?leverancier=<id> (of 'geen') alleen wat bij die leverancier besteld wordt."""
        db = get_db()
        sleutel = request.args.get("leverancier", "").strip()
        suggesties = filter_suggesties(bestel_suggesties(db), sleutel)
        ondertitel, bestandsnaam = "Producten onder de minimumvoorraad", "bestellijst.pdf"
        if sleutel == GEEN:
            ondertitel = "Producten zonder leverancier"
        elif sleutel.isdigit():
            lev = db.execute("SELECT naam, klantnummer FROM leveranciers WHERE id = ?", (int(sleutel),)).fetchone()
            if lev:
                ondertitel = f"Bestellen bij {lev['naam']}" + (f" (klantnummer {lev['klantnummer']})" if lev["klantnummer"] else "")
                bestandsnaam = "bestellijst-" + "".join(c for c in lev["naam"].lower().replace(" ", "-") if c.isalnum() or c == "-") + ".pdf"
        pdf_bytes = bestellijst_pdf(suggesties, ondertitel)
        return Response(
            pdf_bytes,
            mimetype="application/pdf",
            headers={"Content-Disposition": f"attachment; filename={bestandsnaam}"},
        )

    @app.route("/bestellijst/aanmaken", methods=["POST"])
    def bestelling_aanmaken():
        """Klaarzetten, vanaf Voorgesteld om te bestellen of Bestellijst nalopen: een bestelling per leverancier (zie
        bestellen.maak_bestellingen), en dan het besteloverzicht om bij de leverancier te bestellen. Niet uit de keuken:
        die koopt zelf in."""
        db = get_db()
        product_ids = request.form.getlist("product_id")
        besteld_door = session.get("gebruiker_naam")
        besteld_door_id = session.get("gebruiker_id")
        keuken = {r["id"] for r in db.execute("SELECT id FROM producten WHERE categorie = ?", (KEUKEN_CATEGORIE,)).fetchall()}

        aantallen_per_pid = {}
        for pid in product_ids:
            if not pid.isdigit() or int(pid) in keuken:
                continue
            aantal_besteleenheden = request.form.get(f"aantal_{pid}", "0")
            try:
                aantal_besteleenheden = int(aantal_besteleenheden)
            except ValueError:
                aantal_besteleenheden = 0
            if aantal_besteleenheden > 0:
                aantallen_per_pid[int(pid)] = min(aantal_besteleenheden, bestelvoorstel.MAX_EENHEDEN)

        bestellingen = maak_bestellingen(db, aantallen_per_pid, besteld_door, besteld_door_id)
        if not bestellingen:
            flash("Geen producten geselecteerd voor de bestelling.", "error")
            return redirect(url_for("bestellijst_nalopen" if request.form.get("van") == "nalopen" else "bestellijst"))
        flash(
            klaargezet_melding(bestellingen) + " Bestel nu bij de leverancier met het overzicht hieronder. Elke "
            "bestelling staat ook als concept bij Factuur inboeken: scan de levering daar in zodra hij binnenkomt (ook "
            "met de handterminal).",
            "success",
        )
        return redirect(url_for("besteloverzicht_pagina", id=[b["id"] for b in bestellingen], nieuw=1))

    @app.route("/bestellijst/nalopen")
    def bestellijst_nalopen():
        """De bestellijst nalopen zoals op de handterminal: per product het aantal colli kiezen en afvinken (dat wordt
        meteen bewaard, ook voor de handterminal, zie bestellijst_controleren), erbij zetten wat je nodig hebt (ook zonder
        telling), en klaarzetten wat afgevinkt is: een bestelling per leverancier (bestelling_aanmaken). Daarna het
        besteloverzicht. De prognose komt er na het laden bij (bestellijst_prognose)."""
        db = get_db()
        lijst = nalooplijst(db)
        meldingen = bereken_bestellijst_meldingen(db)
        alle = lijst["te_bestellen"] + lijst["overig"]
        return render_template(
            "bestellijst_nalopen.html",
            te_bestellen=lijst["te_bestellen"],
            overig=lijst["overig"],
            leveranciers=sorted({r["leverancier"] for r in alle if r["leverancier"]}, key=str.lower),
            zonder_leverancier=any(not r["leverancier"] for r in alle),
            gemeld={m["product"]["id"]: m["aantal"] for m in meldingen["producten"]},
            gemelde_teksten=[t["tekst"] for t in meldingen["teksten"]],
            lang_weken=LANG_WEKEN,
            stop=sluitperiode.melding(sluitperiode.bestelfasen(db)),
        )

    @app.route("/bestellijst/nalopen/stand")
    def bestellijst_stand():
        """Per product (id) wat er nu waarschijnlijk nog ligt (bestellen.verwachte_stand). Bestellijst nalopen haalt het op
        na bestellijst_prognose, die het voorspelmodel zo nodig eerst uitrekent: twee keer tegelijk legt de server stil."""
        return jsonify({"stand": verwachte_stand(get_db())})

    @app.route("/bestellijst/nalopen/controleren", methods=["POST"])
    def bestellijst_controleren():
        """{product_id, eenheden} (JSON): een product op Bestellijst nalopen afgevinkt, net als
        api_app_bestellijst_controleren op de handterminal: zoveel colli (0 = niet bestellen), gecontroleerd. eenheden
        null: weer het advies, niet meer afgevinkt. Het zet een stand, dus nog een keer hetzelfde mag gewoon."""
        db = get_db()
        data = request.get_json(silent=True) or {}
        pid = data.get("product_id")
        product = None
        if isinstance(pid, int) and not isinstance(pid, bool):
            product = db.execute("SELECT * FROM producten WHERE id = ?", (pid,)).fetchone()
        if product is None:
            return jsonify({"fout": "niet_gevonden", "melding": "Dit product bestaat niet (meer)."}), 404
        if product["categorie"] == KEUKEN_CATEGORIE:
            return jsonify({"fout": "keuken", "melding": KEUKEN_NIET_BESTELLEN}), 400
        ruw = data.get("eenheden")
        if ruw is not None and (isinstance(ruw, bool) or not isinstance(ruw, int)
                                or not 0 <= ruw <= bestelvoorstel.MAX_EENHEDEN):
            return jsonify({"fout": "aantal", "melding": "Geen geldig aantal."}), 400
        naam = session.get("gebruiker_naam")
        bestelvoorstel.zet_bestelaantal(db, pid, ruw, naam, session.get("gebruiker_id"), gecontroleerd=ruw is not None)
        return jsonify({"product_id": pid, "gekozen": ruw, "gecontroleerd": ruw is not None,
                        "door": naam if ruw is not None else None})

    @app.route("/bestellingen/overzicht")
    def besteloverzicht_pagina():
        """Het besteloverzicht, zoals op de handterminal na het klaarzetten: wat je bij de leverancier bestelt (op zijn
        website, in zijn app of aan de telefoon), per leverancier met het klantnummer en tot wanneer je bestelt, en per
        product het artikelnummer en het aantal colli. ?id=12&id=13: die bestellingen (na het klaarzetten, met nieuw=1);
        anders alles wat klaargezet en nog niet ingeboekt is."""
        ids = request.args.getlist("id", type=int)
        return render_template(
            "besteloverzicht.html",
            bestellingen=besteloverzicht(get_db(), ids),
            nieuw=request.args.get("nieuw") == "1",
            gekozen=bool(ids),
        )

    @app.route("/bestellijst/nieuw", methods=["GET", "POST"])
    def bestelling_nieuw():
        """Een factuur/bestelling handmatig klaarzetten -- los van de
        automatische lage-voorraad-suggesties. Voor als je al ergens hebt
        besteld (telefonisch, via een website) en dat vast wilt vastleggen,
        om 'm pas te boeken zodra de levering echt binnenkomt."""
        db = get_db()
        if request.method == "POST":
            referentie = request.form.get("referentie", "").strip()
            besteld_door = session.get("gebruiker_naam")
            besteld_door_id = session.get("gebruiker_id")

            producten = db.execute(
                "SELECT * FROM producten WHERE actief = 1 ORDER BY categorie, naam"
            ).fetchall()
            regels = []
            for p in producten:
                waarde = request.form.get(f"aantal_{p['id']}", "").strip()
                if waarde == "":
                    continue
                try:
                    aantal_besteleenheden = int(waarde)
                except ValueError:
                    continue
                if aantal_besteleenheden <= 0:
                    continue
                aantal = naar_voorraadeenheden(aantal_besteleenheden, p)
                if aantal > 0:
                    regels.append((p["id"], aantal))

            if not regels:
                flash("Geen aantallen ingevuld: er is niets klaargezet.", "error")
                return redirect(url_for("bestelling_nieuw"))

            cur = db.execute(
                """INSERT INTO bestellingen (status, aangemaakt_op, besteld_door, besteld_door_id, referentie)
                   VALUES ('besteld', ?, ?, ?, ?)""",
                (now_str(), besteld_door, besteld_door_id, referentie or None),
            )
            bestelling_id = cur.lastrowid
            for product_id, aantal in regels:
                db.execute(
                    """INSERT INTO bestelregels (bestelling_id, product_id, aantal_besteld)
                       VALUES (?, ?, ?)""",
                    (bestelling_id, product_id, aantal),
                )
            db.commit()
            flash(
                f"Bestelling #{bestelling_id} klaargezet met {len(regels)} product(en). Hij staat nu als concept bij "
                "Factuur inboeken: scan de levering daar in zodra hij binnenkomt (ook met de handterminal).",
                "success",
            )
            return redirect(url_for("bestellijst"))

        producten = db.execute(
            "SELECT * FROM producten WHERE actief = 1 ORDER BY categorie, naam"
        ).fetchall()
        return render_template("bestelling_nieuw.html", producten=producten)

    @app.route("/bestellingen/<int:bestelling_id>/bewerken", methods=["GET", "POST"])
    def bestelling_bewerken(bestelling_id):
        """Past een al klaargezette bestelling aan -- bijv. na een verkeerde
        klik of gewijzigde aantallen -- zolang hij nog niet is ingeboekt.
        Vervangt de bestelregels net als bij het aanmaken, i.p.v. losse
        regels bij te werken, dat blijft zo het simpelst en het meest
        voorspelbaar."""
        db = get_db()
        bestelling = db.execute(
            "SELECT * FROM bestellingen WHERE id = ?", (bestelling_id,)
        ).fetchone()
        if bestelling is None:
            flash("Bestelling niet gevonden.", "error")
            return redirect(url_for("bestellijst"))
        if bestelling["status"] != "besteld":
            flash("Deze bestelling is al ingeboekt en kan niet meer bewerkt worden.", "error")
            return redirect(url_for("bestellijst"))

        # Ook inactieve producten meenemen als ze al op deze bestelling
        # stonden -- anders verdwijnt die regel stilletjes bij het opslaan.
        producten = db.execute(
            """SELECT * FROM producten
               WHERE actief = 1 OR id IN (SELECT product_id FROM bestelregels WHERE bestelling_id = ?)
               ORDER BY categorie, naam""",
            (bestelling_id,),
        ).fetchall()

        if request.method == "POST":
            referentie = request.form.get("referentie", "").strip()
            regels = []
            for p in producten:
                waarde = request.form.get(f"aantal_{p['id']}", "").strip()
                if waarde == "":
                    continue
                try:
                    aantal_besteleenheden = int(waarde)
                except ValueError:
                    continue
                if aantal_besteleenheden <= 0:
                    continue
                aantal = naar_voorraadeenheden(aantal_besteleenheden, p)
                if aantal > 0:
                    regels.append((p["id"], aantal))

            if not regels:
                flash("Geen aantallen ingevuld: er is niets aangepast.", "error")
                return redirect(url_for("bestelling_bewerken", bestelling_id=bestelling_id))

            db.execute("DELETE FROM bestelregels WHERE bestelling_id = ?", (bestelling_id,))
            for product_id, aantal in regels:
                db.execute(
                    """INSERT INTO bestelregels (bestelling_id, product_id, aantal_besteld)
                       VALUES (?, ?, ?)""",
                    (bestelling_id, product_id, aantal),
                )
            db.execute(
                "UPDATE bestellingen SET referentie = ? WHERE id = ?",
                (referentie or None, bestelling_id),
            )
            db.commit()
            flash(f"Bestelling #{bestelling_id} bijgewerkt met {len(regels)} product(en).", "success")
            return redirect(url_for("bestellijst"))

        huidige_regels = db.execute(
            "SELECT product_id, aantal_besteld FROM bestelregels WHERE bestelling_id = ?",
            (bestelling_id,),
        ).fetchall()
        producten_bij_id = {p["id"]: p for p in producten}
        huidige_aantallen = {}
        for regel in huidige_regels:
            product = producten_bij_id.get(regel["product_id"])
            if product is None:
                continue
            huidige_aantallen[regel["product_id"]] = naar_besteleenheden(regel["aantal_besteld"], product)

        return render_template(
            "bestelling_nieuw.html",
            producten=producten,
            bestelling=bestelling,
            huidige_aantallen=huidige_aantallen,
        )

    @app.route("/bestellingen/<int:bestelling_id>/inboeken", methods=["GET", "POST"])
    def bestelling_inboeken(bestelling_id):
        db = get_db()
        bestelling = db.execute(
            "SELECT * FROM bestellingen WHERE id = ?", (bestelling_id,)
        ).fetchone()
        if bestelling is None:
            flash("Bestelling niet gevonden.", "error")
            return redirect(url_for("bestellijst"))
        if bestelling["status"] == "besteld" and request.method == "GET":
            # Een klaargezette bestelling is het concept van een factuur: die boek je in door de levering te scannen
            # (Factuur inboeken, ook op de handterminal). Dit formulier is er nog om een ontvangen bestelling te
            # corrigeren; een formulier dat nog openstond (van voor deze wijziging) kun je nog wel versturen.
            return redirect(url_for("factuur_voor_bestelling", bestelling_id=bestelling_id))

        regels = db.execute(
            """SELECT br.*, p.naam AS product_naam, p.eenheid, p.afbeelding,
                      p.besteleenheid, p.besteleenheid_factor, p.voorraad AS product_voorraad
               FROM bestelregels br JOIN producten p ON p.id = br.product_id
               WHERE br.bestelling_id = ?""",
            (bestelling_id,),
        ).fetchall()

        if request.method == "POST":
            naam = session.get("gebruiker_naam")
            gebruiker_id = session.get("gebruiker_id")
            was_al_ontvangen = bestelling["status"] == "ontvangen"
            aantal_manco = 0
            gedeactiveerde_namen = []
            op_de_tv = []  # wat er op de tv uitverkocht of weer te koop is door deze levering

            for regel in regels:
                binnen = bool(request.form.get(f"binnen_{regel['id']}"))
                if binnen:
                    aantal_str = request.form.get(f"ontvangen_{regel['id']}", "0")
                    try:
                        aantal_besteleenheden = max(0, int(aantal_str))
                    except ValueError:
                        aantal_besteleenheden = 0
                    aantal_ontvangen = naar_voorraadeenheden(aantal_besteleenheden, regel)
                    manco = 0
                else:
                    aantal_ontvangen = 0
                    manco = 1
                    aantal_manco += 1

                vorige_ontvangen = regel["aantal_ontvangen"] or 0
                delta = aantal_ontvangen - vorige_ontvangen

                db.execute(
                    "UPDATE bestelregels SET aantal_ontvangen = ?, manco = ? WHERE id = ?",
                    (aantal_ontvangen, manco, regel["id"]),
                )
                if delta != 0:
                    db.execute(
                        "UPDATE producten SET voorraad = voorraad + ? WHERE id = ?",
                        (delta, regel["product_id"]),
                    )
                    nieuwe_voorraad = regel["product_voorraad"] + delta
                    op_de_tv.append(
                        werk_uitverkocht_bij(db, regel["product_id"], regel["product_voorraad"], nieuwe_voorraad)
                    )
                    gedeactiveerd = verwerk_auto_inactief(db, regel["product_id"], nieuwe_voorraad)
                    if gedeactiveerd:
                        gedeactiveerde_namen.append(gedeactiveerd)

                # Mutatie voor deze regel opnieuw opbouwen, zodat de geschiedenis
                # ook na een correctie het actuele ontvangen aantal weerspiegelt.
                db.execute(
                    "DELETE FROM mutaties WHERE bestelling_id = ? AND product_id = ?",
                    (bestelling_id, regel["product_id"]),
                )
                if aantal_ontvangen > 0:
                    db.execute(
                        """INSERT INTO mutaties
                           (product_id, type, aantal, datum, naam, gebruiker_id, opmerking, bestelling_id)
                           VALUES (?, 'in', ?, ?, ?, ?, ?, ?)""",
                        (
                            regel["product_id"],
                            aantal_ontvangen,
                            now_str(),
                            naam,
                            gebruiker_id,
                            "Ontvangen uit bestelling (aangepast)"
                            if was_al_ontvangen
                            else "Ontvangen uit bestelling",
                            bestelling_id,
                        ),
                    )

            # Producten die niet oorspronkelijk besteld waren, maar wel met
            # deze levering zijn meegekomen (bijv. de leverancier stuurde
            # spontaan iets extra's mee, of iets vergeten te bestellen).
            nieuwe_product_ids = request.form.getlist("nieuw_product_id", type=int)
            nieuwe_aantallen = request.form.getlist("nieuw_aantal")
            bestaande_product_ids = {r["product_id"] for r in regels}
            al_toegevoegd = set()
            aantal_extra = 0
            for product_id, waarde in zip(nieuwe_product_ids, nieuwe_aantallen):
                if product_id in bestaande_product_ids or product_id in al_toegevoegd:
                    continue
                al_toegevoegd.add(product_id)
                try:
                    aantal_besteleenheden = max(0, int(waarde))
                except ValueError:
                    aantal_besteleenheden = 0
                if aantal_besteleenheden <= 0:
                    continue
                product = db.execute(
                    "SELECT * FROM producten WHERE id = ?", (product_id,)
                ).fetchone()
                if product is None:
                    continue
                aantal_ontvangen = naar_voorraadeenheden(aantal_besteleenheden, product)

                db.execute(
                    """INSERT INTO bestelregels
                       (bestelling_id, product_id, aantal_besteld, aantal_ontvangen, manco)
                       VALUES (?, ?, 0, ?, 0)""",
                    (bestelling_id, product_id, aantal_ontvangen),
                )
                db.execute(
                    "UPDATE producten SET voorraad = voorraad + ? WHERE id = ?",
                    (aantal_ontvangen, product_id),
                )
                nieuwe_voorraad = product["voorraad"] + aantal_ontvangen
                op_de_tv.append(werk_uitverkocht_bij(db, product_id, product["voorraad"], nieuwe_voorraad))
                gedeactiveerd = verwerk_auto_inactief(db, product_id, nieuwe_voorraad)
                if gedeactiveerd:
                    gedeactiveerde_namen.append(gedeactiveerd)
                db.execute(
                    """INSERT INTO mutaties
                       (product_id, type, aantal, datum, naam, gebruiker_id, opmerking, bestelling_id)
                       VALUES (?, 'in', ?, ?, ?, ?, ?, ?)""",
                    (
                        product_id,
                        aantal_ontvangen,
                        now_str(),
                        naam,
                        gebruiker_id,
                        "Extra meegekomen bij bestelling (niet oorspronkelijk besteld)",
                        bestelling_id,
                    ),
                )
                aantal_extra += 1

            melding_extra = f", {aantal_extra} extra product(en) toegevoegd" if aantal_extra else ""
            melding_manco = f", {aantal_manco} product(en) manco" if aantal_manco else ""
            if was_al_ontvangen:
                db.commit()
                flash(f"Bestelling aangepast en voorraad bijgewerkt{melding_extra}{melding_manco}.", "success")
            else:
                db.execute(
                    "UPDATE bestellingen SET status = 'ontvangen', ontvangen_op = ? WHERE id = ?",
                    (now_str(), bestelling_id),
                )
                db.commit()
                flash(f"Bestelling ingeboekt en voorraad bijgewerkt{melding_extra}{melding_manco}.", "success")
            for naam_gedeactiveerd in gedeactiveerde_namen:
                flash(f"'{naam_gedeactiveerd}' is automatisch op inactief gezet (voorraad op 0).", "warning")
            if melding := tv_melding(op_de_tv):
                flash(melding, "success")
            return redirect(url_for("bestellijst"))

        beschikbare_producten = db.execute(
            """SELECT * FROM producten WHERE actief = 1
               AND id NOT IN (SELECT product_id FROM bestelregels WHERE bestelling_id = ?)
               ORDER BY categorie, naam""",
            (bestelling_id,),
        ).fetchall()

        return render_template(
            "inboeken.html",
            bestelling=bestelling,
            regels=regels,
            beschikbare_producten=beschikbare_producten,
        )

    @app.route("/bestellingen/<int:bestelling_id>/verwijderen", methods=["POST"])
    def bestelling_verwijderen(bestelling_id):
        db = get_db()
        bestelling = db.execute(
            "SELECT * FROM bestellingen WHERE id = ?", (bestelling_id,)
        ).fetchone()
        if bestelling is None:
            flash("Bestelling niet gevonden.", "error")
            return redirect(url_for("bestellijst"))

        regels = db.execute(
            """SELECT br.*, p.voorraad AS product_voorraad
               FROM bestelregels br JOIN producten p ON p.id = br.product_id
               WHERE br.bestelling_id = ?""",
            (bestelling_id,),
        ).fetchall()
        gedeactiveerde_namen = []
        op_de_tv = []
        for regel in regels:
            ontvangen = regel["aantal_ontvangen"] or 0
            if ontvangen > 0:
                db.execute(
                    "UPDATE producten SET voorraad = voorraad - ? WHERE id = ?",
                    (ontvangen, regel["product_id"]),
                )
                nieuwe_voorraad = regel["product_voorraad"] - ontvangen
                op_de_tv.append(
                    werk_uitverkocht_bij(db, regel["product_id"], regel["product_voorraad"], nieuwe_voorraad)
                )
                gedeactiveerd = verwerk_auto_inactief(db, regel["product_id"], nieuwe_voorraad)
                if gedeactiveerd:
                    gedeactiveerde_namen.append(gedeactiveerd)

        db.execute("DELETE FROM mutaties WHERE bestelling_id = ?", (bestelling_id,))
        db.execute("DELETE FROM bestellingen WHERE id = ?", (bestelling_id,))
        db.commit()
        flash(f"Bestelling #{bestelling_id} verwijderd.", "success")
        for naam_gedeactiveerd in gedeactiveerde_namen:
            flash(f"'{naam_gedeactiveerd}' is automatisch op inactief gezet (voorraad op 0).", "warning")
        if melding := tv_melding(op_de_tv):
            flash(melding, "success")
        return redirect(url_for("bestellijst"))

    # ---------- Meldingen (QR-scans van bezoekers, verbruiksvoorwerpen) ----------

    @app.route("/bestellingen/<int:bestelling_id>/pdf")
    def bestelling_pdf_route(bestelling_id):
        """De bestelling voor de leverancier als pdf: met het klantnummer en per product het aantal besteleenheden."""
        gegevens = bestelling_gegevens(get_db(), bestelling_id)
        if gegevens is None:
            flash("Deze bestelling bestaat niet (meer).", "error")
            return redirect(url_for("bestellijst"))
        lev = gegevens["leverancier"]
        naam = "".join(c for c in (lev["naam"] if lev else "").lower().replace(" ", "-") if c.isalnum() or c == "-")
        return Response(
            bestelling_pdf(gegevens),
            mimetype="application/pdf",
            headers={"Content-Disposition": f"attachment; filename=bestelling-{bestelling_id}{'-' + naam if naam else ''}.pdf"},
        )

    @app.route("/bestellingen")
    def bestellingen_overzicht():
        """Alle bestellingen, ook de ontvangen: die blijven bewaard. Bovenaan per leverancier wat er nog niet geleverd is
        (zie manco.py), daaronder de bestellingen met per bestelling wat er besteld en binnengekomen is."""
        db = get_db()
        status = request.args.get("status", "")
        pagina = max(1, request.args.get("pagina", 1, type=int))
        per_pagina = 25
        voorwaarde, waarden = ("WHERE status = ?", [status]) if status in ("besteld", "ontvangen") else ("", [])
        totaal = db.execute(f"SELECT COUNT(*) FROM bestellingen {voorwaarde}", waarden).fetchone()[0]
        bestellingen = db.execute(
            f"""SELECT b.*, l.naam AS leverancier_naam FROM bestellingen b LEFT JOIN leveranciers l ON l.id = b.leverancier_id
                {voorwaarde.replace('status', 'b.status')} ORDER BY b.id DESC LIMIT ? OFFSET ?""",
            [*waarden, per_pagina, (pagina - 1) * per_pagina],
        ).fetchall()
        regels = regels_per_bestelling(db, [b["id"] for b in bestellingen])
        return render_template(
            "bestellingen.html",
            bestellingen=[(b, regels.get(b["id"], [])) for b in bestellingen],
            manco_per_leverancier=manco.per_leverancier(db),
            status=status,
            pagina=pagina,
            paginas=max(1, -(-totaal // per_pagina)),
            totaal=totaal,
        )

    @app.route("/bestellijst/manco/<int:product_id>/afhandelen", methods=["POST"])
    def manco_afhandelen(product_id):
        """'Niet meer nodig': wat er van dit product niet geleverd is, hoeft niet meer besteld te worden."""
        manco.handel_af(get_db(), product_id)
        flash("Het niet geleverde komt niet meer terug op de bestellijst.", "success")
        return redirect(request.referrer or url_for("bestellijst"))

    @app.route("/bestellijst/meldingen/product/<int:product_id>/afhandelen", methods=["POST"])
    def bestellijst_melding_product_afhandelen(product_id):
        """Handelt in één keer alle openstaande QR-scan-meldingen voor dit
        product af (er kunnen er meerdere zijn -- 'x keer gemeld')."""
        db = get_db()
        db.execute(
            """UPDATE bestellijst_meldingen
               SET afgehandeld = 1, afgehandeld_door = ?, afgehandeld_op = ?
               WHERE product_id = ? AND afgehandeld = 0""",
            (session.get("gebruiker_naam"), now_str(), product_id),
        )
        db.commit()
        flash("Melding(en) afgehandeld.", "success")
        return redirect(url_for("bestellijst"))

    @app.route("/bestellijst/meldingen/<int:melding_id>/afhandelen", methods=["POST"])
    def bestellijst_melding_afhandelen(melding_id):
        db = get_db()
        db.execute(
            """UPDATE bestellijst_meldingen
               SET afgehandeld = 1, afgehandeld_door = ?, afgehandeld_op = ?
               WHERE id = ?""",
            (session.get("gebruiker_naam"), now_str(), melding_id),
        )
        db.commit()
        flash("Melding afgehandeld.", "success")
        return redirect(url_for("bestellijst"))
