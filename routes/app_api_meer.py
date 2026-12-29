"""JSON-API voor de handterminal-app, deel 2: alles naast het dagelijkse voorraadwerk.

Met deze schermen heeft de app geen website meer nodig: de uitgebreide productinformatie, kassa en kluis tellen en
goedkeuren, de keuken (tellen, inboeken, frituurvet), boodschappen, de Club van 20-aanmeldingen, de agenda, de prognose,
het barcode-overzicht, de taken die een beheerder voor iemand klaarzet en een nieuw product aanmaken (bij een barcode
die bij nog geen enkel product hoort). Zelfde afspraken als routes/app_api.py:
inloggen met de code, het csrf_token in de header, een verzoek_id voor schrijfacties (zie eenmalig) en JSON in plaats
van een doorverwijzing als iets niet mag. De logica is die van de site (dezelfde functies), de rechten staan in
rechten.py.

Wat alleen op de site kan (corrigeren, bewerken, heropenen, de kantine-tv, de meeste prijzen), staat hier bewust niet
in: de app zegt dan dat het niet in de app kan."""

import json
from datetime import date, datetime

from flask import g, jsonify, request, session
from werkzeug.datastructures import MultiDict

import barcodes
import kiosk_timers
import bestelvoorstel
import looproute
import productinfo
from activiteiten import bouw_agenda, kies_dagen
from aanmeldingen import aanmelden_status, bestaand_lid_voor, keur_goed, ruim_op, splits_naam, wijs_af
from club_van_20 import BETAALWIJZEN
from database import get_db
from derving import DERVING_REDENEN
from eigen_taken import rond_af, taak_voor_persoon, vind_taak, vink_stap
from helpers import (
    bereken_frituurvet_status,
    bereken_kassalade_stand,
    bereken_kluis_stand,
    besteleenheid_naam,
    euros,
    naar_besteleenheden,
    now_str,
)
from helpers.kas import KASSA_COUPURES
from helpers.tijd import format_dag_lang, vandaag_amsterdam
from helpers.producten import inkoop_per_stuk, omzet_per_eenheid
from keukenbeheer import (
    KEUKEN_NIET_BESTELLEN,
    boek_keuken_in,
    boodschap_tekst,
    keuken_barcodes,
    keuken_producten,
    bewaar_keuken_stand,
    keuken_stand,
    keuken_tellingen,
    keuken_verpakkingen,
    koppel_keuken_barcode,
    muteer_keuken,
    verwerk_keuken_telling,
    wis_keuken_stand,
    zet_keuken_prijzen,
    zet_keuken_verpakking,
    zet_op_boodschappenlijst,
    zet_product_verpakking,
)
from leveranciers import alle_leveranciers
from productkaart import BESTELEENHEDEN, EENHEDEN, KEUKEN_CATEGORIE
from routes.app_api import _data, _foto, _fout, _getal, _product, eenmalig, taak_vragen
from routes.kassa import boek_kassa_mutatie, keur_kassa_telling_goed, maak_kassa_telling
from routes.kluis import boek_kluis_mutatie, keur_kluis_telling_goed, maak_kluis_telling
from voorspelling.basis import lees_verkoopdagen, lees_wedstrijddagen
from routes.logboek import logboek_overslaan, schrijf_logboek, toestel
from routes.tellen.nalopen import nalopen_melding, nalopen_nodig, sla_nalopen_op
from routes.tellen.route import opgeslagen_melding

RECENTE_GELDTELLINGEN = 6
RECENTE_GELDBEWEGINGEN = 5
MAX_STUKS = 100000
MAX_GELDBEDRAG = 100000
_WEEKDAGEN = ("maandag", "dinsdag", "woensdag", "donderdag", "vrijdag", "zaterdag", "zondag")


def _kommagetal(waarde):
    """'12,50' of 12.5 -> 12.5 (None als het geen getal is)."""
    try:
        return round(float(str(waarde).strip().replace(",", ".")), 2)
    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------- productinformatie


def _info_json(db, product, beheerder):
    """Alles van de productpagina van de site wat zonder het voorspelmodel kan (zie productinfo.productinfo). De marge
    alleen voor een beheerder, net als op de site."""
    info = productinfo.productinfo(db, product)
    factor = info["factor"]
    lev = info["leverancier"]
    marge = None
    if beheerder:
        if info["marge"]:
            m = info["marge"]
            marge = {"pct": m["pct"], "stuk": m["stuk"], "doel": m["doel"], "onder_doel": m["onder_doel"]}
        else:
            marge = {"reden": "nog geen inkoopprijs" if not info["inkoop_stuk"] else "nog geen verkoopprijs"}
    levering = info["laatste_levering"]
    derving = info["derving"]
    return {
        "artikelcode": product["artikelcode"] or None,
        "opmerking": product["opmerking"] or None,
        "gearchiveerd": bool(product["gearchiveerd"]),
        "op_prijzenscherm": bool(product["toon_op_kiosk"]),
        "uitverkocht_op_scherm": bool(product["toon_op_kiosk"] and product["kiosk_uitverkocht"]),
        "niet_tellen": bool(product["niet_tellen"]),
        "factor": factor,
        "besteleenheid_naam": besteleenheid_naam(product),
        "in_besteleenheden": info["in_besteleenheden"],
        "verkoopprijs": product["verkoopprijs"] or None,
        "glazen_per_fust": product["glazen_per_fust"] or None,
        "prijs_per_glas": product["prijs_per_glas"] if product["glazen_per_fust"] else None,
        "verkoop_stuk": info["verkoop_stuk"],
        "inkoop_stuk": info["inkoop_stuk"] or None,
        "inkoop_besteleenheid": product["inkoopprijs"] if factor > 1 and product["inkoopprijs"] else None,
        "voorraadwaarde": info["voorraadwaarde"] if info["inkoop_stuk"] else None,
        "marge": marge,
        "prijsopties": [
            {"naam": o["naam"], "prijs": o["prijs"], "glazen": o["glazen"] if "glazen" in o.keys() else None}
            for o in info["prijsopties"]
        ],
        "gepland": [
            {"datum": g["ingangsdatum"], "prijs": g["nieuwe_prijs"], "opmerking": g["opmerking"] or None,
             "wat": g["optie_naam"] or ("prijs per glas" if g["soort"] == "prijs_per_glas" else "verkoopprijs")}
            for g in info["gepland"]
        ],
        "prijs_geschiedenis": [
            {"datum": w["datum"], "wat": "inkoop" if w["veld"] == "inkoopprijs" else "verkoop",
             "oud": w["oude_prijs"], "nieuw": w["nieuwe_prijs"], "naam": w["naam"]}
            for w in info["prijs_geschiedenis"]
        ],
        "leverancier": lev["naam"] if lev else None,
        "besteldagen": info["besteldagen"] or None,
        "bestel_hoeveelheid": product["bestel_hoeveelheid"] or None,
        "laatste_levering": {"datum": levering["datum"], "aantal": levering["aantal"], "naam": levering["naam"],
                             "leeftijd": productinfo.leeftijd(levering["datum"])} if levering else None,
        "onderweg": [
            {"id": b["id"], "datum": b["aangemaakt_op"], "referentie": b["referentie"] or None,
             "aantal": b["aantal_besteld"], "in_besteleenheden": naar_besteleenheden(b["aantal_besteld"], product)}
            for b in info["open_bestellingen"]
        ],
        "meldingen": info["meldingen"],
        "artikelen": [
            {"id": a["id"], "naam": a["naam"], "merk": a["merk"] or None, "ean": a["ean"], "doos_ean": a["ean_omverpakking"],
             "per_doos": a["per_omverpakking"] or None, "aantal": a["aantal_per_verpakking"],
             "inkoopprijs": a["inkoopprijs"] or None, "per_eenheid": barcodes.per_eenheid(a) or None,
             "leverancier": a["leverancier_naam"]}
            for a in info["artikelen"]
        ],
        "tellingen": [
            {"id": t["id"], "datum": t["datum"], "naam": t["naam"], "voor": t["voorraad_voor"], "geteld": t["geteld_aantal"],
             "verkocht": t["verkocht"], "omzet": t["verkocht"] * (t["verkoopprijs"] or 0)}
            for t in info["tellingen"]
        ],
        "laatst_geteld": productinfo.leeftijd(info["laatste_telling"]["datum"]) if info["laatste_telling"] else None,
        "derving": {"aantal": derving["aantal"], "keer": derving["keer"], "dagen": info["derving_dagen"],
                    "waarde": derving["aantal"] * info["inkoop_stuk"] if info["inkoop_stuk"] else None},
    }


def productinfo_json(db, product_id):
    """Het blok "info" bij api_app_product (zie routes/app_api.py), of None."""
    product = db.execute("SELECT * FROM producten WHERE id = ?", (product_id,)).fetchone()
    if product is None:
        return None
    return _info_json(db, product, session.get("gebruiker_rol") == "beheerder")


