"""Feesten (Agenda > Feesten, 2.30.0): per feest één pagina met de dia's, de acties, de bardienst, de taken en de bestelling,
en achteraf hoe het ging. Alleen voor beheerders; het rekenwerk staat in feesten.py."""

from datetime import date, datetime

from flask import flash, redirect, render_template, request, session, url_for

import eigen_taken
import feesten
import kiosk_momenten
import mail
from database import get_db
from evenementen import gekozen_groep, groep_voor, lees_personen, per_persoon, schoon_groep
from helpers import KIOSK_TIJD_PATROON, komma
from helpers.tijd import datum_lang, vandaag_amsterdam
from productkaart import KEUKEN_CATEGORIE
from voorspelling.basis import gewone_groottes

MAX_NOTITIE = 2000
MAX_JAREN = 2  # een feest over meer dan twee jaar (of zo lang geleden) is een typefout in het jaartal


def _datum(tekst):
    try:
        return date.fromisoformat((tekst or "").strip())
    except ValueError:
        return None


def _formulier(vandaag):
    """De naam, de dag en de tijden uit het formulier: ((naam, datum, begin, einde), foutmelding)."""
    naam = " ".join((request.form.get("naam") or "").split())[:80]
    datum = _datum(request.form.get("datum"))
    fout = None
    if not naam:
        fout = "Geef het feest een naam, bijvoorbeeld 'Carnaval'."
    elif datum is None:
        fout = "Kies de dag van het feest."
    elif abs((datum - vandaag).days) > MAX_JAREN * 366:
        fout = f"Klopt het jaartal? Je koos {datum.day}-{datum.month}-{datum.year}."
    return (naam, datum, feesten.schoon_tijd(request.form.get("begin")), feesten.schoon_tijd(request.form.get("einde"))), fout


def _kies(naam, uit):
    """Het nummer uit een keuzelijst van het formulier, als het ook echt in de lijst staat; anders None."""
    try:
        nummer = int(request.form.get(naam) or 0)
    except ValueError:
        return None
    return nummer if nummer in uit else None


def _mail_taken(db, feest, taak_ids, terug):
    """Eén mail per persoon met al zijn taken voor dit feest (niet aan wie ze klaarzet)."""
    per_persoon = {}
    for taak in (eigen_taken.vind_taak(db, t) for t in taak_ids):
        for mens in taak["mensen"]:
            per_persoon.setdefault(mens["id"], []).append(taak)
    wie = session.get("gebruiker_naam")
    for gebruiker_id, taken in per_persoon.items():
        gebruiker = db.execute("SELECT naam, email FROM gebruikers WHERE id = ?", (gebruiker_id,)).fetchone()
        if not gebruiker or not gebruiker["email"] or gebruiker["naam"] == wie:
            continue
        datum = feesten.datum_van(feest)
        regels = [f"{wie or 'Iemand'} heeft {'een taak' if len(taken) == 1 else 'taken'} voor je klaargezet voor {feest['naam']} "
                  f"op {datum_lang(datum)}:", ""]
        for t in taken:
            uiterlijk = f" (uiterlijk {t['deadline'][8:10]}-{t['deadline'][5:7]})" if t["deadline"] else ""
            regels.append(f"- {t['titel']}{uiterlijk}")
        regels += ["", f"Je ziet ze bij 'Wat moet er nu?' op {terug}"]
        mail.stuur_mail(f"Taken voor {feest['naam']}", "\n".join(regels), naar=gebruiker["email"])


