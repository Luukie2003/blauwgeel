from datetime import datetime, timedelta

from flask import Response, g, render_template, request, session

from database import get_db
from helpers import csv_response, format_datum, is_ajax_verzoek, now_str
from pdf import logboek_pdf

# Endpoint -> korte omschrijving van de actie, voor Beheer > Logboek. Alleen
# POSTs die iets belangrijks wijzigen: rechten, geld, assortiment, back-ups
# en instellingen. Gewone dagelijkse handelingen (boeken, tellen, prikbord)
# staan er bewust niet in -- die hebben hun eigen geschiedenis en zouden het
# logboek onleesbaar maken.
LOGBOEK_ACTIES = {
    "login": "Ingelogd",
    "account_nieuw": "Account aangemaakt",
    "account_verwijderen": "Account verwijderd",
    "account_rol_wijzigen": "Rol gewijzigd",
    "account_secties_wijzigen": "Rechten gewijzigd",
    "account_email_wijzigen": "E-mailadres account gewijzigd",
    "account_actief_wisselen": "Account geblokkeerd/geactiveerd",
    "account_wachtwoord_link_versturen": "Wachtwoord-link verstuurd",
    "account_wachtwoord": "Eigen wachtwoord gewijzigd",
    "account_andere_toestellen_uitloggen": "Op alle andere toestellen uitgelogd",
    "account_overal_uitloggen": "Account op alle toestellen uitgelogd",
    "noodstop_dicht": "Noodstop: site en schermen afgesloten",
    "noodstop_open": "Noodstop: site en schermen weer geopend",
    "noodstop_code": "Noodstop: noodcode ingesteld of veranderd",
    "backup_nu": "Back-up gemaakt",
    "opslag_video_opruimen": "Ongebruikte video's verwijderd",
    "backup_herstellen": "Back-up teruggezet",
    "instellingen_pagina": "Algemene instellingen gewijzigd",
    "club_agenda_toevoegen": "Teamagenda toegevoegd",
    "club_agenda_verwijderen": "Teamagenda verwijderd",
    "kassa_telling_goedkeuren": "Kassatelling goedgekeurd",
    "kassa_telling_heropenen": "Kassatelling heropend",
    "kassa_telling_bewerken": "Kassatelling bewerkt",
    "kassa_telling_omzet_corrigeren": "Omzet kassatelling gecorrigeerd",
    "kassa_telling_kaartomzet": "Kaartbetalingen kassatelling gecorrigeerd",
    "kassa_telling_coupures_corrigeren": "Getelde coupures kassa gecorrigeerd",
    "kassa_mutatie_nieuw": "Kassa afdracht/toevoeging geboekt",
    "kassa_mutatie_corrigeren": "Kassa afdracht/toevoeging gecorrigeerd",
    "kluis_telling_goedkeuren": "Kluistelling goedgekeurd",
    "kluis_telling_heropenen": "Kluistelling heropend",
    "kluis_telling_bewerken": "Kluistelling bewerkt",
    "kluis_telling_coupures_corrigeren": "Getelde coupures kluis gecorrigeerd",
    "kluis_mutatie_nieuw": "Kluis storting/opname geboekt",
    "kluis_mutatie_corrigeren": "Kluis storting/opname gecorrigeerd",
    "product_nieuw": "Product aangemaakt",
    "product_bewerken": "Product bewerkt",
    "merk_afspraak_toevoegen": "Afspraak met een merk vastgelegd",
    "merk_afspraak_verwijderen": "Afspraak met een merk verwijderd",
    "product_oude_tellingen": "Oude tellingen omgerekend naar glazen",
    "product_verwijderen": "Product verwijderd",
    "product_archiveren": "Product gearchiveerd",
    "producten_archiveren": "Producten gearchiveerd",
    "product_terugzetten": "Product teruggezet uit het archief",
    "artikel_bewerken": "Artikel (barcode) bewerkt",
    "artikel_verwijderen": "Artikel (barcode) verwijderd",
    "keuken_prijzen": "Verkoopprijzen van de keuken gewijzigd",
    "keuken_instellingen": "Instellingen van de keuken gewijzigd",
    "keuken_opzetten_pagina": "Keuken opgezet (verpakkingen, inkoopprijzen en minimums)",
    "keuken_opnieuw_beginnen": "Geschiedenis van de keuken weggehaald",
    "prognose_verkoopdagen": "Verkoopdagen gewijzigd",
    "prognose_uitzondering_toevoegen": "Kantine open of gesloten gezet",
    "agenda_dag": "Kantine open of gesloten gezet",
    "agenda_evenement_wijzigen": "Evenement op de agenda gewijzigd",
    "agenda_evenement_voor_wie": "Ingevuld voor wie een evenement was",
    "agenda_evenement_mensen": "Ingevuld hoeveel mensen er bij een evenement waren",
    "agenda_evenement_tv": "Affiche van een evenement op de kantine-tv gezet of eraf gehaald",
    "agenda_naam_wijzigen": "Naam bij 'Voor wie' gewijzigd",
    "tellen_dagen": "Dagen sinds de vorige telling nagelopen",
    "looproute_pagina": "Looproute voor het tellen gewijzigd",
    "looproute_wissen": "Looproute voor het tellen gewist",
    "prognose_uitzondering_verwijderen": "Uitzondering op de verkoopdagen verwijderd",
    "prognose_uitzondering_periode_verwijderen": "Uitzondering op de verkoopdagen verwijderd",
    "producten_bulk_bewerken": "Producten in bulk bewerkt",
    "producten_prijzen": "Verkoopprijzen in bulk gewijzigd of klaargezet",
    "prijs_gepland_verwijderen": "Geplande prijswijziging verwijderd",
    "eigen_taak_nieuw": "Taak toegevoegd",
    "eigen_taak_verwijderen": "Taak verwijderd",
    "feest_nieuw": "Feest klaargezet",
    "feest_wijzigen": "Feest gewijzigd",
    "feest_verwijderen": "Feest verwijderd",
    "feest_dias": "Dia's van een feest gekozen",
    "feest_actie": "Actie voor een feest toegevoegd",
    "feest_bardienst": "Bardienst voor een feest toegevoegd",
    "feest_taken": "Taken voor een feest toegevoegd",
    "feest_weg": "Actie, bardienst of taak van een feest weggehaald",
    "feest_op_bestellijst": "Bestelling voor een feest op de bestellijst gezet",
    "producten_minimumvoorraad": "Minimumvoorraad aangepast",
    "producten_besteleenheid": "Besteleenheid in bulk gewijzigd",
    "categorie_verwijderen": "Categorie verwijderd",
    "subcategorie_verwijderen": "Subcategorie verwijderd",
    "telling_regel_corrigeren": "Tellingregel gecorrigeerd",
    "bestelling_verwijderen": "Bestelling verwijderd",
    "club_van_20_lid_verwijderen": "Club van 20-lid verwijderd",
    "club_van_20_aanmelding_goedkeuren": "Club van 20-aanmelding goedgekeurd",
    "club_van_20_aanmelding_afwijzen": "Club van 20-aanmelding afgewezen",
    "stemvraag_verwijderen": "Stemming verwijderd",
    "seizoensrapport_historie": "Omzet van een eerder seizoen ingevuld",
    "kiosk_tv_koppelen": "Tv gekoppeld",
    "kiosk_tv_verwijderen": "Tv ontkoppeld",
}