def _verkoop_json(verkoop, bestellen=None):
    if not verkoop:
        return {"beschikbaar": False, "bestellen": bestellen}
    v = verkoop["verwachting"]
    verwachting = None
    if v:
        verwachting = {k: v[k] for k in (
            "verwacht", "laag", "hoog", "status", "nu_op", "dekking_dagen", "kans_tekort", "onderweg", "al_op_bestellijst",
            "weinig_data",
        )}
        # Voor oudere apps (tot 2.12) die het advies hier lezen: het ene advies, uit het bestelblok.
        b = verkoop.get("bestellen")
        colli = bool(b) and b["factor"] > 1
        verwachting.update({
            "advies_stuks": b["advies_stuks"] if b else 0,
            "advies_eenheden": b["advies_eenheden"] if colli else None,
            "besteleenheid": b["besteleenheid"] if colli else None,
        })
    return {
        "beschikbaar": True,
        "weken": [{"week": w["week"], "maandag": w["maandag"].isoformat(), "aantal": w["aantal"], "omzet": w["omzet"],
                   "nog_niet_af": w["nog_niet_af"], "lopend": w["lopend"]} for w in verkoop["weken"]],
        "hoogste": verkoop["hoogste"],
        "per_week": verkoop["per_week"],
        "weken_gemiddeld": verkoop["weken_gemiddeld"],
        "omzet_recent": verkoop["omzet_recent"],
        "zonder_verkoop": verkoop["zonder_verkoop"],
        "geteld_tot": verkoop["geteld_tot"].strftime("%Y-%m-%d %H:%M"),
        "verwachting": verwachting,
        "prognose_dagen": verkoop["prognose_dagen"],
        "bestellen": verkoop.get("bestellen"),
    }


# ---------------------------------------------------------------- kassa en kluis


def _geld_telling_json(t, met_omzet):
    uit = {
        "id": t["id"],
        "datum": t["datum"],
        "naam": t["naam"],
        "verwacht": t["verwacht_bedrag"],
        "geteld": t["geteld_bedrag"],
        "verschil": t["verschil"],
        "opmerking": t["opmerking"] or None,
        "afgesloten": bool(t["afgesloten"]),
        "goedgekeurd_door": t["goedgekeurd_door"],
        "goedgekeurd_op": t["goedgekeurd_op"],
        "van_mij": t["gebruiker_id"] is not None and t["gebruiker_id"] == session.get("gebruiker_id"),
        "aantallen": {kolom: t[kolom] for kolom, _, _ in KASSA_COUPURES},
    }
    if met_omzet:
        uit["contante_omzet"] = t["contante_omzet"]
        uit["kaart_omzet"] = t["kaart_omzet"] or 0
    return uit


def _geld_overzicht(db, tabel, stand, met_omzet):
    concepten = db.execute(f"SELECT * FROM {tabel} WHERE afgesloten = 0 ORDER BY datum DESC, id DESC").fetchall()
    recent = db.execute(
        f"SELECT * FROM {tabel} WHERE afgesloten = 1 ORDER BY datum DESC, id DESC LIMIT ?", (RECENTE_GELDTELLINGEN,)
    ).fetchall()
    # De laatste geldbewegingen: bij de kassa afdrachten en toevoegingen, bij de kluis stortingen en opnames.
    mutaties = db.execute(
        f"SELECT * FROM {'kassa_mutaties' if tabel == 'kassa_tellingen' else 'kluis_mutaties'} ORDER BY datum DESC, id DESC LIMIT ?",
        (RECENTE_GELDBEWEGINGEN,),
    ).fetchall()
    return {
        "stand": stand["stand"],
        "coupures": [{"veld": kolom, "waarde": waarde, "naam": naam} for kolom, waarde, naam in KASSA_COUPURES],
        "concepten": [_geld_telling_json(t, met_omzet) for t in concepten],
        "recent": [_geld_telling_json(t, met_omzet) for t in recent],
        "mutaties": [{"id": m["id"], "type": m["type"], "bedrag": m["bedrag"], "datum": m["datum"], "naam": m["naam"],
                      "ontvanger": m["ontvanger"] or None, "opmerking": m["opmerking"] or None} for m in mutaties],
    }


def _geld_mutatie(soorten, boek, stand):
    """Een geldbeweging uit de app (zie api_app_kassa_mutatie en api_app_kluis_mutatie): {type, bedrag, ontvanger,
    opmerking, verzoek_id}, met dezelfde controle als het formulier op de site."""
    data = _data()
    soort = str(data.get("type") or "")
    bedrag = _kommagetal(data.get("bedrag"))
    if soort not in soorten:
        return _fout("Kies wat je doet.", 400, "type")
    if bedrag is None or not 0 < bedrag <= MAX_GELDBEDRAG:
        return _fout("Vul een bedrag groter dan 0 in.")
    ontvanger = str(data.get("ontvanger") or "")[:100]
    opmerking = str(data.get("opmerking") or "")[:500]

    def actie(db):
        melding = boek(db, soort, bedrag, session.get("gebruiker_naam"), session.get("gebruiker_id"), ontvanger, opmerking)
        return {"melding": melding, "stand": stand(db)["stand"]}, 200

    return eenmalig(actie)


def _geld_formulier(data, met_omzet):
    """De aantallen per coupure (en bij de kassa de omzet) als het formulier van de site."""
    aantallen = data.get("aantallen") if isinstance(data.get("aantallen"), dict) else {}
    form = {kolom: str(max(0, min(MAX_STUKS, _getal(aantallen.get(kolom), 0) or 0))) for kolom, _, _ in KASSA_COUPURES}
    form["opmerking"] = str(data.get("opmerking") or "")[:500]
    if met_omzet:
        form["contante_omzet"] = str(_kommagetal(data.get("contante_omzet") or 0) or 0)
        form["kaart_omzet"] = str(_kommagetal(data.get("kaart_omzet") or 0) or 0)
    return form


def _verschil_tekst(verschil):
    if abs(verschil) < 0.005:
        return "Het klopt precies."
    return f"{euros(abs(verschil))} {'te veel' if verschil > 0 else 'te weinig'}."


# ---------------------------------------------------------------- een nieuw product


def _categorieen(db):
    return [r["naam"] for r in db.execute("SELECT naam FROM categorieen ORDER BY naam COLLATE NOCASE").fetchall()]


def maak_product(db, data, door=None):
    """Een nieuw product vanaf de handterminal, zoals Snel toevoegen op de site: naam, categorie, eenheid en eventueel de
    besteleenheid (een krat van 24) en de verkoopprijs. Voorraad en minimum beginnen op 0; foto, leverancier en het
    prijzenscherm vul je later op de computer aan. Geeft (product_id, foutmelding)."""
    naam = " ".join(str(data.get("naam") or "").split())
    if not naam:
        return None, "Vul de naam van het product in."
    if len(naam) > 80:
        return None, "Die naam is te lang; houd het kort, bijvoorbeeld 'Hertog Jan 0.0 Fles'."
    if db.execute(
        "SELECT 1 FROM producten WHERE naam = ? COLLATE NOCASE AND COALESCE(gearchiveerd, 0) = 0", (naam,)
    ).fetchone():
        return None, f"Er is al een product '{naam}'. Kies dat in de lijst."
    categorie = str(data.get("categorie") or "").strip()
    if categorie not in _categorieen(db):
        categorie = "Overig"
    eenheid = str(data.get("eenheid") or "").strip()
    if eenheid not in EENHEDEN:
        return None, "Kies de eenheid waarin je het product telt (bijvoorbeeld Fles of Zakje)."
    besteleenheid = str(data.get("besteleenheid") or "").strip() or None
    factor = _getal(data.get("per_besteleenheid"), 1)
    if besteleenheid is not None and (besteleenheid not in BESTELEENHEDEN or factor < 2):
        return None, "Vul in hoeveel er in de besteleenheid zitten (2 of meer), of laat de besteleenheid leeg."
    if besteleenheid is None:
        factor = 1
    prijs = _kommagetal(data.get("verkoopprijs")) if str(data.get("verkoopprijs") or "").strip() else 0.0
    if prijs is None or prijs < 0:
        return None, "Vul een geldige verkoopprijs in (bijvoorbeeld 2,50), of laat hem leeg."
    product_id = db.execute(
        """INSERT INTO producten (naam, categorie, eenheid, voorraad, min_voorraad, bestel_hoeveelheid, verkoopprijs,
               actief, besteleenheid, besteleenheid_factor, opmerking)
           VALUES (?, ?, ?, 0, 0, 0, ?, 1, ?, ?, '')""",
        (naam, categorie, eenheid, prijs, besteleenheid, factor),
    ).lastrowid
    schrijf_logboek(db, "product_nieuw", f"Product '{naam}' aangemaakt {toestel()}{' door ' + door if door else ''}.")
    return product_id, None


