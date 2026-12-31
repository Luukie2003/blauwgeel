"""Dia's-scherm: instellingen, standen, Man of the Match en het scherm/de tv zelf."""

import json

from flask import flash, jsonify, redirect, render_template, request, url_for

import kiosk_timers
import kiosk_webpagina
import seizoen_in_cijfers
import standen_plakken
from club_van_20 import welkom_wachtrij
from database import get_db
from helpers import (
    MOTM_RESULTATEN,
    bewaar_club_logo,
    club_van_team_naam,
    is_ajax_verzoek,
    motm_resultaat_klopt,
    now_str,
    sla_club_logo_op,
)
from routes.kiosk.dia_gegevens import (
    AVOND_ONDERDELEN,
    OCHTEND_UUR,
    _bouw_slides,
    _motm_teams,
    _stand_poule_sleutels,
    _stand_poules,
    _unieke_poule_sleutel,
    avond_tijd,
)
from routes.kiosk.gedeeld import (
    STIJLEN,
    THEMAS,
    _scherm_instellingen,
    bewaarde_uitkomst,
    dias_versie,
    zet_kiosk_stijl,
    zet_kiosk_thema,
)
from routes.kiosk.momenten import schermgegevens
from routes.kiosk.prijzen_gegevens import (
    _prijzen_poll,
    _prijzen_render_kwargs,
)


