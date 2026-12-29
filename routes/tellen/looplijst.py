"""De looplijst: product voor product tellen, in je eigen looproute (zie looproute.py), met controlescherm."""

from flask import flash, redirect, render_template, request, session, url_for

import verwisseld
from database import get_db
from helpers import now_str
from looproute import indeling, plaats, tel_producten
from looproute import lijsten as loop_lijsten
from voorspelling import (
    telling_ver_van_verwachting,
    verwachte_verkoop_sinds_telling,
    verwachte_voorraad,
)
from routes.tellen.looplijst_opslag import AFGEBROKEN, loop_bewaren, loop_bijwerken, loop_wissen
from routes.tellen.nalopen import nalopen_nodig
from routes.tellen.verwerken import signaleer_afwijkende_telling, verwerk_telling


def register_routes(app):
    @app.route("/tellen/lopen/starten")
    def tellen_lopen_starten():
        db = get_db()
        if nalopen_nodig(db):  # eerst: op welke dagen is er sinds de vorige telling verkocht? (2.31.0)
            return redirect(url_for("tellen_dagen", verder="lopen"))
        loop_wissen(db)
        return redirect(url_for("tellen_lopen"))

    @app.route("/tellen/lopen/afbreken", methods=["POST"])
    def tellen_lopen_afbreken():
        """Een lopende of onderbroken looplijst afbreken: er wordt niets opgeslagen, ook niet wat er in de app of op een
        ander toestel al geteld was (die merken dat bij de volgende stap)."""
        loop_wissen(get_db())
        flash("Looplijst afgebroken, er is niets opgeslagen.", "success")
        return redirect(url_for("tellen"))

    @app.route("/tellen/lopen/hervatten")
    def tellen_lopen_hervatten():
        """Pakt een onderbroken looplijst weer op waar je was (ook als je in de app of op een ander toestel telde)."""
        db = get_db()
        if loop_bijwerken(db):
            flash(AFGEBROKEN, "warning")
            return redirect(url_for("tellen"))
        if session.get("loop_review") is None and "loop_fase" not in session:
            flash("Er is geen looplijst om mee verder te gaan.", "error")
            return redirect(url_for("tellen"))
        if session.get("loop_review") is not None:
            return redirect(url_for("tellen_lopen_controleren"))
        return redirect(url_for("tellen_lopen"))

    @app.route("/tellen/lopen", methods=["GET", "POST"])
    def tellen_lopen():
        db = get_db()
        producten = tel_producten(db)
        if not producten:
            flash("Geen actieve producten om te tellen.", "error")
            return redirect(url_for("tellen"))
        lijsten = loop_lijsten(indeling(db, producten))  # per plek wat daar staat, op volgorde van de looproute

        # De bewaarde stand is de waarheid: pak die op (sessie kwijt, of in de app of op een ander toestel verder
        # geteld), en is de looplijst daar intussen afgebroken of opgeslagen, dan stopt hij hier ook.
        if loop_bijwerken(db):
            flash(AFGEBROKEN, "warning")
            return redirect(url_for("tellen"))
        if session.get("loop_review") is not None:
            return redirect(url_for("tellen_lopen_controleren"))

        if request.method == "POST":
            actie = request.form.get("actie", "volgende")
            if actie == "stoppen":
                loop_wissen(db)
                flash("Looplijst afgebroken, er is niets opgeslagen.", "error")
                return redirect(url_for("tellen"))

            fase = session.get("loop_fase", "bar")
            index = plaats(lijsten[fase], session.get("loop_product"), session.get("loop_index", 0))
            # Het product dat op dit scherm stond: de stand kan intussen in de app of op een ander toestel verder zijn,
            # en dan hoort het aantal toch bij dit product. Ook als het daar net uit de looproute is gehaald.
            getoond = request.form.get("product_id", type=int)
            if getoond is None:
                getoond = lijsten[fase][index]["id"]
            elif any(p["id"] == getoond for p in producten):
                fase = "hok" if request.form.get("fase") == "hok" else "bar"
                index = plaats(lijsten[fase], getoond, index)
            else:
                getoond = None  # telt intussen niet meer mee: het aantal hoort dan nergens bij
            bar_waarden = session.get("loop_bar", {})
            hok_waarden = session.get("loop_hok", {})
            huidige_dict = bar_waarden if fase == "bar" else hok_waarden

            if getoond is not None:
                waarde = request.form.get("geteld", "").strip()
                if waarde != "":
                    huidige_dict[str(getoond)] = waarde
                else:
                    huidige_dict.pop(str(getoond), None)

            if actie == "pauzeren":
                # Wat er is ingevuld bewaren en later verder: de stand blijft staan.
                session["loop_fase"] = fase
                session["loop_index"] = index
                session["loop_product"] = lijsten[fase][index]["id"]
                session["loop_bar"] = bar_waarden
                session["loop_hok"] = hok_waarden
                session.modified = True
                loop_bewaren(db)
                flash("Looplijst gepauzeerd. Je kunt later op deze pagina doorgaan waar je was.", "success")
                return redirect(url_for("tellen"))

            if actie == "vorige":
                index -= 1
                if index < 0:
                    if fase == "hok":
                        fase = "bar"
                        index = len(lijsten["bar"]) - 1
                    else:
                        index = 0
            else:
                # Is het product van dit scherm net uit de looproute gehaald, dan staat op zijn plaats nu al het volgende.
                if lijsten[fase][index]["id"] == getoond:
                    index += 1
                if index >= len(lijsten[fase]):
                    if fase == "bar":
                        fase = "hok"
                        index = 0
                    else:
                        # Bar en voorraadhok zijn allebei geteld: optellen en
                        # naar het controlescherm, nog niet meteen opslaan.
                        geparsed = optellen(producten, bar_waarden, hok_waarden)
                        if not geparsed:
                            loop_wissen(db)
                            flash("Geen aantallen ingevuld: er is niets geteld.", "error")
                            return redirect(url_for("tellen"))

                        session["loop_review"] = geparsed
                        session["loop_bar"] = bar_waarden
                        session["loop_hok"] = hok_waarden
                        for sleutel in ("loop_fase", "loop_index", "loop_product"):
                            session.pop(sleutel, None)
                        session.modified = True
                        loop_bewaren(db)
                        return redirect(url_for("tellen_lopen_controleren"))

            session["loop_fase"] = fase
            session["loop_index"] = index
            session["loop_product"] = lijsten[fase][index]["id"]
            session["loop_bar"] = bar_waarden
            session["loop_hok"] = hok_waarden
            session.modified = True
            loop_bewaren(db)
            return redirect(url_for("tellen_lopen"))

        fase = session.get("loop_fase", "bar")
        lijst = lijsten[fase]
        index = plaats(lijst, session.get("loop_product"), session.get("loop_index", 0))
        bar_waarden = session.get("loop_bar", {})
        hok_waarden = session.get("loop_hok", {})
        huidig = lijst[index]
        huidige_dict = bar_waarden if fase == "bar" else hok_waarden
        huidige_waarde = huidige_dict.get(str(huidig["id"]), "")
        bar_waarde_hint = bar_waarden.get(str(huidig["id"]), "") if fase == "hok" else None

        stap_nu = (0 if fase == "bar" else len(lijsten["bar"])) + index
        voortgang_percentage = round(stap_nu / (len(lijsten["bar"]) + len(lijsten["hok"])) * 100, 1)

        # Wat er ongeveer in het schap hoort te staan (bar en voorraadhok samen),
        # als hulp om een telfout meteen op te merken. Mag de looplijst nooit stuk maken.
        try:
            verwacht = verwachte_voorraad(
                verwachte_verkoop_sinds_telling(db).get(huidig["id"]), huidig["voorraad"]
            )
        except Exception as fout:
            print(f"[voorspelling] verwachte voorraad mislukt: {fout}")
            verwacht = None

        return render_template(
            "tellen_lopen.html",
            product=huidig,
            verwacht=verwacht,
            index=index,
            totaal=len(lijst),
            fase=fase,
            bar_waarde_hint=bar_waarde_hint,
            huidige_waarde=huidige_waarde,
            voortgang_percentage=voortgang_percentage,
        )

    @app.route("/tellen/lopen/controleren", methods=["GET", "POST"])
    def tellen_lopen_controleren():
        db = get_db()
        if loop_bijwerken(db):
            flash(AFGEBROKEN, "warning")
            return redirect(url_for("tellen"))
        review = session.get("loop_review")
        if not review:
            return redirect(url_for("tellen_lopen") if "loop_fase" in session else url_for("tellen"))

        if request.method == "POST":
            actie = request.form.get("actie", "bevestigen")
            if actie == "annuleren":
                loop_wissen(db)
                flash("Looplijst afgebroken, er is niets opgeslagen.", "error")
                return redirect(url_for("tellen"))

            waarden = {}
            for product_id_str in review:
                tekst = request.form.get(f"totaal_{product_id_str}", "").strip()
                if tekst == "":
                    continue
                try:
                    aantal = int(tekst)
                except ValueError:
                    continue
                if aantal < 0:
                    continue
                waarden[int(product_id_str)] = aantal

            loop_wissen(db)

            telling_id = verwerk_telling(
                db,
                waarden,
                session.get("gebruiker_naam"),
                "Via looplijst geteld (bar + voorraadhok)",
                now_str(),
                session.get("gebruiker_id"),
            )
            if telling_id is None:
                flash("Geen aantallen ingevuld: er is niets geteld.", "error")
                return redirect(url_for("tellen"))
            flash(
                f"Telling #{telling_id} bevestigd: {len(waarden)} product(en) opgeslagen.",
                "success",
            )
            return redirect(url_for("telling_detail", telling_id=telling_id))

        regels = controle_regels(db, review, session.get("loop_bar", {}), session.get("loop_hok", {}))
        return render_template("tellen_lopen_controleren.html", regels=regels)


