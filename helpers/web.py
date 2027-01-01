"""Kleine hulpjes voor verzoeken en antwoorden: CSRF, AJAX, CSV, veilige redirects, weergavemodus."""

import csv
import io
import re
import secrets

from flask import Response, request, session, url_for

from helpers.tijd import vandaag_amsterdam


def csv_response(bestandsnaam, kop, rijen):
    """Bouwt een CSV-downloadresponse. kop: lijst kolomnamen, rijen: lijst
    van lijsten/tuples in dezelfde volgorde. Puntkomma als scheidingsteken
    en een UTF-8 BOM vooraan, want dat is wat Excel met een Nederlandse
    landinstelling verwacht om het bestand meteen goed te openen."""
    buffer = io.StringIO()
    schrijver = csv.writer(buffer, delimiter=";")
    schrijver.writerow(kop)
    schrijver.writerows(rijen)
    return Response(
        "﻿" + buffer.getvalue(),
        mimetype="text/csv",
        headers={"Content-Disposition": f"attachment; filename={bestandsnaam}"},
    )


def csrf_token():
    """Geeft het CSRF-token voor de huidige sessie terug, en maakt er een aan
    als die nog niet bestaat. Wordt zowel gebruikt om het verborgen
    formuliersveld te vullen (via de context_processor) als om binnenkomende
    POSTs tegen te controleren (csrf_beschermen)."""
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_hex(32)
    return session["csrf_token"]


LOKALE_HOSTS = ("localhost", "127.0.0.1")


def externe_url(endpoint, **waarden):
    """Een volledige URL voor buiten de site, zoals een agenda-link. Live altijd https: de site bestaat alleen via https
    (HSTS, zie app.py), ook als de proxy het verzoek als http doorgeeft. Lokaal (de testserver) zoals het verzoek binnenkwam."""
    if request.host.split(":")[0] not in LOKALE_HOSTS:
        waarden["_scheme"] = "https"
    return url_for(endpoint, _external=True, **waarden)


def is_ajax_verzoek():
    """Detecteert of dit verzoek via de JS-laag (fetch, zie base.html) is
    verstuurd i.p.v. een gewone formulier-submit -- zulke routes geven dan
    JSON terug in plaats van een redirect, zodat de pagina niet hoeft te
    herladen voor een simpele statuswijziging."""
    return request.headers.get("X-Requested-With") == "fetch"


def veilig_redirect_pad(pad, fallback):
    """Voorkomt een open redirect via de 'next'-parameter na het inloggen:
    alleen een pad op de eigen site wordt geaccepteerd. //evil.nl en
    /\\evil.nl worden door sommige browsers als protocol-relatieve URL naar
    een externe site geïnterpreteerd, dus die worden expliciet geweigerd."""
    if not pad or not pad.startswith("/") or pad.startswith("//") or pad.startswith("/\\"):
        return fallback
    return pad


# Waar een formulier na het opslaan heen gaat (2.31.0): het veld 'terug' noemt de pagina waar het vandaan kwam.
TERUG_NAAR = {
    "agenda": "agenda",
    "koppelen": "agenda_koppelen",
    "overzicht": "dashboard",
    "terugblik": "prognose_terugblik",
    "tellen": "tellen_dagen",
    "wedstrijden": "wedstrijden_overzicht",
    "prognose": "prognose_pagina",
}
_ANKER = re.compile(r"[a-z0-9-]{1,40}")
_MAAND = re.compile(r"20\d\d-(0[1-9]|1[0-2])")


def terug_url(standaard, dag=None):
    """De pagina uit het veld 'terug' (zie TERUG_NAAR), met het veld 'anker' erachter (zoals 'dag-2026-12-19', zodat je
    terugkomt bij de dag waar je was); zonder 'terug' de url 'standaard'. Van de agenda gaan de gekozen periode (dagen) en
    de maand op de kalender mee, van het nalopen vóór het tellen waar je daarna heen wilde (verder). dag: de dag (date) waar
    het over ging; op de agenda kom je zonder 'anker' bij die dag uit, ook als hij in een andere maand staat."""
    endpoint = TERUG_NAAR.get(request.form.get("terug") or "")
    if endpoint is None:
        return standaard
    args = {}
    anker = request.form.get("anker") or ""
    if endpoint == "agenda":
        if (request.form.get("dagen") or "").isdigit():
            args["dagen"] = int(request.form["dagen"])
        maand = request.form.get("maand") or ""
        if dag is not None and not anker:
            anker, maand = f"dag-{dag.isoformat()}", maand and dag.isoformat()[:7]
        if _MAAND.fullmatch(maand) and maand != vandaag_amsterdam().isoformat()[:7]:
            args["maand"] = maand
    if endpoint == "tellen_dagen" and request.form.get("verder") in ("lopen", "tellen"):
        args["verder"] = request.form["verder"]
    return url_for(endpoint, **args) + (f"#{anker}" if _ANKER.fullmatch(anker) else "")