def register_routes(app):
    # ---------- Onderdeel 3: Kantine scherm ----------

    @app.route("/kiosk/scherm/instellingen", methods=["GET", "POST"])
    def kiosk_scherm_instellingen():
        db = get_db()
        if request.method == "POST":

            def _getal(veld, standaard):
                try:
                    return int(request.form.get(veld) or standaard)
                except ValueError:
                    return standaard

            db.execute(
                """UPDATE kiosk_scherm_instellingen
                   SET toon_sponsoren = ?, sponsoren_volgorde = ?,
                       toon_club_van_20 = ?, club_van_20_volgorde = ?,
                       toon_wedstrijden = ?, wedstrijden_volgorde = ?,
                       wedstrijden_duur_seconden = ?,
                       toon_standen = ?, standen_volgorde = ?, standen_duur_seconden = ?,
                       toon_motm = ?, motm_volgorde = ?, motm_duur_seconden = ?, motm_titel = ?,
                       toon_seizoen = ?, seizoen_volgorde = ?, seizoen_duur_seconden = ?, seizoen_verborgen = ?,
                       toon_feesten = ?, feesten_volgorde = ?, feesten_duur_seconden = ?
                   WHERE id = 1""",
                (
                    1 if request.form.get("toon_sponsoren") else 0,
                    _getal("sponsoren_volgorde", 1),
                    1 if request.form.get("toon_club_van_20") else 0,
                    _getal("club_van_20_volgorde", 2),
                    1 if request.form.get("toon_wedstrijden") else 0,
                    _getal("wedstrijden_volgorde", 3),
                    max(3, _getal("wedstrijden_duur_seconden", 10)),
                    1 if request.form.get("toon_standen") else 0,
                    _getal("standen_volgorde", 4),
                    max(3, _getal("standen_duur_seconden", 10)),
                    1 if request.form.get("toon_motm") else 0,
                    _getal("motm_volgorde", 5),
                    max(3, _getal("motm_duur_seconden", 10)),
                    request.form.get("motm_titel", "").strip() or "Man of de match van vorig weekend!",
                    1 if request.form.get("toon_seizoen") else 0,
                    _getal("seizoen_volgorde", 6),
                    max(3, _getal("seizoen_duur_seconden", 15)),
                    seizoen_in_cijfers.verborgen_tekst(request.form.getlist("seizoen_tonen")),
                    1 if request.form.get("toon_feesten") else 0,
                    _getal("feesten_volgorde", 7),
                    max(3, _getal("feesten_duur_seconden", 12)),
                ),
            )
            db.commit()
            if is_ajax_verzoek():
                return jsonify({"ok": True, "melding": "Instellingen voor het kantine scherm opgeslagen."})
            flash("Instellingen voor het kantine scherm opgeslagen.", "success")
            return redirect(url_for("kiosk_diashow"))

        # Geen eigen pagina meer -- de instellingen staan nu op hetzelfde
        # scherm als de dia's zelf (zie kiosk_sponsoren_leden), dus een GET
        # hierheen (bijv. een oude bladwijzer) stuurt gewoon door.
        return redirect(url_for("kiosk_diashow"))

    @app.route("/kiosk/scherm/avond", methods=["POST"])
    def kiosk_scherm_avond():
        """'s Avonds (1.80.0): vanaf welke tijd alleen nog de dia's en de aangevinkte onderdelen draaien, tot de volgende
        ochtend. Leeg: de hele dag alles. Zie _overdag in routes/kiosk/dia_gegevens.py."""
        db = get_db()
        vanaf = (request.form.get("avond_vanaf") or "").strip()
        tijd = avond_tijd(vanaf)
        if vanaf and tijd is None:
            fout = f"Kies een tijd na {OCHTEND_UUR} uur 's ochtends, bijvoorbeeld 16:00."
            if is_ajax_verzoek():
                return jsonify({"ok": False, "fout": fout})
            flash(fout, "error")
            return redirect(url_for("kiosk_diashow") + "#avond")
        aan = {sleutel: 1 if request.form.get("avond_" + sleutel) else 0 for sleutel, _ in AVOND_ONDERDELEN}
        # De kolomnamen komen uit AVOND_ONDERDELEN, niet uit het formulier.
        db.execute(
            f"""UPDATE kiosk_scherm_instellingen SET avond_vanaf = ?, {", ".join(f"avond_{s} = ?" for s in aan)}
                WHERE id = 1""",
            (tijd.strftime("%H:%M") if tijd else None, *aan.values()),
        )
        db.commit()
        if tijd:
            mee = [naam for sleutel, naam in AVOND_ONDERDELEN if aan[sleutel]]
            melding = (f"Vanaf {tijd:%H:%M} draaien alleen nog de dia's"
                       + (f" en {', '.join(mee).lower()}" if mee else "") + ", tot de volgende ochtend.")
        else:
            melding = "Geen avond ingesteld: alles draait de hele dag mee."
        if is_ajax_verzoek():
            return jsonify({"ok": True, "melding": melding})
        flash(melding, "success")
        return redirect(url_for("kiosk_diashow") + "#avond")

    @app.route("/kiosk/scherm/standen/team-nieuw", methods=["POST"])
    def kiosk_stand_team_nieuw():
        db = get_db()
        poule = request.form.get("poule", "")
        if poule not in _stand_poule_sleutels(db):
            if is_ajax_verzoek():
                return jsonify({"ok": False, "fout": "Onbekend team."}), 404
            flash("Onbekend team.", "error")
            return redirect(url_for("kiosk_diashow"))
        naam = request.form.get("naam", "").strip()
        if not naam:
            if is_ajax_verzoek():
                return jsonify({"ok": False, "fout": "Vul een clubnaam in."}), 400
            flash("Vul een clubnaam in.", "error")
            return redirect(url_for("kiosk_diashow"))
        club = club_van_team_naam(naam)
        # Nieuw logo geupload? Gebruik dat. Anders: staat er al 1 geregistreerd
        # voor deze club (bijv. via een ander team/poule), hergebruik die.
        afbeelding = sla_club_logo_op(request.files.get("logo"))
        if not afbeelding:
            bekend = db.execute(
                "SELECT afbeelding FROM kiosk_club_logos WHERE club = ?", (club,)
            ).fetchone()
            if bekend:
                afbeelding = bekend["afbeelding"]
        volgende = db.execute(
            "SELECT COALESCE(MAX(volgorde), -1) + 1 AS volgende FROM kiosk_stand_teams WHERE poule = ?",
            (poule,),
        ).fetchone()["volgende"]
        db.execute(
            "INSERT INTO kiosk_stand_teams (poule, naam, club, volgorde) VALUES (?, ?, ?, ?)",
            (poule, naam, club, volgende),
        )
        bewaar_club_logo(db, club, afbeelding)
        db.commit()
        if is_ajax_verzoek():
            return jsonify({"ok": True})
        flash(f"'{naam}' toegevoegd.", "success")
        return redirect(url_for("kiosk_diashow"))

    @app.route("/kiosk/scherm/standen/team/<int:team_id>/verwijderen", methods=["POST"])
    def kiosk_stand_team_verwijderen(team_id):
        db = get_db()
        db.execute("DELETE FROM kiosk_stand_teams WHERE id = ?", (team_id,))
        db.commit()
        if is_ajax_verzoek():
            return jsonify({"ok": True})
        flash("Team verwijderd.", "success")
        return redirect(url_for("kiosk_diashow"))

    @app.route("/kiosk/scherm/standen/team/<int:team_id>/eigen-team", methods=["POST"])
    def kiosk_stand_team_eigen_wisselen(team_id):
        """Markeert dit team als de vereniging zelf (voor de uitlichting op
        de dia, zie kiosk_scherm.html) -- ten hoogste 1 per poule, dus de
        rest van dezelfde poule gaat eerst weer uit."""
        db = get_db()
        team = db.execute("SELECT * FROM kiosk_stand_teams WHERE id = ?", (team_id,)).fetchone()
        if team is None:
            if is_ajax_verzoek():
                return jsonify({"ok": False, "fout": "Team niet gevonden."}), 404
            flash("Team niet gevonden.", "error")
            return redirect(url_for("kiosk_diashow"))
        nieuwe_status = 0 if team["eigen_team"] else 1
        db.execute("UPDATE kiosk_stand_teams SET eigen_team = 0 WHERE poule = ?", (team["poule"],))
        db.execute("UPDATE kiosk_stand_teams SET eigen_team = ? WHERE id = ?", (nieuwe_status, team_id))
        db.commit()
        if is_ajax_verzoek():
            return jsonify({"ok": True})
        flash(
            f"'{team['naam']}' is nu het eigen team." if nieuwe_status else f"'{team['naam']}' is geen eigen team meer.",
            "success",
        )
        return redirect(url_for("kiosk_diashow"))

    @app.route("/kiosk/scherm/standen/<poule>/volgorde", methods=["POST"])
    def kiosk_stand_volgorde_opslaan(poule):
        db = get_db()
        if poule not in _stand_poule_sleutels(db):
            if is_ajax_verzoek():
                return jsonify({"ok": False, "fout": "Onbekend team."}), 404
            flash("Onbekend team.", "error")
            return redirect(url_for("kiosk_diashow"))
        # Titel van de poule zelf komt ook in dezelfde submit mee (het kopje
        # boven de sleeplijst is een tekstveld, zie kiosk_sponsoren_leden.html).
        poule_titel = request.form.get("poule_titel", "").strip()
        if poule_titel:
            db.execute(
                "UPDATE kiosk_stand_poules SET titel = ? WHERE sleutel = ?", (poule_titel, poule)
            )
        try:
            volgorde_ids = json.loads(request.form.get("volgorde") or "[]")
        except ValueError:
            volgorde_ids = []
        for index, team_id in enumerate(volgorde_ids):
            db.execute(
                "UPDATE kiosk_stand_teams SET volgorde = ? WHERE id = ? AND poule = ?",
                (index, team_id, poule),
            )
        # W/GL/V per team komen in dezelfde submit mee (zie de sleeplijst op
        # kiosk_sponsoren_leden.html) -- 1 "Opslaan"-knop voor zowel de
        # volgorde als de bijgewerkte stand, i.p.v. 2 losse acties.
        try:
            statistieken = json.loads(request.form.get("statistieken") or "{}")
        except ValueError:
            statistieken = {}

        def _getal(waarde):
            try:
                return max(0, int(waarde))
            except (TypeError, ValueError):
                return 0

        for team_id, s in statistieken.items():
            db.execute(
                """UPDATE kiosk_stand_teams SET gewonnen = ?, gelijk = ?, verloren = ?
                   WHERE id = ? AND poule = ?""",
                (_getal(s.get("w")), _getal(s.get("gl")), _getal(s.get("v")), team_id, poule),
            )
        # Teamnaam aanpassen komt in dezelfde submit mee (het naamveld op de
        # sleeplijst is nu een tekstveld i.p.v. statische tekst) -- club volgt
        # opnieuw uit de (mogelijk aangepaste) naam, zodat het logo-register
        # gewoon blijft kloppen. Leeg laten negeert de wijziging.
        try:
            namen = json.loads(request.form.get("namen") or "{}")
        except ValueError:
            namen = {}
        for team_id, naam in namen.items():
            naam = (naam or "").strip()
            if not naam:
                continue
            db.execute(
                "UPDATE kiosk_stand_teams SET naam = ?, club = ? WHERE id = ? AND poule = ?",
                (naam, club_van_team_naam(naam), team_id, poule),
            )
        if statistieken:
            db.execute("UPDATE kiosk_stand_poules SET bijgewerkt_op = ? WHERE sleutel = ?", (now_str(), poule))
        db.commit()
        if is_ajax_verzoek():
            return jsonify({"ok": True})
        flash("Stand opgeslagen.", "success")
        return redirect(url_for("kiosk_diashow"))

    @app.route("/kiosk/scherm/standen/plakken", methods=["POST"])
    def kiosk_stand_plakken():
        """Een of meer standen die van voetbal.nl gekopieerd zijn (2.30.0, zie standen_plakken.py). Dezelfde teams met een
        nieuwere stand: meteen bewaard. Anders eerst laten zien wat er verandert, en pas bewaren met actie=overnemen."""
        db = get_db()
        # Bovenaan de pagina, waar de melding staat: met #standen-teams zie je op een telefoon niet of het gelukt is.
        terug = redirect(url_for("kiosk_diashow"))
        tekst = request.form.get("tekst", "")
        try:
            tabellen = standen_plakken.lees(tekst)
        except standen_plakken.StandFout as fout:
            flash(str(fout), "error")
            return terug
        actie = request.form.get("actie", "")
        sleutels, keuzes, overslaan = _stand_poule_sleutels(db), {}, set()
        for i in range(len(tabellen)):
            keuze = request.form.get(f"poule_{i}")
            if keuze in sleutels:
                keuzes[i] = keuze
            elif keuze == "nieuw":
                keuzes[i] = ""
            elif keuze == "overslaan":
                overslaan.add(i)
                keuzes[i] = ""
        delen = standen_plakken.voorstel(db, tabellen, keuzes)
        for i, deel in enumerate(delen):
            deel["overslaan"] = i in overslaan
            if deel["poule"] is None:
                deel["titel"] = request.form.get(f"titel_{i}", "").strip()
        fout = None
        gekozen = [d["poule"]["sleutel"] for d in delen if d["poule"] is not None and not d["overslaan"]]
        if len(gekozen) != len(set(gekozen)):
            fout = "Je koos twee keer dezelfde poule. Kies voor elke stand een andere."
        elif actie == "overnemen" and any(d["poule"] is None and not d["titel"] and not d["overslaan"] for d in delen):
            fout = "Geef de nieuwe poule een titel, zoals Zaterdag 4."
        if fout or (actie != "overnemen" and not all(d["direct"] for d in delen)):
            if fout:
                flash(fout, "error")
            return render_template("kiosk_standen_plakken.html", delen=delen, tekst=tekst, poules=_stand_poules(db))
        klaar = []
        for deel in delen:
            if deel["overslaan"]:
                continue
            if deel["poule"] is None:
                sleutel = _unieke_poule_sleutel(db, deel["titel"])
                db.execute("INSERT INTO kiosk_stand_poules (sleutel, titel, volgorde) SELECT ?, ?, COALESCE(MAX(volgorde), -1) + 1 "
                           "FROM kiosk_stand_poules", (sleutel, deel["titel"]))
            else:
                sleutel = deel["poule"]["sleutel"]
            standen_plakken.bewaar(db, sleutel, deel, now_str())
            klaar.append(standen_plakken.uitslag(deel))
        db.commit()
        flash(f"Bijgewerkt: {', '.join(klaar)}." if klaar else "Er is niets veranderd.", "success")
        return terug

    @app.route("/kiosk/scherm/standen/club-logo", methods=["POST"])
    def kiosk_club_logo_opslaan():
        """Los van het toevoegen van een team: een logo later alsnog
        toevoegen of vervangen voor een club die al in 1 of meer poules
        staat -- werkt meteen door voor elk team van die club, in elke
        poule (zie _club_logo/_stand_team_weergave hierboven)."""
        db = get_db()
        club = request.form.get("club", "").strip()
        if not club:
            if is_ajax_verzoek():
                return jsonify({"ok": False, "fout": "Onbekende club."}), 400
            flash("Onbekende club.", "error")
            return redirect(url_for("kiosk_diashow"))
        afbeelding = sla_club_logo_op(request.files.get("logo"))
        if not afbeelding:
            if is_ajax_verzoek():
                return jsonify({"ok": False, "fout": "Kies een afbeelding om te uploaden."}), 400
            flash("Kies een afbeelding om te uploaden.", "error")
            return redirect(url_for("kiosk_diashow"))
        bewaar_club_logo(db, club, afbeelding)
        db.commit()
        if is_ajax_verzoek():
            return jsonify({"ok": True})
        flash(f"Logo voor '{club}' opgeslagen.", "success")
        return redirect(url_for("kiosk_diashow"))

    @app.route("/kiosk/scherm/standen/poule-nieuw", methods=["POST"])
    def kiosk_stand_poule_nieuw():
        db = get_db()
        titel = request.form.get("titel", "").strip()
        if not titel:
            if is_ajax_verzoek():
                return jsonify({"ok": False, "fout": "Vul een titel in."}), 400
            flash("Vul een titel in.", "error")
            return redirect(url_for("kiosk_diashow"))
        sleutel = _unieke_poule_sleutel(db, titel)
        volgende = db.execute(
            "SELECT COALESCE(MAX(volgorde), -1) + 1 AS volgende FROM kiosk_stand_poules"
        ).fetchone()["volgende"]
        db.execute(
            "INSERT INTO kiosk_stand_poules (sleutel, titel, volgorde) VALUES (?, ?, ?)",
            (sleutel, titel, volgende),
        )
        db.commit()
        if is_ajax_verzoek():
            return jsonify({"ok": True})
        flash(f"Poule '{titel}' toegevoegd.", "success")
        return redirect(url_for("kiosk_diashow"))

    @app.route("/kiosk/scherm/standen/poule/<poule>/verwijderen", methods=["POST"])
    def kiosk_stand_poule_verwijderen(poule):
        db = get_db()
        db.execute("DELETE FROM kiosk_stand_teams WHERE poule = ?", (poule,))
        db.execute("DELETE FROM kiosk_stand_poules WHERE sleutel = ?", (poule,))
        db.commit()
        if is_ajax_verzoek():
            return jsonify({"ok": True})
        flash("Poule verwijderd.", "success")
        return redirect(url_for("kiosk_diashow"))

    @app.route("/kiosk/scherm/motm/team-nieuw", methods=["POST"])
    def kiosk_motm_team_nieuw():
        db = get_db()
        team = request.form.get("team", "").strip()
        if not team:
            if is_ajax_verzoek():
                return jsonify({"ok": False, "fout": "Vul een teamnaam in."}), 400
            flash("Vul een teamnaam in.", "error")
            return redirect(url_for("kiosk_diashow"))
        volgende = db.execute(
            "SELECT COALESCE(MAX(volgorde), -1) + 1 AS volgende FROM kiosk_motm"
        ).fetchone()["volgende"]
        db.execute("INSERT INTO kiosk_motm (team, volgorde) VALUES (?, ?)", (team, volgende))
        db.commit()
        if is_ajax_verzoek():
            return jsonify({"ok": True})
        flash(f"'{team}' toegevoegd.", "success")
        return redirect(url_for("kiosk_diashow"))

    @app.route("/kiosk/scherm/motm/team/<int:team_id>/verwijderen", methods=["POST"])
    def kiosk_motm_team_verwijderen(team_id):
        db = get_db()
        db.execute("DELETE FROM kiosk_motm WHERE id = ?", (team_id,))
        db.commit()
        if is_ajax_verzoek():
            return jsonify({"ok": True})
        flash("Team verwijderd.", "success")
        return redirect(url_for("kiosk_diashow"))

    @app.route("/kiosk/scherm/motm/volgorde", methods=["POST"])
    def kiosk_motm_volgorde_opslaan():
        """1 knop voor zowel de volgorde als de bijgewerkte MOTM-namen, zelfde
        opzet als kiosk_stand_volgorde_opslaan hierboven."""
        db = get_db()
        try:
            volgorde_ids = json.loads(request.form.get("volgorde") or "[]")
        except ValueError:
            volgorde_ids = []
        for index, team_id in enumerate(volgorde_ids):
            db.execute("UPDATE kiosk_motm SET volgorde = ? WHERE id = ?", (index, team_id))
        try:
            spelers = json.loads(request.form.get("spelers") or "{}")
        except ValueError:
            spelers = {}
        for team_id, speler in spelers.items():
            db.execute(
                "UPDATE kiosk_motm SET speler = ? WHERE id = ?",
                ((speler or "").strip() or None, team_id),
            )
        try:
            uitslagen = json.loads(request.form.get("uitslagen") or "{}")
        except ValueError:
            uitslagen = {}
        for team_id, uitslag in uitslagen.items():
            db.execute(
                "UPDATE kiosk_motm SET uitslag = ? WHERE id = ?",
                ((uitslag or "").strip() or None, team_id),
            )
        try:
            resultaten = json.loads(request.form.get("resultaten") or "{}")
        except ValueError:
            resultaten = {}
        for team_id, resultaat in resultaten.items():
            resultaat = (resultaat or "").strip().lower()
            db.execute(
                "UPDATE kiosk_motm SET resultaat = ? WHERE id = ?",
                (resultaat if resultaat in MOTM_RESULTATEN else None, team_id),
            )
        try:
            tegenstanders = json.loads(request.form.get("tegenstanders") or "{}")
        except ValueError:
            tegenstanders = {}
        for team_id, tegenstander in tegenstanders.items():
            db.execute(
                "UPDATE kiosk_motm SET tegenstander = ? WHERE id = ?",
                ((tegenstander or "").strip() or None, team_id),
            )
        # Teamnaam aanpassen komt in dezelfde submit mee, zelfde opzet als
        # kiosk_stand_volgorde_opslaan hierboven -- leeg laten negeert de
        # wijziging.
        try:
            teamnamen = json.loads(request.form.get("teamnamen") or "{}")
        except ValueError:
            teamnamen = {}
        for team_id, team in teamnamen.items():
            team = (team or "").strip()
            if not team:
                continue
            db.execute("UPDATE kiosk_motm SET team = ? WHERE id = ?", (team, team_id))
        db.commit()
        # Een uitslag die niet past bij het gekozen resultaat (bijv. "2-2" bij
        # gewonnen) wordt toch bewaard, maar je krijgt er een melding bij.
        waarschuwingen = [
            f"{r['team']}: de uitslag {r['uitslag']} past niet bij '{MOTM_RESULTATEN[r['resultaat']].lower()}', "
            "dus de dia toont 'm zoals je 'm hebt ingevuld."
            for r in _motm_teams(db)
            if r["resultaat"] in MOTM_RESULTATEN and not motm_resultaat_klopt(r["uitslag"], r["resultaat"])
        ]
        if is_ajax_verzoek():
            return jsonify({"ok": True, "waarschuwingen": waarschuwingen})
        flash("Man of the Match opgeslagen.", "success")
        for tekst in waarschuwingen:
            flash(tekst, "warning")
        return redirect(url_for("kiosk_diashow"))

    @app.route("/kiosk/scherm")
    def kiosk_scherm():
        db = get_db()
        slides = _bouw_slides(db)
        return render_template(
            "kiosk_scherm.html",
            slides=slides,
            sponsors_elke=_scherm_instellingen(db)["sponsors_elke_dias"],
            versie=bewaarde_uitkomst("scherm", lambda: dias_versie(db, slides)),
            versie_url=url_for("kiosk_scherm_versie"),
        )

    @app.route("/kiosk/welkom")
    def kiosk_welkom():
        """Meldingen voor nieuwe en verlengde leden van de Club van 20, voor elk scherm (zie
        templates/_kiosk_welkom.html): ?na=<id van de laatst getoonde melding>. Met de timers die linksonder op elk
        scherm staan (zie kiosk_timers.py en templates/_kiosk_timer.html), de klok van de server ("nu") en de momenten
        voor de schijnwerper (zie templates/_kiosk_moment.html): alleen als ze anders zijn dan ?mv=<hun versie>."""
        db = get_db()
        momenten = schermgegevens(db)
        antwoord = jsonify({
            **welkom_wachtrij(db, _scherm_instellingen(db), request.args.get("na", type=int)),
            "timers": kiosk_timers.voor_scherm(db),
            "nu": momenten["nu"],
            "momenten": None if request.args.get("mv") == momenten["versie"] else momenten,
        })
        antwoord.headers["Cache-Control"] = "no-store"
        return antwoord

    def _webpagina(adres):
        """De webpagina zoals de tv hem krijgt (zie kiosk_webpagina.py); lukt het ophalen niet, dan zoals hij is."""
        if not kiosk_webpagina.toegestaan(adres):
            return "Deze dia heeft geen webpagina.", 404
        pagina = kiosk_webpagina.opgehaald(adres)
        return redirect(adres) if pagina is None else pagina

    @app.route("/kiosk/webpagina/<int:dia_id>")
    def kiosk_webpagina_scherm(dia_id):
        """De webpagina van een dia met het sjabloon webpagina (1.81.0), zoals de tussenstand van Shout-out!."""
        dia = get_db().execute(
            "SELECT webpagina_url FROM kiosk_sponsoren WHERE id = ? AND sjabloon = 'webpagina'", (dia_id,)
        ).fetchone()
        return _webpagina(dia["webpagina_url"] if dia else None)

    @app.route("/kiosk/webpagina/voorbeeld")
    def kiosk_webpagina_voorbeeld():
        """Hetzelfde voor het live voorbeeld bij het dia-formulier, met het adres dat daar nu staat (?adres=)."""
        return _webpagina(request.args.get("adres"))

    @app.route("/kiosk/scherm/versie")
    def kiosk_scherm_versie():
        db = get_db()
        return jsonify({"versie": bewaarde_uitkomst("scherm", lambda: dias_versie(db, _bouw_slides(db)))})

    # ---------- Gedeeld scherm: 1 fysiek scherm wisselen tussen prijzen/dia's ----------
    # Losstaand van de 2 vaste schermen hierboven (die blijven ongewijzigd
    # werken voor wie 2 fysieke TV's heeft) -- /kiosk/tv is een extra,
    # optionele derde weergave voor wie (nog) maar 1 scherm heeft en daarop
    # met een knop wil wisselen zonder de Chromecast zelf aan te raken.

    @app.route("/kiosk/tv")
    def kiosk_tv():
        db = get_db()
        instellingen = _scherm_instellingen(db)
        if instellingen["actief_tv_scherm"] == "dias":
            slides = _bouw_slides(db)
            return render_template(
                "kiosk_scherm.html",
                slides=slides,
                sponsors_elke=instellingen["sponsors_elke_dias"],
                versie=bewaarde_uitkomst("tv-dias", lambda: dias_versie(db, slides, "tv")),
                versie_url=url_for("kiosk_tv_versie"),
            )
        return render_template(
            "kiosk_prijzen_scherm.html",
            **_prijzen_render_kwargs(db, url_for("kiosk_tv_versie"), extra_versie="tv"),
        )

    @app.route("/kiosk/tv/versie")
    def kiosk_tv_versie():
        db = get_db()
        instellingen = _scherm_instellingen(db)
        if instellingen["actief_tv_scherm"] == "dias":
            return jsonify({"versie": bewaarde_uitkomst("tv-dias", lambda: dias_versie(db, _bouw_slides(db), "tv"))})
        return jsonify(_prijzen_poll(db, ("tv",)))

    @app.route("/kiosk/thema", methods=["POST"])
    def kiosk_thema_zetten():
        """Kiosk-hub: een thema (zoals Halloween) op alle schermen aan, of met één klik weer uit (thema leeg)."""
        thema = zet_kiosk_thema(get_db(), request.form.get("thema") or None)
        if thema:
            flash(f"{THEMAS[thema]}-thema staat aan: binnen 10 seconden op alle tv's.", "success")
        else:
            flash("Thema uit: de tv's zijn binnen 10 seconden weer gewoon.", "success")
        return redirect(request.referrer or url_for("kiosk_hub"))

    @app.route("/kiosk/stijl", methods=["POST"])
    def kiosk_stijl_zetten():
        """Kiosk-hub: de clubstijl op alle schermen aan (stijl=club) of uit (leeg)."""
        stijl = zet_kiosk_stijl(get_db(), request.form.get("stijl") or None)
        if stijl:
            flash(f"{STIJLEN[stijl]} staat aan: binnen 10 seconden op alle tv's.", "success")
        else:
            flash("De gewone stijl staat weer aan: binnen 10 seconden op alle tv's.", "success")
        return redirect(request.referrer or url_for("kiosk_hub"))

    @app.route("/kiosk/tv/wisselen", methods=["POST"])
    def kiosk_tv_wisselen():
        db = get_db()
        instellingen = _scherm_instellingen(db)
        nieuwe_modus = "dias" if instellingen["actief_tv_scherm"] == "prijzen" else "prijzen"
        db.execute(
            "UPDATE kiosk_scherm_instellingen SET actief_tv_scherm = ? WHERE id = 1", (nieuwe_modus,)
        )
        db.commit()
        melding = (
            "Gedeeld scherm toont nu de dia's."
            if nieuwe_modus == "dias"
            else "Gedeeld scherm toont nu de prijzenlijst."
        )
        if is_ajax_verzoek():
            return jsonify({"ok": True, "modus": nieuwe_modus, "melding": melding})
        flash(melding, "success")
        return redirect(request.referrer or url_for("kiosk_hub"))