def register_routes(app):
    def _naar(feest_id, anker=""):
        return redirect(url_for("feest_detail", evenement_id=feest_id) + (f"#{anker}" if anker else ""))

    def _feest(evenement_id):
        """Het feest, of None met een melding als het er niet (meer) is."""
        feest = feesten.vind(get_db(), evenement_id)
        if feest is None or feest["soort"] == "rustig":
            flash("Dat feest staat er niet (meer).", "error")
            return None
        return feest

    def _voorbeelden(db, vandaag, behalve=None):
        """De feesten die geweest zijn, om op te lijken."""
        return [f for f in feesten.geweest(db, vandaag) if f["id"] != behalve]

    # ---------- Het overzicht ----------

    @app.route("/feesten")
    def feesten_overzicht():
        db = get_db()
        vandaag = vandaag_amsterdam()
        return render_template(
            "feesten.html",
            komend=[
                {"feest": f, "datum": feesten.datum_van(f), "dagen": (feesten.datum_van(f) - vandaag).days,
                 "onderdelen": feesten.onderdelen(db, f)}
                for f in feesten.komend(db, vandaag)
            ],
            geweest=[{"feest": f, "datum": feesten.datum_van(f)} for f in feesten.geweest(db, vandaag)],
        )

    @app.route("/feesten/omzet")
    def feesten_omzet():
        """De omzet van de feesten die geweest zijn, voor de lijst (apart opgehaald: dit rekent met het voorspelmodel)."""
        db = get_db()
        bedragen = feesten.omzetten(db, feesten.geweest(db, vandaag_amsterdam()))
        return render_template("_feesten_omzet.html", bedragen={str(k): komma(v, 0) for k, v in bedragen.items()})

    # ---------- Klaarzetten ----------

    @app.route("/feesten/nieuw", methods=["GET", "POST"])
    def feest_nieuw():
        """Een nieuw feest, of (voor=) een evenement dat er al staat aanvullen. Met van= lijkt het op een eerder feest: dan
        gaan de dia's, de acties en de taken daarvan mee."""
        db = get_db()
        vandaag = vandaag_amsterdam()
        bestaand = feesten.vind(db, request.values.get("voor", type=int))
        if bestaand is not None and (bestaand["soort"] == "rustig" or bestaand["datum"] < vandaag.isoformat()):
            bestaand = None
        eerder = _voorbeelden(db, vandaag, bestaand["id"] if bestaand else None)
        van = request.values.get("van", type=int)
        voorbeeld = next((f for f in eerder if f["id"] == van), None)
        mappen = [u for u in feesten.mappen_bij(db, voorbeeld) if u["dias"]] if voorbeeld else []
        if request.method == "POST":
            (naam, datum, begin, einde), fout = _formulier(vandaag)
            if fout is None and datum < vandaag:
                fout = "Die dag is al geweest. Een evenement van eerder zet je op de agenda."
            if fout:
                flash(fout, "error")
            else:
                dubbel = feesten.zelfde_feest(db, naam, datum)
                if dubbel and not (bestaand and dubbel["id"] == bestaand["id"]):
                    flash(f"{naam} op {datum.day}-{datum.month} staat er al.", "warning")
                    return _naar(dubbel["id"])
                map_id = _kies("dias", {u["map"]["id"] for u in mappen})
                feest_id, klaar = feesten.maak(
                    db, naam, datum, begin, einde, session.get("gebruiker_naam"), session["gebruiker_id"],
                    groep=groep_voor(db, naam, gekozen_groep(request.form)), feest_id=bestaand["id"] if bestaand else None,
                    voorbeeld=voorbeeld, dias_uit=feesten.map_van(db, map_id), met_map=request.form.get("dias") != "geen",
                    acties=bool(request.form.get("acties")), taken=bool(request.form.get("taken")), vandaag=vandaag,
                )
                if "personen" in request.form:
                    db.execute("UPDATE evenementen SET personen = ? WHERE id = ?", (lees_personen(request.form["personen"]), feest_id))
                    db.commit()
                wat = f": {', '.join(klaar[:-1])}{' en ' if klaar[:-1] else ''}{klaar[-1]}" if klaar else ""
                flash(f"{naam} staat klaar{wat}.", "success")
                if map_id:
                    flash("Loop de dia's nog even na: in de teksten en de plaatjes kan een oude tijd, datum of prijs staan.", "warning")
                return _naar(feest_id)
        return render_template(
            "feest_nieuw.html",
            bestaand=bestaand,
            eerder=eerder,
            voorbeeld=voorbeeld,
            toen=feesten.bekende_tijden(db, voorbeeld) if voorbeeld else (None, None),
            mappen=mappen,
            acties=feesten.acties_van(db, voorbeeld["id"]) if voorbeeld else [],
            taken=feesten.taken_van(db, voorbeeld["id"]) if voorbeeld else [],
            vandaag=vandaag.isoformat(),
            ingevuld=request.values,
        )

    # ---------- De pagina van één feest ----------

    @app.route("/feesten/<int:evenement_id>")
    def feest_detail(evenement_id):
        feest = _feest(evenement_id)
        if feest is None:
            return redirect(url_for("feesten_overzicht"))
        db = get_db()
        vandaag = vandaag_amsterdam()
        datum = feesten.datum_van(feest)
        voorbeeld = feesten.vind(db, feest["voorbeeld_id"])
        map_ = feesten.map_van(db, feest["map_id"])
        dias = feesten.dias_van(db, feest["map_id"]) if map_ else []
        geweest = datum < vandaag
        return render_template(
            "feest.html",
            feest=feest,
            datum=datum,
            dagen=(datum - vandaag).days,
            geweest=geweest,
            onderdelen=feesten.onderdelen(db, feest),
            niet_nodig=feesten.niet_nodig(feest),
            venster=feesten.tv_venster(datum, *feesten.tijden(feest)),
            voorbeeld=voorbeeld,
            eerder=_voorbeelden(db, vandaag, feest["id"]),
            per_persoon=feesten.verhouding_mensen(feest, voorbeeld) is not None,
            drukte=feesten.DRUKTE_PER_PERSOON if feesten.verhouding_mensen(feest, voorbeeld) else feesten.DRUKTE,
            gewoon_feest=gewone_groottes(db)["druk"][0],
            map=map_,
            map_status=kiosk_momenten.map_status(map_) if map_ else None,
            dias=[{"dia": d, "let_op": feesten.let_op(d) if voorbeeld and not geweest else None} for d in dias],
            mappen_vrij=[u for u in feesten.mappen_bij(db, feest) if u["map"]["id"] != feest["map_id"]],
            mappen_kopie=feesten.mappen_met_dias(db, feest["map_id"]),
            acties=feesten.acties_van(db, feest["id"]),
            actie_producten=db.execute(
                "SELECT id, naam, categorie FROM producten WHERE actief = 1 ORDER BY categorie COLLATE NOCASE, naam COLLATE NOCASE"
            ).fetchall(),
            bardiensten=feesten.bardiensten_van(db, feest),
            diensten_voorstel=feesten.voorgestelde_diensten(db, feest, voorbeeld),
            taken=feesten.taken_van(db, feest["id"]),
            taken_voorstel=[] if geweest else feesten.standaard_taken(db, feest),
            mensen=eigen_taken.toewijsbare_gebruikers(db),
            vandaag=vandaag.isoformat(),
        )

    @app.route("/feesten/<int:evenement_id>/wijzigen", methods=["POST"])
    def feest_wijzigen(evenement_id):
        feest = _feest(evenement_id)
        if feest is None:
            return redirect(url_for("feesten_overzicht"))
        db = get_db()
        vandaag = vandaag_amsterdam()
        (naam, datum, begin, einde), fout = _formulier(vandaag)
        if fout:
            flash(fout, "error")
            return _naar(evenement_id)
        diensten = len(feesten.bardiensten_van(db, feest)) if datum.isoformat() != feest["datum"] else 0
        feesten.wijzig(db, feest, naam, datum, begin, einde, schuif_mee=bool(request.form.get("schuif_mee")), vandaag=vandaag)
        # Wie hier opslaat, is met het feest bezig (feesten.is_klaargezet).
        db.execute("UPDATE evenementen SET klaargezet = 1 WHERE id = ?", (evenement_id,))
        if "groep" in request.form:
            db.execute("UPDATE evenementen SET groep = ?, personen = ? WHERE id = ?",
                       (schoon_groep(db, gekozen_groep(request.form)), lees_personen(request.form.get("personen"), feest), evenement_id))
        db.commit()
        flash("Opgeslagen." + (" De dia's, de acties en de taken die nog open staan, zijn mee verschoven."
                               if request.form.get("schuif_mee") and (datum.isoformat(), begin, einde)
                               != (feest["datum"], feest["begin_tijd"], feest["eind_tijd"]) else ""), "success")
        if diensten:
            oud = feesten.datum_van(feest)
            flash(f"De bardienst van {oud.day}-{oud.month} staat nog op die dag. Zet hem zo nodig over bij Kantine-tv, Bardienst.", "warning")
        return _naar(evenement_id)

    @app.route("/feesten/<int:evenement_id>/verwijderen", methods=["POST"])
    def feest_verwijderen(evenement_id):
        feest = feesten.verwijder(get_db(), evenement_id)
        if feest is None:
            flash("Dat feest staat er niet (meer).", "error")
        else:
            flash(f"{feest['naam']} is weggehaald."
                  + (" De dia's staan nog bij Kantine-tv, Dia's, in een map die uit staat." if feest["map_id"] else ""), "success")
        return redirect(url_for("feesten_overzicht"))

    @app.route("/feesten/<int:evenement_id>/bijwerken", methods=["POST"])
    def feest_bijwerken(evenement_id):
        """De kleine dingen van een feest: de notities, waar het op lijkt en hoe druk het wordt, of een onderdeel dat dit
        feest niet nodig heeft."""
        feest = _feest(evenement_id)
        if feest is None:
            return redirect(url_for("feesten_overzicht"))
        db = get_db()
        if "notitie" in request.form:
            notitie = (request.form.get("notitie") or "").replace("\r\n", "\n").strip()[:MAX_NOTITIE]
            db.execute("UPDATE evenementen SET notitie = ? WHERE id = ?", (notitie or None, evenement_id))
            db.commit()
            flash("Notitie opgeslagen. Je ziet hem terug als je dit feest nog een keer klaarzet.", "success")
            return _naar(evenement_id, "notitie")
        if request.form.get("onderdeel") in feesten.ONDERDELEN:
            onderdeel = request.form["onderdeel"]
            feesten.zet_nodig(db, feest, onderdeel, request.form.get("nodig") == "1")
            return _naar(evenement_id, onderdeel)
        eerder = {f["id"] for f in _voorbeelden(db, vandaag_amsterdam(), evenement_id)}
        db.execute("UPDATE evenementen SET voorbeeld_id = ?, drukte = ? WHERE id = ?",
                   (_kies("voorbeeld", eerder), _kies("drukte", feesten.DRUKTE) or 100, evenement_id))
        db.commit()
        return _naar(evenement_id, "bestellen")

    # ---------- De onderdelen ----------

    @app.route("/feesten/<int:evenement_id>/dias", methods=["POST"])
    def feest_dias(evenement_id):
        """Waar de dia's van dit feest staan. keuze: 'leeg' (een nieuwe map), 'map:<id>' (een map die er al is) of 'kopie:<id>'
        (de dia's van een andere map overnemen)."""
        feest = _feest(evenement_id)
        if feest is None:
            return redirect(url_for("feesten_overzicht"))
        db = get_db()
        soort, _, nummer = (request.form.get("keuze") or "").partition(":")
        m = feesten.map_van(db, int(nummer)) if nummer.isdigit() else None
        if soort == "leeg":
            feesten.eigen_map(db, feest)
            db.commit()
            flash("Er is een map voor de dia's. Die draait alleen tijdens het feest.", "success")
        elif soort == "map" and m:
            feesten.koppel_map(db, feest, m)
            flash(f"De dia's van '{m['naam']}' horen nu bij dit feest.", "success")
        elif soort == "kopie" and m:
            aantal = feesten.neem_dias_over(db, feest, m)
            flash(f"{aantal} {'dia' if aantal == 1 else 'dia' + chr(39) + 's'} overgenomen uit '{m['naam']}'. Loop ze nog even na: "
                  "in de teksten en de plaatjes kan een oude tijd, datum of prijs staan.", "success")
        else:
            flash("Kies waar de dia's vandaan komen.", "error")
            return _naar(evenement_id)
        return _naar(evenement_id, "dias")

    @app.route("/feesten/<int:evenement_id>/actie", methods=["POST"])
    def feest_actie(evenement_id):
        feest = _feest(evenement_id)
        if feest is None:
            return redirect(url_for("feesten_overzicht"))
        db = get_db()
        product = db.execute("SELECT id, naam FROM producten WHERE id = ? AND actief = 1", (request.form.get("product_id", type=int) or 0,)).fetchone()
        if product is None:
            flash("Kies een product voor de actie.", "error")
            return _naar(evenement_id)
        tekst = " ".join((request.form.get("tekst") or "").split())[:120] or None
        feesten.voeg_actie_toe(db, evenement_id, product["id"], tekst, *feesten.tv_venster(feesten.datum_van(feest), *feesten.tijden(feest)))
        db.commit()
        flash(f"De actie met {product['naam']} staat klaar en komt alleen tijdens het feest op het prijzenscherm.", "success")
        return _naar(evenement_id, "acties")

    @app.route("/feesten/<int:evenement_id>/bardienst", methods=["POST"])
    def feest_bardienst(evenement_id):
        """Een of meer diensten op de dag van het feest; een regel zonder namen telt niet mee. Bij een fout gaat de pagina naar
        boven, waar de melding staat."""
        feest = _feest(evenement_id)
        if feest is None:
            return redirect(url_for("feesten_overzicht"))
        db = get_db()
        toegevoegd, goed = 0, True
        for start, eind, namen in zip(*(request.form.getlist(veld) for veld in ("start", "eind", "namen"))):
            namen = " ".join(namen.split())[:120]
            if not namen:
                continue
            if not (KIOSK_TIJD_PATROON.match(start.strip()) and KIOSK_TIJD_PATROON.match(eind.strip())):
                flash(f"De dienst van {namen} is niet opgeslagen: vul een begin en een einde in.", "error")
                goed = False
                continue
            feesten.voeg_dienst_toe(db, feest, start.strip(), eind.strip(), namen)
            toegevoegd += 1
        db.commit()
        if toegevoegd:
            flash(f"{'De bardienst staat' if toegevoegd == 1 else str(toegevoegd) + ' bardiensten staan'} erbij.", "success")
        elif goed:
            flash("Vul in wie er bardienst heeft.", "error")
        return _naar(evenement_id, "bardienst" if toegevoegd and goed else "")

    @app.route("/feesten/<int:evenement_id>/taken", methods=["POST"])
    def feest_taken(evenement_id):
        """De aangevinkte standaardtaken (kies = het nummer van de regel) en een eigen taak, elk met een persoon en een datum."""
        feest = _feest(evenement_id)
        if feest is None:
            return redirect(url_for("feesten_overzicht"))
        db = get_db()
        mensen = {g["id"] for g in eigen_taken.toewijsbare_gebruikers(db)}
        voorstel = feesten.standaard_taken(db, feest)
        regels = [(str(i), v["titel"], v["soort"]) for i, v in enumerate(voorstel) if str(i) in request.form.getlist("kies")
                  and request.form.get(f"titel_{i}") == v["titel"]]
        eigen = " ".join((request.form.get("titel_eigen") or "").split())[:120]
        if eigen:
            regels.append(("eigen", eigen, eigen_taken.SOORT_EIGEN))
        gemaakt = []
        for nummer, titel, soort in regels:
            wie = _kies(f"wie_{nummer}", mensen) or session["gebruiker_id"]
            taak_id = feesten.zet_taak(db, evenement_id, feest["naam"], feesten.datum_van(feest), titel, soort,
                                       _datum(request.form.get(f"datum_{nummer}")), [wie], False, session.get("gebruiker_naam"))
            if taak_id:
                gemaakt.append(taak_id)
        if gemaakt:
            _mail_taken(db, feest, gemaakt, url_for("dashboard", _external=True))
            flash(f"{'De taak staat' if len(gemaakt) == 1 else str(len(gemaakt)) + ' taken staan'} klaar, "
                  "bij 'Wat moet er nu?' van wie ze doet.", "success")
            return _naar(evenement_id, "taken")
        flash("Vink een taak aan of typ er zelf een.", "error")
        return _naar(evenement_id)

    @app.route("/feesten/<int:evenement_id>/weg", methods=["POST"])
    def feest_weg(evenement_id):
        """Eén actie, dienst of taak van dit feest weghalen."""
        feest = _feest(evenement_id)
        if feest is None:
            return redirect(url_for("feesten_overzicht"))
        db = get_db()
        soorten = {
            "actie": ("kiosk_acties", feesten.acties_van(db, evenement_id), "acties", "De actie is weg."),
            "dienst": ("kiosk_bardiensten", feesten.bardiensten_van(db, feest), "bardienst", "De bardienst is weg."),
            "taak": ("taken", feesten.taken_van(db, evenement_id), "taken", "De taak is weg."),
        }
        if request.form.get("soort") not in soorten:
            return _naar(evenement_id)
        tabel, rijen, anker, melding = soorten[request.form["soort"]]
        nummer = request.form.get("nummer", type=int)
        if nummer in {r["id"] for r in rijen}:
            db.execute(f"DELETE FROM {tabel} WHERE id = ?", (nummer,))
            db.commit()
            flash(melding, "success")
        else:
            flash("Dat stond er al niet meer.", "error")
        return _naar(evenement_id, anker)

    # ---------- Bestellen en het resultaat: rekenen met het voorspelmodel, dus na het laden ----------

    @app.route("/feesten/<int:evenement_id>/bestellen")
    def feest_bestellen(evenement_id):
        db = get_db()
        feest = feesten.vind(db, evenement_id)
        if feest is None:
            return ""
        return render_template("_feest_bestellen.html", feest=feest, plan=feesten.bestelplan(db, feest))

    @app.route("/feesten/<int:evenement_id>/op-de-bestellijst", methods=["POST"])
    def feest_op_bestellijst(evenement_id):
        feest = _feest(evenement_id)
        if feest is None:
            return redirect(url_for("feesten_overzicht"))
        db = get_db()
        bekend = {r["id"] for r in db.execute("SELECT id FROM producten WHERE actief = 1 AND categorie != ?", (KEUKEN_CATEGORIE,)).fetchall()}
        aantallen = {}
        for veld, waarde in request.form.items():
            nummer = veld[len("aantal_"):]
            if veld.startswith("aantal_") and nummer.isdigit() and int(nummer) in bekend and waarde.strip().isdigit():
                aantallen[int(nummer)] = int(waarde)
        aantal = feesten.zet_op_bestellijst(db, feest, aantallen, session.get("gebruiker_naam"), session.get("gebruiker_id"))
        flash(f"{aantal} {'product staat' if aantal == 1 else 'producten staan'} op de bestellijst voor {feest['naam']}. "
              "Loop de lijst na en bestel op tijd." if aantal else "Er hoeft niets extra's op de bestellijst voor dit feest.", "success")
        return _naar(evenement_id, "bestellen")

    @app.route("/feesten/<int:evenement_id>/resultaat")
    def feest_resultaat(evenement_id):
        db = get_db()
        feest = feesten.vind(db, evenement_id)
        if feest is None:
            return ""
        voorbeeld = feesten.vind(db, feest["voorbeeld_id"])
        uitkomst = feesten.resultaat(db, feest)
        vorig = feesten.resultaat(db, voorbeeld) if voorbeeld and uitkomst else None
        return render_template(
            "_feest_resultaat.html",
            feest=feest,
            datum=feesten.datum_van(feest),
            uitkomst=uitkomst,
            voorbeeld=voorbeeld,
            vorig=vorig,
            persoon=per_persoon(db, feest, uitkomst["omzet"]) if uitkomst else None,
            persoon_toen=per_persoon(db, voorbeeld, vorig["omzet"]) if vorig else None,
            top=feesten.TOP,
            nog_bezig=feesten.datum_van(feest) >= datetime.now().date(),
        )