def optellen(producten, bar_waarden, hok_waarden):
    """{product_id (tekst): bar + voorraadhok} voor elk product waar iets is ingevuld."""
    geparsed = {}
    for p in producten:
        pid_str = str(p["id"])
        bar_tekst = str(bar_waarden.get(pid_str, ""))
        hok_tekst = str(hok_waarden.get(pid_str, ""))
        if bar_tekst == "" and hok_tekst == "":
            continue
        try:
            bar_aantal = int(bar_tekst) if bar_tekst != "" else 0
        except ValueError:
            bar_aantal = 0
        try:
            hok_aantal = int(hok_tekst) if hok_tekst != "" else 0
        except ValueError:
            hok_aantal = 0
        geteld_totaal = bar_aantal + hok_aantal
        if geteld_totaal >= 0:
            geparsed[pid_str] = geteld_totaal
    return geparsed


def eerder_geteld(db):
    """De producten die al eens geteld zijn. Bij de eerste telling is alles nieuw: dan zegt meer dan de administratie niets."""
    return {r[0] for r in db.execute("SELECT DISTINCT product_id FROM telling_regels")}


def meer_dan_kon(product, totaal, eerder):
    """Hoeveel er meer geteld is dan er volgens de app kan liggen (de vorige telling plus wat er sindsdien is ingeboekt),
    of None. Dat is altijd een fout: nu of de vorige keer verkeerd geteld, een levering die niet is ingeboekt, of een
    verwisselde smaak (2.27.0; telfouten.py telt het achteraf)."""
    te_veel = totaal - product["voorraad"]
    return te_veel if te_veel > 0 and product["id"] in eerder else None