# Dezelfde handelingen in de app (handterminal en tablet), 2.29.0. De omschrijving is de melding die de app teruggeeft,
# met erbij welk toestel het was; een route die er meer over kan zeggen, zet die tekst in g.logboek_tekst. De eerste twee
# schrijven zelf (met de oude en de nieuwe waarde) en staan hier alleen voor hun naam.
APP_ACTIES = {
    "api_app_product_instellingen": "Product bewerkt",
    "api_app_product_bewerken": "Product bewerkt",
    "api_app_product_foto": "Product bewerkt",
    "tablet_code_inloggen": "Ingelogd in de app",
    "api_app_artikel": LOGBOEK_ACTIES["artikel_bewerken"],
    "api_app_artikel_verwijderen": LOGBOEK_ACTIES["artikel_verwijderen"],
    "api_app_kassa_goedkeuren": LOGBOEK_ACTIES["kassa_telling_goedkeuren"],
    "api_app_kluis_goedkeuren": LOGBOEK_ACTIES["kluis_telling_goedkeuren"],
    "api_app_kassa_mutatie": LOGBOEK_ACTIES["kassa_mutatie_nieuw"],
    "api_app_kluis_mutatie": LOGBOEK_ACTIES["kluis_mutatie_nieuw"],
    "api_app_telling_regel_corrigeren": LOGBOEK_ACTIES["telling_regel_corrigeren"],
    "api_app_keuken_prijzen": LOGBOEK_ACTIES["keuken_prijzen"],
    "api_app_keuken_instellingen": LOGBOEK_ACTIES["keuken_instellingen"],
    "api_app_verkoopdagen": LOGBOEK_ACTIES["prognose_verkoopdagen"],
    "api_app_tellen_dagen": LOGBOEK_ACTIES["tellen_dagen"],
    "api_app_looproute": LOGBOEK_ACTIES["looproute_pagina"],
    "api_app_aanmelding_goedkeuren": LOGBOEK_ACTIES["club_van_20_aanmelding_goedkeuren"],
    "api_app_aanmelding_afwijzen": LOGBOEK_ACTIES["club_van_20_aanmelding_afwijzen"],
    "api_app_tv_koppelen": LOGBOEK_ACTIES["kiosk_tv_koppelen"],
}

