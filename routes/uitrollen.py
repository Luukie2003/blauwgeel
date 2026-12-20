from flask import current_app, jsonify, request

import app_updates
import uitrollen

# Wat er maximaal als body wordt geaccepteerd: het verzoek bevat niets dan een korte JSON.
MAX_BODY_BYTES = 2048


def register_routes(app):
    """Zie uitrollen.py. Beveiligd met een handtekening (geen sessie en geen CSRF-token,
    want dit wordt door een script aangeroepen); uitgeschakeld zonder geheim op de server."""

    @app.route("/uitrollen", methods=["POST"])
    def uitrollen_endpoint():
        geheim = uitrollen.lees_geheim()
        if geheim is None:
            return jsonify({"fout": "niet beschikbaar"}), 404
        if (request.content_length or 0) > MAX_BODY_BYTES:
            return jsonify({"fout": "ongeldige handtekening"}), 403
        body = request.get_data(cache=False)
        if not uitrollen.controleer_handtekening(
            geheim,
            request.headers.get("X-Uitrol-Tijd"),
            request.headers.get("X-Uitrol-Handtekening"),
            body,
        ):
            return jsonify({"fout": "ongeldige handtekening"}), 403

        # Met de rooktest: na het ophalen worden alle pagina's met de nieuwe code geopend op een kopie van de database.
        resultaat = uitrollen.werk_code_bij(uitrollen.BASE_DIR, rooktest_database=current_app.config["DATABASE"])
        antwoord = jsonify(resultaat)
        antwoord.status_code = 200 if resultaat["ok"] else 500
        if resultaat["ok"] and resultaat["gewijzigd"]:
            # Pas herstarten nadat het antwoord is verstuurd, anders breekt dit verzoek zelf af.
            antwoord.call_on_close(uitrollen.herstart_web_app)
        return antwoord

    @app.route("/uitrollen/app/<naam>", methods=["POST"])
    def uitrollen_app(naam):
        """Een nieuwe versie van een app (zie app_updates.py), van scripts/zet_live.py: de APK als body, de versie in
        X-App-Versie en X-App-Code. Beveiligd met dezelfde handtekening als het live zetten, over de naam, de versie en
        de APK samen (app_updates.te_ondertekenen)."""
        geheim = uitrollen.lees_geheim()
        if geheim is None:
            return jsonify({"fout": "niet beschikbaar"}), 404
        if (request.content_length or 0) > app_updates.MAX_GROOTTE:
            return jsonify({"fout": "te groot"}), 413
        body = request.get_data(cache=False)
        versie, code = request.headers.get("X-App-Versie", ""), request.headers.get("X-App-Code", "")
        if not uitrollen.controleer_handtekening(
            geheim,
            request.headers.get("X-Uitrol-Tijd"),
            request.headers.get("X-Uitrol-Handtekening"),
            app_updates.te_ondertekenen(naam, versie, code, body),
        ):
            return jsonify({"fout": "ongeldige handtekening"}), 403
        try:
            gegevens, nieuw = app_updates.bewaar(current_app.config["DATABASE"], naam, versie, code, body)
        except ValueError as fout:
            return jsonify({"fout": str(fout)}), 400
        return jsonify({"ok": True, "nieuw": nieuw, **gegevens})

    @app.route("/status")
    def status_pagina():
        """Welke versie draait er nu? Voor het uitroll-script, dat hiermee controleert dat de nieuwe
        code echt actief is, en welke versie van de apps er klaarstaat om in de app bij te werken."""
        from wijzigingen import HUIDIGE_VERSIE

        apps = {naam: (app_updates.info(current_app.config.get("DATABASE"), naam) or {}).get("versie")
                for naam in app_updates.APPS}
        return jsonify({"versie": HUIDIGE_VERSIE, "commit": _OPGESTART_ALS, "apps": apps})


# De code die bij het starten van dit proces op schijf stond: dat is wat er daadwerkelijk draait,
# ook als er daarna al weer nieuwere code is opgehaald maar de app nog niet is herstart.
_OPGESTART_ALS = uitrollen.huidige_commit()