def controle_regels(db, review, bar_waarden, hok_waarden):
    """De regels van het controlescherm: per product de bar, het voorraadhok, het totaal, wat er verwacht werd en of het
    opvallend afwijkt. Voor de site en voor de handterminal-app."""
    try:
        verwachting = verwachte_verkoop_sinds_telling(db)
    except Exception as fout:
        print(f"[voorspelling] verwachte voorraad mislukt: {fout}")
        verwachting = {}
    eerder = eerder_geteld(db)
    regels = []
    for product_id_str, totaal in review.items():
        product = db.execute(
            "SELECT * FROM producten WHERE id = ?", (int(product_id_str),)
        ).fetchone()
        if product is None:
            continue
        verwacht_nu = verwachte_voorraad(verwachting.get(product["id"]), product["voorraad"])
        regels.append(
            {
                "product": product,
                "bar": str(bar_waarden.get(product_id_str, "") or "0"),
                "hok": str(hok_waarden.get(product_id_str, "") or "0"),
                "totaal": totaal,
                "afwijking": signaleer_afwijkende_telling(
                    db, product["id"], product["voorraad"], totaal
                ),
                "verwacht": verwacht_nu,
                "model_afwijking": telling_ver_van_verwachting(
                    verwachting.get(product["id"]), product["voorraad"], totaal
                ),
                "meer_dan_kon": meer_dan_kon(product, totaal, eerder),
            }
        )
    regels.sort(key=lambda r: (r["product"]["categorie"], r["product"]["naam"]))
    return verwisseld.op_controlescherm(regels)