TOONBARE_DAGEN = (7, 30, 90, 365)
STANDAARD_DAGEN = 30
MAX_REGELS = 500
MAX_REGELS_EXPORT = 5000
MAX_OMSCHRIJVING = 300


def _aantal_flashes():
    return len(session.get("_flashes", []))


def schrijf_logboek(db, endpoint, omschrijving=None):
    """Voegt 1 regel toe aan het logboek. Los beschikbaar zodat een route
    iets kan loggen dat het centrale mechanisme niet ziet; dat slaat dit
    verzoek daarna over."""
    logboek_overslaan()
    _voeg_toe(db, endpoint, omschrijving)


def _voeg_toe(db, endpoint, omschrijving):
    db.execute(
        """INSERT INTO logboek (datum, gebruiker_id, gebruiker_naam, endpoint, actie, omschrijving)
           VALUES (?, ?, ?, ?, ?, ?)""",
        (
            now_str(),
            session.get("gebruiker_id"),
            session.get("gebruiker_naam"),
            endpoint,
            LOGBOEK_ACTIES.get(endpoint) or APP_ACTIES.get(endpoint, endpoint),
            (omschrijving or "")[:MAX_OMSCHRIJVING] or None,
        ),
    )
    db.commit()


def logboek_overslaan():
    """Dit verzoek hoeft niet (nog eens) in het logboek: de route schreef het zelf al, er veranderde niets, of de app
    stuurde dezelfde actie opnieuw."""
    g.logboek_geschreven = True


def toestel():
    """'via de tablet' of 'via de handterminal', naar hoe de app zich meldt (App.userAgentNaam)."""
    return "via de tablet" if "KantineTablet" in request.headers.get("User-Agent", "") else "via de handterminal"


def _omschrijving_app(response):
    """De omschrijving van een actie uit de app, of None als er niets te loggen valt (mislukt, of vandaag al ingelogd)."""
    inhoud = response.get_json(silent=True) if response.is_json else None
    if response.status_code != 200 or not isinstance(inhoud, dict) or inhoud.get("fout"):
        return None
    if request.endpoint == "tablet_code_inloggen":
        # De app vraagt de code een paar keer per avond: één regel per persoon per dag is genoeg.
        if not inhoud.get("geldig") or get_db().execute(
            "SELECT 1 FROM logboek WHERE gebruiker_id = ? AND endpoint = ? AND datum >= ? LIMIT 1",
            (session.get("gebruiker_id"), request.endpoint, now_str()[:10]),
        ).fetchone():
            return None
        return toestel()
    tekst = g.get("logboek_tekst") or inhoud.get("melding") or ""
    return f"{tekst} ({toestel()})".strip()


def _omschrijving_uit_flashes(vanaf):
    """De melding die de gebruiker na de actie zelf zag is al een nette
    Nederlandse omschrijving ("Account 'Piet' aangemaakt.") -- die hergebruiken
    we i.p.v. per route een eigen tekst bij te houden. None als er geen
    succesmelding was, of er een foutmelding bij zat (dan is de actie niet
    doorgegaan en loggen we niets)."""
    nieuwe = session.get("_flashes", [])[vanaf:]
    if any(categorie == "error" for categorie, _ in nieuwe):
        return None
    succes = [tekst for categorie, tekst in nieuwe if categorie == "success"]
    return " ".join(succes)