def register_routes(app):
    # ------------------------------------------------------------ product

    @app.route("/api/app/producten/nieuw", methods=["GET", "POST"])
    def api_app_product_nieuw():
        """GET: de keuzes (categorieën, eenheden, besteleenheden). POST {naam, categorie, eenheid, besteleenheid,
        per_besteleenheid, verkoopprijs, verzoek_id}: het product aanmaken (zie maak_product); het antwoord is het
        product zoals in de productlijst, zodat de app er meteen een barcode aan kan koppelen."""
        if request.method == "GET":
            return jsonify({"categorieen": _categorieen(get_db()), "eenheden": EENHEDEN, "besteleenheden": BESTELEENHEDEN})
        data = _data()

        def maak(db):
            product_id, fout = maak_product(db, data, session.get("gebruiker_naam"))
            if fout:
                return {"fout": "fout", "melding": fout}, 400
            return {"product": _product(db, product_id), "melding": f"{data.get('naam', '').strip()} is aangemaakt."}, 200

        return eenmalig(maak)

    @app.route("/api/app/producten/<int:product_id>/artikelen", methods=["GET", "POST"])
    def api_app_artikel_nieuw(product_id):
        """GET: de leveranciers om uit te kiezen. POST {naam, merk, ean, aantal_per_verpakking, inkoopprijs,
        ean_omverpakking, per_omverpakking, leverancier_id, verzoek_id}: een nieuw artikel bij dit product, met dezelfde
        controles als Producten > Barcodes op de site (barcodes.bewaar_artikel). Het antwoord is het product met zijn
        barcodes, voor de productlijst op de handterminal."""
        db = get_db()
        if db.execute("SELECT 1 FROM producten WHERE id = ?", (product_id,)).fetchone() is None:
            return _fout("Dit product bestaat niet meer.", 404, "niet_gevonden")
        if request.method == "GET":
            return jsonify({"leveranciers": [{"id": r["id"], "naam": r["naam"]}
                                             for r in alle_leveranciers(db, alleen_actief=True)]})
        data = _data()

        def maak(db):
            velden = {sleutel: str(data.get(sleutel) or "").strip() for sleutel in (
                "naam", "merk", "ean", "aantal_per_verpakking", "inkoopprijs", "ean_omverpakking", "per_omverpakking",
                "leverancier_id")}
            velden["product_id"] = str(product_id)
            _, fout = barcodes.bewaar_artikel(db, velden, door=session.get("gebruiker_naam"),
                                              gebruiker_id=session.get("gebruiker_id"))
            if fout:
                return {"fout": "fout", "melding": fout}, 400
            return {"product": _product(db, product_id), "melding": f"Artikel '{velden['naam']}' toegevoegd."}, 200

        return eenmalig(maak)

    @app.route("/api/app/producten/<int:product_id>/verkoop")
    def api_app_product_verkoop(product_id):
        """Verkoop per week en de verwachting (het voorspelmodel): apart, want dat rekent op de server soms enkele
        seconden. Mislukt het, dan is er gewoon geen verkoopblok."""
        db = get_db()
        if db.execute("SELECT 1 FROM producten WHERE id = ?", (product_id,)).fetchone() is None:
            return _fout("Dit product bestaat niet meer.", 404, "niet_gevonden")
        try:
            verkoop = productinfo.verkoopinfo(db, product_id)
        except Exception as fout:  # het blok mag het productscherm nooit stuk maken
            print(f"[app] verkoop van {product_id} mislukt: {fout}")
            verkoop = None
        product = db.execute("SELECT * FROM producten WHERE id = ?", (product_id,)).fetchone()
        return jsonify(_verkoop_json(verkoop, None if verkoop else productinfo.bestelblok(db, product)))

    @app.route("/api/app/producten/<int:product_id>/bestelaantal", methods=["POST"])
    def api_app_product_bestelaantal(product_id):
        """{eenheden}: zelf kiezen hoeveel colli je van dit product bestelt (0 = niet bestellen; null = weer het advies).
        Geeft het nieuwe bestelblok terug (zie bestelvoorstel.py)."""
        db = get_db()
        product = db.execute("SELECT * FROM producten WHERE id = ?", (product_id,)).fetchone()
        if product is None:
            return _fout("Dit product bestaat niet meer.", 404, "niet_gevonden")
        if product["categorie"] == KEUKEN_CATEGORIE:
            return _fout(KEUKEN_NIET_BESTELLEN, 400, "keuken")
        ruw = _data().get("eenheden")
        eenheden = None if ruw is None else _getal(ruw)
        if ruw is not None and (eenheden is None or not 0 <= eenheden <= bestelvoorstel.MAX_EENHEDEN):
            return _fout("Geen geldig aantal.")
        bestelvoorstel.zet_bestelaantal(db, product_id, eenheden, session.get("gebruiker_naam"), session.get("gebruiker_id"))
        blok = bestelvoorstel.voor_product(db, product)
        if eenheden is None:
            melding = f"Weer het advies: {blok['advies_eenheden']} {blok['besteleenheid']}."
        elif eenheden == 0:
            melding = f"{product['naam']}: niet bestellen."
        else:
            melding = f"{product['naam']}: {eenheden} {blok['besteleenheid']} bestellen."
        return jsonify({"bestellen": blok, "melding": melding})

    @app.route("/api/app/producten/<int:product_id>/bijstelling", methods=["POST"])
    def api_app_product_bijstelling(product_id):
        """De bijstelling van de prognose in stuks van handterminal-app 2.13.0 bestaat sinds 1.72.0 niet meer: sinds
        2.14.0 kiest de app het aantal colli (api_app_product_bestelaantal). Een oude app krijgt te horen dat hij
        bijgewerkt moet worden."""
        return _fout("Bijstellen in stuks kan niet meer. Werk de app bij; daarna kies je het aantal colli.", 410, "verouderd")

    @app.route("/api/app/producten/<int:product_id>/melden", methods=["POST"])
    def api_app_product_melden(product_id):
        """"Op de bestellijst", net als op de productpagina van de site: het product bij "Voorgesteld om te bestellen"
        zetten (zie bestelvoorstel.zet_op_bestellijst). Geeft het nieuwe bestelblok terug."""

        def actie(db):
            product = db.execute("SELECT * FROM producten WHERE id = ?", (product_id,)).fetchone()
            if product is None:
                return {"fout": "niet_gevonden", "melding": "Dit product bestaat niet meer."}, 404
            blok, melding = bestelvoorstel.zet_op_bestellijst(db, product, session.get("gebruiker_naam"), session.get("gebruiker_id"))
            meldingen = db.execute(
                "SELECT COUNT(*) FROM bestellijst_meldingen WHERE product_id = ? AND afgehandeld = 0", (product_id,)
            ).fetchone()[0]
            return {"melding": melding, "meldingen": meldingen, "bestellen": blok}, 200

        return eenmalig(actie)

    @app.route("/api/app/verbruiksvoorwerpen/<int:item_id>")
    def api_app_verbruiksvoorwerp(item_id):
        """Een gescande QR-code van een verbruiksvoorwerp-schaplabel (toiletpapier, schoonmaakmiddel): wat het is, en of
        het al op de bestellijst staat (een open melding met die naam)."""
        db = get_db()
        item = db.execute("SELECT id, naam, categorie FROM verbruiksvoorwerpen WHERE id = ?", (item_id,)).fetchone()
        if item is None:
            return _fout("Dit verbruiksvoorwerp bestaat niet (meer).", 404, "niet_gevonden")
        open_melding = db.execute(
            """SELECT aangemaakt_op FROM bestellijst_meldingen WHERE product_id IS NULL AND tekst = ? AND afgehandeld = 0
               ORDER BY aangemaakt_op DESC LIMIT 1""", (item["naam"],),
        ).fetchone()
        return jsonify({**dict(item), "al_gemeld_op": open_melding["aangemaakt_op"] if open_melding else None})

    @app.route("/api/app/verbruiksvoorwerpen/<int:item_id>/melden", methods=["POST"])
    def api_app_verbruiksvoorwerp_melden(item_id):
        """Een verbruiksvoorwerp op de bestellijst zetten na een scan van zijn QR-code met de handterminal (zoals de knop
        bij Verbruiksvoorwerpen op de site): het komt bij "Gemeld" op de bestellijst."""

        def actie(db):
            item = db.execute("SELECT id, naam FROM verbruiksvoorwerpen WHERE id = ?", (item_id,)).fetchone()
            if item is None:
                return {"fout": "niet_gevonden", "melding": "Dit verbruiksvoorwerp bestaat niet (meer)."}, 404
            db.execute(
                "INSERT INTO bestellijst_meldingen (tekst, bron, aangemaakt_op) VALUES (?, 'verbruiksvoorwerp', ?)",
                (item["naam"], now_str()),
            )
            return {"melding": f"{item['naam']} staat op de bestellijst."}, 200

        return eenmalig(actie)

    # ------------------------------------------------------------ kassa

    @app.route("/api/app/kassa")
    def api_app_kassa():
        db = get_db()
        return jsonify(_geld_overzicht(db, "kassa_tellingen", bereken_kassalade_stand(db), met_omzet=True))

    @app.route("/api/app/kassa/tellen", methods=["POST"])
    def api_app_kassa_tellen():
        """Een kassatelling als concept, precies als Kassa > Tellen op de site."""
        form = _geld_formulier(_data(), met_omzet=True)

        def actie(db):
            telling_id = maak_kassa_telling(db, form, session.get("gebruiker_naam"), session.get("gebruiker_id"))
            telling = db.execute("SELECT * FROM kassa_tellingen WHERE id = ?", (telling_id,)).fetchone()
            return {
                "telling": _geld_telling_json(telling, True),
                "melding": f"Kassatelling opgeslagen als concept. {_verschil_tekst(telling['verschil'])}",
                "taak_vragen": taak_vragen(db, "kassa_tellen"),
            }, 200

        return eenmalig(actie)

    @app.route("/api/app/kassa/<int:telling_id>/goedkeuren", methods=["POST"])
    def api_app_kassa_goedkeuren(telling_id):
        opmerking = str(_data().get("opmerking") or "")[:500]

        def actie(db):
            fout = keur_kassa_telling_goed(db, telling_id, session.get("gebruiker_naam"), session.get("gebruiker_id"), opmerking)
            if fout:
                return {"fout": "niet_mogelijk", "melding": fout}, 409
            return {"melding": "Kassatelling goedgekeurd.", "stand": bereken_kassalade_stand(db)["stand"]}, 200

        return eenmalig(actie)

    # ------------------------------------------------------------ kluis (alleen beheerders, zie rechten.py)

    @app.route("/api/app/kluis")
    def api_app_kluis():
        db = get_db()
        return jsonify(_geld_overzicht(db, "kluis_tellingen", bereken_kluis_stand(db), met_omzet=False))

    @app.route("/api/app/kluis/tellen", methods=["POST"])
    def api_app_kluis_tellen():
        form = _geld_formulier(_data(), met_omzet=False)

        def actie(db):
            telling_id = maak_kluis_telling(db, form, session.get("gebruiker_naam"), session.get("gebruiker_id"))
            telling = db.execute("SELECT * FROM kluis_tellingen WHERE id = ?", (telling_id,)).fetchone()
            return {
                "telling": _geld_telling_json(telling, False),
                "melding": f"Kluistelling opgeslagen als concept. {_verschil_tekst(telling['verschil'])}",
                "taak_vragen": taak_vragen(db, "kluis_tellen"),
            }, 200

        return eenmalig(actie)

    @app.route("/api/app/kluis/<int:telling_id>/goedkeuren", methods=["POST"])
    def api_app_kluis_goedkeuren(telling_id):
        opmerking = str(_data().get("opmerking") or "")[:500]

        def actie(db):
            fout = keur_kluis_telling_goed(db, telling_id, session.get("gebruiker_naam"), session.get("gebruiker_id"), opmerking)
            if fout:
                return {"fout": "niet_mogelijk", "melding": fout}, 409
            return {"melding": "Kluistelling goedgekeurd.", "stand": bereken_kluis_stand(db)["stand"]}, 200

        return eenmalig(actie)

    @app.route("/api/app/kassa/mutatie", methods=["POST"])
    def api_app_kassa_mutatie():
        """Geld uit de kassalade naar de kluis ('afdracht') of uit de kluis erbij ('toevoeging'), zoals Kassa > Afdracht
        of toevoeging op de site (boek_kassa_mutatie). Voor wie de kassa doet, net als op de site."""
        return _geld_mutatie(("afdracht", "toevoeging"), boek_kassa_mutatie, bereken_kassalade_stand)

    @app.route("/api/app/kluis/mutatie", methods=["POST"])
    def api_app_kluis_mutatie():
        """(Beheerders) Geld in de kluis ('storting') of eruit ('opname'), zoals Kluis > Storting of opname op de site."""
        return _geld_mutatie(("storting", "opname"), boek_kluis_mutatie, bereken_kluis_stand)

    # ------------------------------------------------------------ verkoopdagen (bij de prognose)

    @app.route("/api/app/verkoopdagen", methods=["GET", "POST"])
    def api_app_verkoopdagen():
        """Op welke dagen de kantine open is, zoals de vaste verkoopdagen op de Agenda van de site: per weekdag (maandag = 0)
        'altijd', 'wedstrijd' (alleen bij een thuiswedstrijd) of 'dicht'. POST {dagen: {"0": "altijd", ...}}; minstens één
        dag moet altijd open zijn. De prognose rekent er meteen mee (de verkoopdagen zitten in zijn vingerafdruk)."""
        db = get_db()
        melding = None
        if request.method == "POST":
            dagen = _data().get("dagen") if isinstance(_data().get("dagen"), dict) else {}
            keuzes = {i: str(dagen.get(str(i)) or "dicht") for i in range(7)}
            altijd = [i for i in range(7) if keuzes[i] == "altijd"]
            bij_wedstrijd = [i for i in range(7) if keuzes[i] == "wedstrijd"]
            if not altijd:
                return _fout("Kies minstens één dag waarop de kantine altijd open is.")
            db.execute("UPDATE instellingen SET verkoopdagen = ?, verkoopdagen_wedstrijd = ? WHERE id = 1",
                       (",".join(map(str, altijd)), ",".join(map(str, bij_wedstrijd))))
            db.commit()
            melding = "Verkoopdagen opgeslagen. De prognose rekent er meteen mee."
            g.logboek_tekst = "Open: " + ", ".join(_WEEKDAGEN[i] for i in altijd) + (
                "; alleen bij een thuiswedstrijd: " + ", ".join(_WEEKDAGEN[i] for i in bij_wedstrijd) if bij_wedstrijd else "")
        altijd, _ = lees_verkoopdagen(db)
        wedstrijd = lees_wedstrijddagen(db)
        return jsonify({
            "dagen": [{"dag": i, "naam": _WEEKDAGEN[i],
                       "keuze": "altijd" if i in altijd else ("wedstrijd" if i in wedstrijd else "dicht")} for i in range(7)],
            "melding": melding,
        })

    @app.route("/api/app/tellen/dagen", methods=["GET", "POST"])
    def api_app_tellen_dagen():
        """Vóór het tellen (2.31.0): op welke dagen is er sinds de vorige telling verkocht? Zoals op de site (zie
        routes/tellen/nalopen.py). GET: {"nodig": false}, of {"nodig": true, "geteld" (de vorige telling), "dagen":
        [{"iso", "label" ('wo 16-12'), "open", "wat" (tekst, of leeg: een gewone verkoopdag), "eerste" (de dag van de
        telling zelf)}], "keuzedagen": [{"iso", "label"}] (voor een dag met verkoop erbij), "groepen"}. POST {"dagen":
        {iso: true|false}, "nieuw": {"datum", "naam", "groep", "soort": "druk"|"rustig"} of null, "verzoek_id"}."""
        db = get_db()
        if request.method == "POST":
            data = _data()

            def actie(db):
                dagen = data.get("dagen") if isinstance(data.get("dagen"), dict) else {}
                nieuw = data.get("nieuw") if isinstance(data.get("nieuw"), dict) else {}
                velden = MultiDict(
                    [("dag", str(iso)) for iso in dagen]
                    + [(f"open_{iso}", "1") for iso, verkocht in dagen.items() if verkocht is True]
                    + [(f"nieuw_{veld}", str(nieuw.get(veld) or "")) for veld in ("datum", "naam", "groep", "soort")]
                )
                gewijzigd, nieuw_tekst = sla_nalopen_op(db, velden, session.get("gebruiker_naam"))
                melding = nalopen_melding(gewijzigd, nieuw_tekst)
                g.logboek_tekst = melding
                return {"status": "nagelopen", "melding": melding}, 200

            return eenmalig(actie)
        gegevens = nalopen_nodig(db)
        if gegevens is None:
            return jsonify({"nodig": False})
        from routes.prognose import bekende_groepen

        geteld = gegevens["telling"].strftime("%Y-%m-%d %H:%M")
        return jsonify({
            "nodig": True,
            "geteld": geteld,
            "geteld_tekst": f"{format_dag_lang(geteld)} om {geteld[11:]}",  # zoals op de site: 'woensdag 16 december om 21:30'
            "dagen": [{"iso": d["iso"], "label": d["label"], "open": bool(d["open"]), "wat": " · ".join(d["wat"]),
                       "eerste": bool(d.get("eerste"))} for d in gegevens["dagen"]],
            "keuzedagen": gegevens["keuzedagen"],
            "groepen": bekende_groepen(db),
        })

    @app.route("/api/app/looproute", methods=["GET", "POST"])
    def api_app_looproute():
        """De looproute van het tellen (2.33.0, zie looproute.py). GET: {"plekken": {"bar"|"hok": {"vastgelegd", "route"
        (de id's op volgorde), "nieuw" (kwam er later bij, nog geen plek), "niet" (staat daar niet)}}, "producten": alles
        wat je telt, met naam, categorie en foto}. POST {"plek", "producten": [id's in de volgorde waarin je liep],
        "verzoek_id"}: de route van die plek vastleggen; wat er niet in staat, slaat de looplijst daar over."""
        def gegevens(db):
            producten = looproute.tel_producten(db)
            return {
                "plekken": {plek: {"vastgelegd": d["vastgelegd"],
                                   **{soort: [p["id"] for p in d[soort]] for soort in ("route", "nieuw", "niet")}}
                            for plek, d in looproute.indeling(db, producten).items()},
                "producten": [{"id": p["id"], "naam": p["naam"], "categorie": p["categorie"] or "",
                               "foto": _foto(p["afbeelding"], "klein"), "foto_groot": _foto(p["afbeelding"], "middel")}
                              for p in producten],
            }

        if request.method == "GET":
            return jsonify(gegevens(get_db()))
        data = _data()
        plek = data.get("plek")
        if plek not in looproute.PLEKKEN:
            return _fout("Kies de bar of het voorraadhok.")

        def bewaar(db):
            ids = data.get("producten") if isinstance(data.get("producten"), list) else []
            aantal = looproute.bewaar(db, plek, [_getal(i) for i in ids])
            if not aantal:
                return {"fout": "fout", "melding": "Er staat nog niets in de route."}, 400
            return {"status": "bewaard", "melding": opgeslagen_melding(plek, aantal), **gegevens(db)}, 200

        return eenmalig(bewaar)

    # ------------------------------------------------------------ keuken

    def _frituurvet(db):
        f = bereken_frituurvet_status(db)
        laatste = f["laatste"]
        return {"datum": laatste["datum"] if laatste else None, "naam": laatste["naam"] if laatste else None,
                "dagen_geleden": f["dagen_geleden"], "interval": f["interval"], "ok": f["ok"]}

    @app.route("/api/app/keuken")
    def api_app_keuken():
        """De keuken voor de app: per product de voorraad, de verkoopprijs (voor de omzet op het controlescherm), de
        gekoppelde dozen en zakken (wat een scan oplevert, per merk anders; "aantal" null: nog niet bekend hoeveel erin
        zit, dat vraagt de app dan), de verpakkingen om zonder barcode in te boeken (keuken_verpakkingen) en of hij al op
        de boodschappenlijst staat; de laatste keukentellingen, het frituurvet en de redenen voor derving."""
        db = get_db()
        dozen = {}
        for code, d in keuken_barcodes(db).items():
            dozen.setdefault(d["product_id"], []).append({"code": code, "aantal": d["aantal"], "omschrijving": d["omschrijving"]})
        verpakkingen = keuken_verpakkingen(db)
        open_boodschappen = {b["tekst"] for b in db.execute("SELECT tekst FROM boodschappen WHERE afgevinkt = 0").fetchall()}
        producten = [
            {"id": p["id"], "naam": p["naam"], "subcategorie": p["subcategorie"] or "", "eenheid": p["eenheid"] or "stuks",
             "voorraad": p["voorraad"], "min_voorraad": p["min_voorraad"] or 0,
             "verpakking": (p["besteleenheid"] or p["eenheid"] or "verpakking").lower(),
             "per_verpakking": max(1, p["besteleenheid_factor"] or 1), "foto": _foto(p["afbeelding"], "klein"),
             "foto_groot": _foto(p["afbeelding"], "middel"), "verkoopprijs": round(omzet_per_eenheid(p), 4),
             "dozen": sorted(dozen.get(p["id"], []), key=lambda d: d["aantal"] or 0),
             "verpakkingen": [{"sleutel": v["sleutel"], "naam": v["naam"], "aantal": v["aantal"]}
                              for v in verpakkingen.get(p["id"], [])],
             "op_boodschappenlijst": boodschap_tekst(p) in open_boodschappen}
            for p in keuken_producten(db)
        ]
        tellingen = [
            {"id": t["id"], "datum": t["datum"], "naam": t["naam"], "omzet": t["omzet"], "producten": t["aantal_producten"],
             "begintelling": bool(t["begintelling"])}
            for t in keuken_tellingen(db, limiet=5)
        ]
        eerste = db.execute("SELECT 1 FROM keuken_tellingen LIMIT 1").fetchone() is None
        return jsonify({"producten": producten, "frituurvet": _frituurvet(db), "tellingen": tellingen,
                        "eerste_telling": eerste,
                        "derving_redenen": [{"sleutel": k, "naam": v} for k, v in DERVING_REDENEN.items()]})

    def _aantallen(waarden):
        if not isinstance(waarden, dict):
            return {}
        uit = {}
        for sleutel, waarde in waarden.items():
            pid, n = _getal(sleutel), _getal(waarde)
            if pid is not None and n is not None and 0 <= n <= MAX_STUKS:
                uit[pid] = n
        return uit

    @app.route("/api/app/keuken/tellen", methods=["POST"])
    def api_app_keuken_tellen():
        """Keukentelling: wat er minder is dan de voorraad, is verkocht (zie verwerk_keuken_telling). Met
        "begintelling": true zet hij alleen de voorraad goed."""
        data = _data()
        waarden = _aantallen(data.get("waarden"))
        opmerking = str(data.get("opmerking") or "").strip()[:500]
        begintelling = data.get("begintelling") is True

        def actie(db):
            telling_id = verwerk_keuken_telling(
                db, waarden, session.get("gebruiker_naam"), now_str(), session.get("gebruiker_id"), opmerking,
                begintelling=begintelling,
            )
            if telling_id is None:
                return {"fout": "leeg", "melding": "Geen aantallen ingevuld: er is niets geteld."}, 400
            wis_keuken_stand(db, session.get("gebruiker_id"))
            soort = "Begintelling" if begintelling else "Keukentelling"
            return {"telling_id": telling_id,
                    "melding": f"{soort} opgeslagen ({len(waarden)} {'product' if len(waarden) == 1 else 'producten'})."}, 200

        return eenmalig(actie)

    @app.route("/api/app/keuken/stand", methods=["GET", "POST"])
    def api_app_keuken_stand():
        """De keukentelling die nog loopt, gedeeld tussen de site (keuken_lopen.html) en de app (KeukenTellenActivity).
        GET: {loop_id, stand, bijgewerkt_op} of {stand: null}. POST {loop_id, stand, nieuw}: bewaren; 409 'vervangen' als
        er op een ander toestel opnieuw is begonnen. POST {loop_id, afbreken: true}: afbreken."""
        db = get_db()
        gebruiker_id = session.get("gebruiker_id")
        if request.method == "GET":
            return jsonify(keuken_stand(db, gebruiker_id) or {"stand": None})
        data = _data()
        loop_id = str(data.get("loop_id") or "")[:64]
        if data.get("afbreken") is True:
            wis_keuken_stand(db, gebruiker_id, loop_id or None)
            return jsonify({"stand": None})
        stand = data.get("stand")
        if not loop_id or not isinstance(stand, dict) or len(json.dumps(stand)) > 200_000:
            return _fout("Geen geldige stand.")
        if not bewaar_keuken_stand(db, gebruiker_id, loop_id, stand, nieuw=data.get("nieuw") is True):
            return _fout("Op een ander toestel is intussen een nieuwe keukentelling begonnen.", 409, "vervangen")
        return jsonify({"loop_id": loop_id, "bewaard": True})

    @app.route("/api/app/keuken/tellingen/<int:telling_id>")
    def api_app_keuken_telling(telling_id):
        """Eén keukentelling: per product wat er was, wat er geteld is, wat er verkocht is en wat dat opbracht."""
        db = get_db()
        t = db.execute("SELECT * FROM keuken_tellingen WHERE id = ?", (telling_id,)).fetchone()
        if t is None:
            return _fout("Deze keukentelling bestaat niet (meer).", 404, "niet_gevonden")
        regels = [
            {"product_id": r["product_id"], "naam": r["naam"], "eenheid": r["eenheid"], "was": r["voorraad_voor"],
             "geteld": r["geteld_aantal"], "verkocht": r["verkocht"], "correctie": r["correctie"],
             "omzet": round(r["verkocht"] * r["verkoopprijs"], 2)}
            for r in db.execute(
                """SELECT r.*, p.naam, p.eenheid FROM keuken_telling_regels r JOIN producten p ON p.id = r.product_id
                   WHERE r.telling_id = ? ORDER BY p.subcategorie, p.naam COLLATE NOCASE""", (telling_id,),
            ).fetchall()
        ]
        return jsonify({"id": t["id"], "datum": t["datum"], "naam": t["naam"], "opmerking": t["opmerking"],
                        "begintelling": bool(t["begintelling"]), "regels": regels,
                        "omzet": round(sum(r["omzet"] for r in regels), 2)})

    @app.route("/api/app/keuken/boodschap", methods=["POST"])
    def api_app_keuken_boodschap():
        """{product_id}: een keukenproduct op de boodschappenlijst ('Frikandel (keuken)'), ook voor wie alleen
        keukenrechten heeft. Staat hij er al (niet afgevinkt), dan gebeurt er niets."""
        product_id = _getal(_data().get("product_id"))

        def actie(db):
            p = next((p for p in keuken_producten(db) if p["id"] == product_id), None)
            if p is None:
                return {"fout": "niet_gevonden", "melding": "Dit is geen keukenproduct."}, 404
            zet_op_boodschappenlijst(db, p, session.get("gebruiker_naam"))
            return {"melding": f"{p['naam']} staat op de boodschappenlijst."}, 200

        return eenmalig(actie)

    @app.route("/api/app/keuken/prijzen", methods=["GET", "POST"])
    def api_app_keuken_prijzen():
        """(Beheerders) De verkoopprijzen van de keuken, met de inkoop per stuk ernaast, zoals Keuken > Prijzen op de
        site. POST {prijzen: {product_id: prijs}}: alleen wat anders is, met prijsgeschiedenis."""
        db = get_db()
        if request.method == "POST":
            prijzen = {}
            for sleutel, waarde in (_data().get("prijzen") or {}).items():
                pid = _getal(sleutel)
                try:
                    prijs = round(float(str(waarde).replace(",", ".")), 2)
                except ValueError:
                    continue
                if pid is not None and 0 <= prijs < 1000:
                    prijzen[pid] = prijs
            n = zet_keuken_prijzen(db, prijzen, session.get("gebruiker_naam"), now_str(), session.get("gebruiker_id"))
            if not n:
                logboek_overslaan()
            melding = f"{n} {'prijs' if n == 1 else 'prijzen'} aangepast." if n else "Geen prijzen gewijzigd."
        else:
            melding = None
        return jsonify({
            "melding": melding,
            "producten": [{"id": p["id"], "naam": p["naam"], "subcategorie": p["subcategorie"] or "", "eenheid": p["eenheid"],
                           "verkoopprijs": p["verkoopprijs"], "inkoop_per_stuk": round(inkoop_per_stuk(p), 4),
                           "actief": bool(p["actief"])}
                          for p in keuken_producten(db, alleen_actief=False)],
        })

    @app.route("/api/app/keuken/instellingen", methods=["POST"])
    def api_app_keuken_instellingen():
        """{frituurvet_interval_dagen}: om de hoeveel dagen het frituurvet vervangen moet, zoals Keuken > Instellingen."""
        dagen = _getal(_data().get("frituurvet_interval_dagen"))
        if dagen is None or not 1 <= dagen <= 365:
            return _fout("Vul een aantal dagen van 1 tot 365 in.")
        db = get_db()
        db.execute("UPDATE instellingen SET frituurvet_interval_dagen = ? WHERE id = 1", (dagen,))
        db.commit()
        return jsonify({"frituurvet": _frituurvet(db), "melding": f"Het frituurvet moet nu om de {dagen} dagen vervangen."})

    def _verpakkingen(waarden):
        """{product_id: {sleutel: aantal}} (zie keuken_verpakkingen). Een app van voor 2.18.0 stuurt {product_id: aantal}
        voor de verpakking van het product zelf."""
        if not isinstance(waarden, dict):
            return {}
        uit = {}
        for sleutel, waarde in waarden.items():
            pid = _getal(sleutel)
            for soort, n in (waarde if isinstance(waarde, dict) else {"product": waarde}).items():
                n = _getal(n)
                if pid is not None and n is not None and 0 < n <= MAX_STUKS:
                    uit.setdefault(pid, {})[str(soort)[:40]] = n
        return uit

    @app.route("/api/app/keuken/inboeken", methods=["POST"])
    def api_app_keuken_inboeken():
        """Keuken inboeken, altijd per verpakking, zoals Keuken > Inboeken op de site: "scans" (de gescande barcodes,
        één per zak of doos; hoeveel erin zit komt van het merk) en/of "verpakkingen" {product_id: {sleutel: aantal}}
        zonder barcode. Een app van voor 2.18.0 stuurt "gescand": {product_id: stuks}."""
        data = _data()
        scans = [str(s).strip()[:32] for s in (data.get("scans") or []) if isinstance(s, (str, int))][:1000]
        verpakkingen = _verpakkingen(data.get("verpakkingen"))
        gescand = {pid: n for pid, n in _aantallen(data.get("gescand")).items() if n > 0}

        def actie(db):
            uitkomst = boek_keuken_in(db, verpakkingen, session.get("gebruiker_naam"), now_str(),
                                      session.get("gebruiker_id"), gescand=gescand, scans=scans)
            aantal, overgeslagen = uitkomst["producten"], uitkomst["overgeslagen"]
            niet = (" Niet ingeboekt: " + "; ".join(overgeslagen) + ".") if overgeslagen else ""
            if not aantal:
                return {"fout": "leeg", "melding": ("Er is niets ingeboekt." + niet) if overgeslagen
                        else "Niets ingevuld om in te boeken.", "overgeslagen": overgeslagen}, 400
            return {"melding": f"{aantal} {'product' if aantal == 1 else 'producten'} ingeboekt." + niet,
                    "overgeslagen": overgeslagen}, 200

        return eenmalig(actie)

    @app.route("/api/app/keuken/muteren", methods=["POST"])
    def api_app_keuken_muteren():
        """{product_id, soort: derving|erbij|eraf, aantal, reden (bij derving, zie DERVING_REDENEN), opmerking}: wat er
        weggegooid wordt of een correctie, per stuk (zie muteer_keuken)."""
        data = _data()

        def actie(db):
            melding, fout = muteer_keuken(
                db, _getal(data.get("product_id")), str(data.get("soort") or ""), _getal(data.get("aantal")),
                session.get("gebruiker_naam"), session.get("gebruiker_id"), data.get("reden"),
                str(data.get("opmerking") or ""),
            )
            if fout:
                return {"fout": "ongeldig", "melding": fout}, 400
            return {"melding": melding}, 200

        return eenmalig(actie)

    @app.route("/api/app/keuken/koppelen", methods=["POST"])
    def api_app_keuken_koppelen():
        """{code, product_id, aantal, naam, inkoopprijs, verzoek_id}: een onbekende barcode bij het tellen of inboeken aan
        een keukenproduct koppelen, met hoeveel erin zit (2 of meer), zoals Keuken > Inboeken op de site. Ook voor wie
        alleen keukenrechten heeft. Geeft de barcode zoals in "dozen" bij /api/app/keuken."""
        data = _data()

        def actie(db):
            d, fout = koppel_keuken_barcode(db, data.get("code"), _getal(data.get("product_id")), _getal(data.get("aantal")),
                                            data.get("naam"), data.get("inkoopprijs"), session.get("gebruiker_naam"),
                                            session.get("gebruiker_id"))
            if fout:
                return {"fout": "ongeldig", "melding": fout}, 400
            return {"code": d["code"], "product_id": d["product_id"], "aantal": d["aantal"],
                    "omschrijving": d["omschrijving"], "melding": f"Gekoppeld: {d['omschrijving']}."}, 200

        return eenmalig(actie)

    @app.route("/api/app/keuken/verpakking", methods=["POST"])
    def api_app_keuken_verpakking():
        """{code, aantal}: hoeveel er in een gekoppelde zak of doos zit, als dat er nog niet bij stond. Geeft de barcode
        zoals in "dozen" bij /api/app/keuken."""
        data = _data()
        db = get_db()
        d, fout = zet_keuken_verpakking(db, data.get("code"), _getal(data.get("aantal")), session.get("gebruiker_naam"),
                                        session.get("gebruiker_id"))
        if fout:
            return _fout(fout)
        code = barcodes.normaliseer(str(data.get("code")))
        return jsonify({"code": code, "product_id": d["product_id"], "aantal": d["aantal"],
                        "omschrijving": d["omschrijving"], "melding": f"Opgeslagen: {d['omschrijving']}."})

    @app.route("/api/app/keuken/product-verpakking", methods=["POST"])
    def api_app_keuken_product_verpakking():
        """{product_id, naam, aantal}: een keukenproduct zonder barcode (gehaktballen van de slager) één keer een
        verpakking geven, zodat je het per verpakking inboekt. Geeft de verpakkingen van het product."""
        data = _data()
        db = get_db()
        product_id = _getal(data.get("product_id"))
        fout = zet_product_verpakking(db, product_id, data.get("naam"), _getal(data.get("aantal")))
        if fout:
            return _fout(fout)
        return jsonify({"verpakkingen": [{"sleutel": v["sleutel"], "naam": v["naam"], "aantal": v["aantal"]}
                                         for v in keuken_verpakkingen(db).get(product_id, [])],
                        "melding": "Verpakking opgeslagen."})

    @app.route("/api/app/frituurvet", methods=["POST"])
    def api_app_frituurvet():
        def actie(db):
            db.execute(
                "INSERT INTO frituurvet_vervangingen (datum, naam, gebruiker_id) VALUES (?, ?, ?)",
                (now_str(), session.get("gebruiker_naam"), session.get("gebruiker_id")),
            )
            return {"melding": "Frituurvet-vervanging geregistreerd.", "frituurvet": _frituurvet(db),
                    "taak_vragen": taak_vragen(db, "frituurvet_vervangen")}, 200

        return eenmalig(actie)

    # ------------------------------------------------------------ prijzenscherm: uitverkocht

    def _prijzenscherm(db):
        """De producten op het prijzenscherm (zie routes/kiosk/prijzen_gegevens.py), per groep zoals op de tv."""
        rijen = db.execute(
            """SELECT id, naam, categorie, kiosk_categorie, kiosk_uitverkocht, afbeelding FROM producten
               WHERE actief = 1 AND toon_op_kiosk = 1 ORDER BY naam COLLATE NOCASE"""
        ).fetchall()
        groepen = {}
        for r in rijen:
            groepen.setdefault(r["kiosk_categorie"] or r["categorie"] or "Overig", []).append(
                {"id": r["id"], "naam": r["naam"], "uitverkocht": bool(r["kiosk_uitverkocht"]),
                 "foto": _foto(r["afbeelding"], "klein")}
            )
        return {
            "groepen": [{"naam": naam, "producten": producten} for naam, producten in sorted(groepen.items())],
            "uitverkocht": sum(1 for r in rijen if r["kiosk_uitverkocht"]),
        }

    @app.route("/api/app/prijzenscherm")
    def api_app_prijzenscherm():
        return jsonify(_prijzenscherm(get_db()))

    @app.route("/api/app/producten/<int:product_id>/uitverkocht", methods=["POST"])
    def api_app_product_uitverkocht(product_id):
        """{uitverkocht: true/false}: zo staat hij op het prijzenscherm (doorgestreept, met de melding 'Uitverkocht' op
        de tv). Raakt de voorraad niet, net als de knop op de site (kiosk_product_uitverkocht_wisselen)."""
        db = get_db()
        product = db.execute("SELECT naam, toon_op_kiosk FROM producten WHERE id = ?", (product_id,)).fetchone()
        if product is None:
            return _fout("Dit product bestaat niet meer.", 404, "niet_gevonden")
        uitverkocht = bool(_data().get("uitverkocht"))
        db.execute("UPDATE producten SET kiosk_uitverkocht = ? WHERE id = ?", (1 if uitverkocht else 0, product_id))
        db.commit()
        if not product["toon_op_kiosk"]:
            melding = f"{product['naam']} staat niet op het prijzenscherm."
        elif uitverkocht:
            melding = f"{product['naam']} staat nu als uitverkocht op de tv."
        else:
            melding = f"{product['naam']} is weer te koop op de tv."
        return jsonify({**_prijzenscherm(db), "melding": melding, "uitverkocht_op_scherm": uitverkocht})

    @app.route("/api/app/uitverkocht", methods=["POST"])
    def api_app_uitverkocht():
        """{producten: {id: true/false}}: een of meer producten tegelijk op uitverkocht (of weer te koop). Sinds de app 3.3.0:
        die laat een tik meteen zien en stuurt wat er is aangetikt op de achtergrond, in één verzoek (zie Uitverkocht.kt)."""
        keuzes = _data().get("producten")
        if not isinstance(keuzes, dict):
            return _fout("Kies welke producten uitverkocht zijn.")
        db = get_db()
        for product_id, uitverkocht in keuzes.items():
            if str(product_id).isdecimal():
                db.execute("UPDATE producten SET kiosk_uitverkocht = ? WHERE id = ?", (1 if uitverkocht else 0, int(product_id)))
        db.commit()
        return jsonify(_prijzenscherm(db))

    # ------------------------------------------------------------ timer op de tv's

    def _timers(db):
        return {"timers": kiosk_timers.actieve(db), "voorstellen": kiosk_timers.voorstellen(db),
                "max_minuten": kiosk_timers.MAX_MINUTEN}

    @app.route("/api/app/timers", methods=["GET", "POST"])
    def api_app_timers():
        """De timers op de tv's (zie kiosk_timers.py); POST {naam, minuten, verzoek_id} start er een."""
        if request.method == "GET":
            return jsonify(_timers(get_db()))
        data = _data()

        def actie(db):
            timer_id, fout = kiosk_timers.start(db, data.get("naam"), data.get("minuten"), session.get("gebruiker_naam"))
            if fout:
                return {"fout": "fout", "melding": fout}, 400
            t = db.execute("SELECT naam, minuten, klaar_om FROM kiosk_timers WHERE id = ?", (timer_id,)).fetchone()
            return {**_timers(db), "melding": f"{t['naam']}: klaar om {t['klaar_om'][11:16]}. Staat op de tv's."}, 200

        return eenmalig(actie)

    @app.route("/api/app/timers/<int:timer_id>/verlengen", methods=["POST"])
    def api_app_timer_verlengen(timer_id):
        """{minuten (standaard 5), verzoek_id}"""
        minuten = kiosk_timers.schoon_minuten(_data().get("minuten")) or 5

        def actie(db):
            naam = kiosk_timers.verleng(db, timer_id, minuten)
            if naam is None:
                return {"fout": "niet_gevonden", "melding": "Deze timer staat er niet meer."}, 404
            return {**_timers(db), "melding": f"{naam}: {minuten} minuten erbij."}, 200

        return eenmalig(actie)

    @app.route("/api/app/timers/<int:timer_id>/stoppen", methods=["POST"])
    def api_app_timer_stoppen(timer_id):
        db = get_db()
        naam = kiosk_timers.stop(db, timer_id)
        melding = f"{naam}: van de tv's gehaald." if naam else "Deze timer stond er al niet meer."
        return jsonify({**_timers(db), "melding": melding})

    # ------------------------------------------------------------ boodschappen

    def _boodschappen(db):
        def rij(b):
            return {"id": b["id"], "tekst": b["tekst"], "door": b["aangemaakt_door"], "op": b["aangemaakt_op"],
                    "afgevinkt_door": b["afgevinkt_door"], "afgevinkt_op": b["afgevinkt_op"]}

        return {
            "open": [rij(b) for b in db.execute("SELECT * FROM boodschappen WHERE afgevinkt = 0 ORDER BY id").fetchall()],
            "afgevinkt": [rij(b) for b in db.execute(
                "SELECT * FROM boodschappen WHERE afgevinkt = 1 ORDER BY afgevinkt_op DESC LIMIT 30").fetchall()],
        }

    @app.route("/api/app/boodschappen", methods=["GET", "POST"])
    def api_app_boodschappen():
        if request.method == "GET":
            return jsonify(_boodschappen(get_db()))
        tekst = str(_data().get("tekst") or "").strip()[:200]
        if not tekst:
            return _fout("Vul in wat je nodig hebt.")

        def actie(db):
            db.execute(
                "INSERT INTO boodschappen (tekst, aangemaakt_door, aangemaakt_op) VALUES (?, ?, ?)",
                (tekst, session.get("gebruiker_naam"), now_str()),
            )
            return {**_boodschappen(db), "melding": f"{tekst} staat op de boodschappenlijst."}, 200

        return eenmalig(actie)

    @app.route("/api/app/boodschappen/<int:item_id>/afvinken", methods=["POST"])
    def api_app_boodschap_afvinken(item_id):
        """Afvinken, of (als hij al was afgevinkt) weer terugzetten. Met "af": true/false wordt het precies dat."""
        db = get_db()
        item = db.execute("SELECT * FROM boodschappen WHERE id = ?", (item_id,)).fetchone()
        if item is None:
            return _fout("Dit staat niet meer op de lijst.", 404, "niet_gevonden")
        gewenst = _data().get("af")
        af = bool(gewenst) if isinstance(gewenst, bool) else not item["afgevinkt"]
        db.execute(
            "UPDATE boodschappen SET afgevinkt = ?, afgevinkt_door = ?, afgevinkt_op = ? WHERE id = ?",
            (1 if af else 0, session.get("gebruiker_naam") if af else None, now_str() if af else None, item_id),
        )
        db.commit()
        return jsonify(_boodschappen(db))

    @app.route("/api/app/boodschappen/<int:item_id>/verwijderen", methods=["POST"])
    def api_app_boodschap_verwijderen(item_id):
        db = get_db()
        db.execute("DELETE FROM boodschappen WHERE id = ?", (item_id,))
        db.commit()
        return jsonify(_boodschappen(db))

    # ------------------------------------------------------------ Club van 20-aanmeldingen

    def _club_instellingen(db):
        return db.execute("SELECT * FROM kiosk_scherm_instellingen WHERE id = 1").fetchone()

    @app.route("/api/app/aanmeldingen")
    def api_app_aanmeldingen():
        db = get_db()
        ruim_op(db)
        openstaand = []
        for r in db.execute("SELECT * FROM club_van_20_aanmeldingen WHERE status = 'nieuw' ORDER BY aangemaakt_op, id").fetchall():
            lid = bestaand_lid_voor(db, r)
            openstaand.append({
                "id": r["id"], "bordje": r["bordje"], "naam": r["naam"], "betaalwijze": r["betaalwijze"],
                "bedrag": r["bedrag"], "bardienst": r["bardienst"] or None, "op": r["aangemaakt_op"],
                "verlenging": bool(r["verlengt_lid_id"]),
                "lid": {"id": lid["id"], "naam": lid["naam"]} if lid else None,
                "bordje_anders": bool(lid and lid["naam"].lower() != r["bordje"].lower()),
            })
        behandeld = [
            {"bordje": r["bordje"], "naam": r["naam"], "status": r["status"], "op": r["behandeld_op"], "door": r["behandeld_door"]}
            for r in db.execute(
                "SELECT * FROM club_van_20_aanmeldingen WHERE status != 'nieuw' ORDER BY behandeld_op DESC, id DESC LIMIT 10"
            ).fetchall()
        ]
        status = aanmelden_status(_club_instellingen(db))
        return jsonify({"openstaand": openstaand, "behandeld": behandeld,
                        "status": {"aan": status["aan"], "open": status["open"], "opent": status["opent_label"]}})

    def _openstaande_aanmelding(db, aanmelding_id):
        rij = db.execute("SELECT * FROM club_van_20_aanmeldingen WHERE id = ?", (aanmelding_id,)).fetchone()
        return rij if rij is not None and rij["status"] == "nieuw" else None

    @app.route("/api/app/aanmeldingen/<int:aanmelding_id>/goedkeuren", methods=["POST"])
    def api_app_aanmelding_goedkeuren(aanmelding_id):
        """Goedkeuren zoals op de handterminal-pagina van de site: het lid (nieuw of verlengd) met de gegevens uit de
        aanmelding; ontbrekende gegevens vul je later op de computer aan."""
        data = _data()
        if data.get("betaling_gecontroleerd") is not True:
            return _fout("Vink aan dat je de betaling hebt gecontroleerd.")

        def actie(db):
            aanmelding = _openstaande_aanmelding(db, aanmelding_id)
            if aanmelding is None:
                return {"fout": "niet_gevonden", "melding": "Deze aanmelding is al behandeld of bestaat niet meer."}, 409
            lid = bestaand_lid_voor(db, aanmelding)
            voornaam, achternaam = splits_naam(aanmelding["naam"])
            gegevens = {
                "bordje": aanmelding["bordje"],
                "modus": "bestaand" if lid else "nieuw",
                "lid_id": lid["id"] if lid else None,
                "bordje_aanpassen": bool(data.get("bordje_aanpassen")),
                "voornaam": lid["voornaam"] if lid and lid["voornaam"] else voornaam,
                "achternaam": lid["achternaam"] if lid and lid["achternaam"] else achternaam,
                "bedrag": aanmelding["bedrag"],
                "betaalwijze": aanmelding["betaalwijze"] if aanmelding["betaalwijze"] in BETAALWIJZEN else None,
                "betaald_op": aanmelding["datum"],
            }
            _, fout = keur_goed(db, aanmelding, gegevens, session.get("gebruiker_naam"),
                                _club_instellingen(db)["club_van_20_bedrag"])
            if fout:
                db.rollback()
                return {"fout": "niet_mogelijk", "melding": fout}, 409
            return {"melding": f"{aanmelding['bordje']} is goedgekeurd en staat nu bij de leden."}, 200

        return eenmalig(actie)

    @app.route("/api/app/aanmeldingen/<int:aanmelding_id>/afwijzen", methods=["POST"])
    def api_app_aanmelding_afwijzen(aanmelding_id):
        reden = str(_data().get("reden") or "")[:120]

        def actie(db):
            aanmelding = _openstaande_aanmelding(db, aanmelding_id)
            if aanmelding is None:
                return {"fout": "niet_gevonden", "melding": "Deze aanmelding is al behandeld of bestaat niet meer."}, 409
            wijs_af(db, aanmelding_id, reden, session.get("gebruiker_naam"))
            return {"melding": f"Aanmelding van {aanmelding['bordje']} afgewezen."}, 200

        return eenmalig(actie)

    # ------------------------------------------------------------ agenda, prognose, barcodes

    @app.route("/api/app/agenda")
    def api_app_agenda():
        dagen = kies_dagen(request.args.get("dagen"))
        weken = []
        for w in bouw_agenda(get_db(), vandaag_amsterdam(), dagen):
            weken.append({
                "week": w["week"],
                "dagen": [{
                    "datum": d["datum"], "weekdag": d["weekdag"], "datum_tekst": d["datum_tekst"],
                    "vandaag": d["vandaag"], "morgen": d["morgen"], "open": d["open"],
                    "dicht_op_vaste_dag": d["dicht_op_vaste_dag"], "uitzondering": d["uitzondering"],
                    "uitzondering_tekst": d["uitzondering_tekst"], "training": d["training"],
                    "wedstrijden": [{"tijd": x["tijd"], "team": x["team"], "omschrijving": x["omschrijving"],
                                     "afgelast": bool(x["afgelast"])} for x in d["wedstrijden"]],
                    "evenementen": [{"naam": x["naam"], "soort": x["soort"], "groep": x["groep"]} for x in d["evenementen"]],
                    "bardiensten": [{"van": x["start_tijd"], "tot": x["eind_tijd"], "namen": x["namen"]} for x in d["bardiensten"]],
                    "weer": d["weer"],
                } for d in w["dagen"]],
            })
        return jsonify({"dagen": dagen, "weken": weken})

    @app.route("/api/app/prognose")
    def api_app_prognose():
        """De prognose (het voorspelmodel; kan op de server enkele seconden duren): wat er de komende dagen verkocht
        wordt en wat er op dreigt te raken."""
        from voorspelling import maak_prognose  # hier pas: het voorspelmodel is groot

        dagen = _getal(request.args.get("dagen"), 7)
        dagen = dagen if dagen in (3, 7, 14) else 7
        try:
            prognose = maak_prognose(get_db(), dagen=dagen)
        except Exception as fout:
            print(f"[app] prognose mislukt: {fout}")
            return _fout("De prognose kon niet worden berekend. Probeer het straks opnieuw.", 500, "server")
        if not prognose.get("beschikbaar"):
            return jsonify({"beschikbaar": False, "reden": prognose.get("reden"), "dagen": dagen})
        # Het besteladvies: hetzelfde als op de bestellijst en bij het product (bestelvoorstel.adviezen).
        adviezen = bestelvoorstel.adviezen(get_db())["producten"]

        def advies_json(pid):
            a = adviezen.get(pid)
            if a is None:
                return {"advies_stuks": 0, "advies_eenheden": None, "besteleenheid": None}
            colli = a["factor"] > 1
            return {"advies_stuks": a["advies_stuks"], "advies_eenheden": a["advies_eenheden"] if colli else None,
                    "besteleenheid": a["besteleenheid"] if colli else None}

        return jsonify({
            "beschikbaar": True,
            "dagen": dagen,
            "totaal": {k: prognose["totaal"][k] for k in ("omzet", "laag", "hoog")},
            "samenvatting": prognose["samenvatting"],
            "per_dag": [
                {"datum": d["datum"].isoformat(), "weekdag": d["weekdag_kort"], "open": d["open"], "omzet": d.get("omzet", 0),
                 "wedstrijden": len(d["wedstrijden"]) if isinstance(d["wedstrijden"], (list, tuple)) else int(d["wedstrijden"] or 0),
                 "evenementen": d["evenementen"] if isinstance(d["evenementen"], int) else len(d["evenementen"] or ()),
                 "training": bool(d["training"])}
                for d in prognose["dagen_overzicht"]
            ],
            "producten": [
                {"id": p["product"]["id"], "naam": p["product"]["naam"], "categorie": p["product"]["categorie"],
                 "eenheid": p["product"]["eenheid"], "voorraad": p["voorraad"], "verwacht": p["verwacht"],
                 "laag": p["laag"], "hoog": p["hoog"], "kans_tekort": p["kans_tekort"], "dekking_dagen": p["dekking_dagen"],
                 "status": p["status"], **advies_json(p["product"]["id"]),
                 "onderweg": p["onderweg"], "al_op_bestellijst": p["al_op_bestellijst"]}
                for p in prognose["producten"]
            ],
        })

    @app.route("/api/app/barcodes")
    def api_app_barcodes():
        """Alle artikelen met hun barcodes per product (Voorraad > Barcodes op de site), eventueel gezocht."""
        db = get_db()
        per_product = []
        for a in barcodes.alle_artikelen(db, request.args.get("q", "")):
            if not per_product or per_product[-1]["product_id"] != a["product_id"]:
                per_product.append({"product_id": a["product_id"], "naam": a["product_naam"], "categorie": a["categorie"],
                                    "eenheid": a["eenheid"], "artikelen": []})
            per_product[-1]["artikelen"].append({
                "naam": a["naam"], "merk": a["merk"] or None, "ean": a["ean"], "doos_ean": a["ean_omverpakking"],
                "per_doos": a["per_omverpakking"] or None, "aantal": a["aantal_per_verpakking"],
                "inkoopprijs": a["inkoopprijs"] or None, "leverancier": a["leverancier_naam"],
            })
        return jsonify({"producten": per_product, "aantal": sum(len(p["artikelen"]) for p in per_product)})

    # ------------------------------------------------------------ taken

    def _taak_json(taak, gebruiker_id):
        doel = taak["doel"]
        return {
            "id": taak["id"],
            "titel": taak["titel"],
            "omschrijving": taak["omschrijving"] or None,
            "deadline": taak["deadline"],
            "te_laat": taak["te_laat"],
            "stappen": [{"tekst": s, "af": i in taak["mijn_afgevinkt"]} for i, s in enumerate(taak["stappen_lijst"])],
            "anderen": [{"naam": m["naam"], "klaar": m["afgerond_op"] is not None} for m in taak["mensen"] if m["id"] != gebruiker_id],
            "door": taak["aangemaakt_door"],
            "doel": {"endpoint": doel["endpoint"], "label": doel["label"]} if doel else None,
        }

    @app.route("/api/app/taken/<int:taak_id>")
    def api_app_taak(taak_id):
        gebruiker_id = session.get("gebruiker_id")
        taak = taak_voor_persoon(get_db(), taak_id, gebruiker_id)
        if taak is None:
            return _fout("Deze taak staat niet (meer) open voor jou.", 404, "niet_gevonden")
        return jsonify(_taak_json(taak, gebruiker_id))

    @app.route("/api/app/taken/<int:taak_id>/stap", methods=["POST"])
    def api_app_taak_stap(taak_id):
        data = _data()
        index = _getal(data.get("stap"))
        uitkomst = None if index is None else vink_stap(get_db(), taak_id, session.get("gebruiker_id"), index, bool(data.get("af")))
        if uitkomst is None:
            return _fout("Deze stap bestaat niet (meer).", 404, "niet_gevonden")
        return jsonify(uitkomst)

    @app.route("/api/app/taken/<int:taak_id>/afronden", methods=["POST"])
    def api_app_taak_afronden(taak_id):
        def actie(db):
            taak = rond_af(db, taak_id, session.get("gebruiker_id"), session.get("gebruiker_naam"))
            if taak is None:
                return {"fout": "niet_gevonden", "melding": "Deze taak staat niet (meer) open voor jou."}, 404
            if taak.get("onvolledig"):
                gedaan, totaal = taak["onvolledig"]
                return {"fout": "onvolledig", "melding": f"Vink eerst alle stappen af ({gedaan} van {totaal})."}, 409
            if taak["klaar"]:
                volgende = taak["volgende"]
                tekst = f"Taak {taak['titel']} is klaar."
                if isinstance(volgende, (date, datetime)):
                    tekst += f" De volgende keer is {volgende.strftime('%d-%m')}."
                return {"melding": tekst}, 200
            nog = ", ".join(m["naam"] for m in vind_taak(db, taak_id)["mensen"] if m["afgerond_op"] is None)
            return {"melding": f"Taak {taak['titel']} is voor jou afgerond. Nog te doen door: {nog}."}, 200

        return eenmalig(actie)