def register_routes(app):
    @app.before_request
    def logboek_onthoud_flashes():
        g.logboek_flashes_voor = _aantal_flashes()
        g.pop("logboek_geschreven", None)
        g.pop("logboek_tekst", None)

    @app.after_request
    def logboek_vastleggen(response):
        # De route schreef het logboek al zelf (zie schrijf_logboek), bijvoorbeeld omdat de sessie daarna leeg is.
        if g.pop("logboek_geschreven", False):
            return response
        if request.method == "POST" and request.endpoint in APP_ACTIES:
            omschrijving = _omschrijving_app(response)
            if omschrijving is not None:
                _voeg_toe(get_db(), request.endpoint, omschrijving)
            return response
        if request.method != "POST" or request.endpoint not in LOGBOEK_ACTIES:
            return response
        # Is een eerdere before_request (CSRF, inloggen, rechten) de aanvraag
        # al komen afkappen, dan is de actie zelf nooit uitgevoerd.
        if "logboek_flashes_voor" not in g:
            return response
        # Alleen een afgeronde actie: een redirect na het opslaan, of (AJAX)
        # een gewoon 200. Een 200-pagina van een niet-AJAX-POST is het
        # formulier dat opnieuw getoond wordt met een fout.
        afgerond = 300 <= response.status_code < 400 or (
            response.status_code == 200 and is_ajax_verzoek()
        )
        if not afgerond:
            return response
        omschrijving = _omschrijving_uit_flashes(g.logboek_flashes_voor)
        if omschrijving is None:
            return response
        _voeg_toe(get_db(), request.endpoint, omschrijving)
        return response

    def _gekozen_filter():
        dagen = request.args.get("dagen", STANDAARD_DAGEN, type=int)
        if dagen not in TOONBARE_DAGEN:
            dagen = STANDAARD_DAGEN
        return dagen, request.args.get("gebruiker", "").strip()

    def _haal_regels(db, dagen, gebruiker_filter, limiet):
        sinds = (datetime.now() - timedelta(days=dagen - 1)).strftime("%Y-%m-%d 00:00")
        voorwaarden = ["datum >= ?"]
        parameters = [sinds]
        if gebruiker_filter:
            voorwaarden.append("gebruiker_naam = ?")
            parameters.append(gebruiker_filter)
        return db.execute(
            f"""SELECT * FROM logboek WHERE {' AND '.join(voorwaarden)}
                ORDER BY datum DESC, id DESC LIMIT ?""",
            (*parameters, limiet),
        ).fetchall()

    @app.route("/logboek")
    def logboek():
        dagen, gebruiker_filter = _gekozen_filter()
        db = get_db()
        regels = _haal_regels(db, dagen, gebruiker_filter, MAX_REGELS + 1)
        namen = [
            r["gebruiker_naam"]
            for r in db.execute(
                "SELECT DISTINCT gebruiker_naam FROM logboek WHERE gebruiker_naam IS NOT NULL ORDER BY gebruiker_naam"
            ).fetchall()
        ]
        return render_template(
            "logboek.html",
            regels=regels[:MAX_REGELS],
            te_veel=len(regels) > MAX_REGELS,
            max_regels=MAX_REGELS,
            gekozen_dagen=dagen,
            toonbare_dagen=TOONBARE_DAGEN,
            gebruiker_filter=gebruiker_filter,
            namen=namen,
        )

    @app.route("/logboek/csv")
    def logboek_csv_route():
        dagen, gebruiker_filter = _gekozen_filter()
        regels = _haal_regels(get_db(), dagen, gebruiker_filter, MAX_REGELS_EXPORT)
        return csv_response(
            "logboek.csv",
            ["Moment", "Wie", "Actie", "Details"],
            [(format_datum(r["datum"]), r["gebruiker_naam"] or "", r["actie"], r["omschrijving"] or "") for r in regels],
        )

    @app.route("/logboek/pdf")
    def logboek_pdf_route():
        dagen, gebruiker_filter = _gekozen_filter()
        regels = _haal_regels(get_db(), dagen, gebruiker_filter, MAX_REGELS_EXPORT)
        periode = "Laatste jaar" if dagen == 365 else f"Laatste {dagen} dagen"
        if gebruiker_filter:
            periode += f"  -  {gebruiker_filter}"
        return Response(
            logboek_pdf(
                [
                    {
                        "moment": format_datum(r["datum"]),
                        "wie": r["gebruiker_naam"] or "-",
                        "actie": r["actie"],
                        "details": r["omschrijving"] or "",
                    }
                    for r in regels
                ],
                periode,
            ),
            mimetype="application/pdf",
            headers={"Content-Disposition": "inline; filename=logboek.pdf"},
        )
