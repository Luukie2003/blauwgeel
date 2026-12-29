"""Mededelingen op het prikbord: plaatsen (met een foto erbij) en de @-vermeldingen."""

import re

from flask import current_app, url_for
from markupsafe import Markup, escape

import mail
import prikbord_fotos
from helpers.tijd import now_str


# Voor het @taggen van gebruikers in mededelingen/opmerkingen op het
# prikbord. Gebruikersnamen bevatten in de praktijk geen spaties, dus een
# eenvoudige woordmatch is genoeg.
TAG_PATROON = re.compile(r"@([A-Za-z0-9_.\-]+)")


def vind_getagde_gebruikers(db, tekst):
    """Zoekt @naam-vermeldingen in tekst en matcht ze tegen bestaande
    gebruikersnamen (hoofdletterongevoelig). Geeft de bijbehorende
    gebruikersrijen terug, zonder duplicaten."""
    namen = {m.group(1).lower() for m in TAG_PATROON.finditer(tekst)}
    if not namen:
        return []
    gebruikers = db.execute("SELECT * FROM gebruikers").fetchall()
    gezien = set()
    resultaat = []
    for g in gebruikers:
        if g["naam"].lower() in namen and g["id"] not in gezien:
            gezien.add(g["id"])
            resultaat.append(g)
    return resultaat


def stuur_tag_notificaties(db, tekst, wie_plaatste, omschrijving, link):
    """Mailt elke getagde gebruiker (met een e-mailadres, en niet de
    plaatser zelf) een korte melding. Een mislukte mail mag het plaatsen
    van de mededeling/opmerking nooit laten mislukken -- stuur_mail() vangt
    dat zelf al af."""
    for gebruiker in vind_getagde_gebruikers(db, tekst):
        if gebruiker["naam"] == wie_plaatste or not gebruiker["email"]:
            continue
        mail.stuur_mail(
            f"Je bent getagd op het prikbord: {omschrijving}",
            f"{wie_plaatste or 'Iemand'} tagde je op het prikbord:\n\n"
            f"\"{tekst}\"\n\nBekijk het op {link}",
            naar=gebruiker["email"],
        )


def plaats_mededeling(db, tekst, naam, urgent=False, foto=None):
    """Een nieuwe mededeling, op de site of in de app. foto: JPEG-bytes (zie foto_uit_bytes), of None. Wie erin getagd
    is, krijgt een mail."""
    database = current_app.config["DATABASE"]
    afbeelding = prikbord_fotos.bewaar(database, foto) if foto else None
    try:
        db.execute(
            "INSERT INTO mededelingen (tekst, naam, datum, urgent, afbeelding) VALUES (?, ?, ?, ?, ?)",
            (tekst, naam, now_str(), 1 if urgent else 0, afbeelding),
        )
        db.commit()
    except Exception:
        prikbord_fotos.verwijder(database, afbeelding)
        raise
    stuur_tag_notificaties(db, tekst, naam, "nieuwe mededeling", url_for("bijzonderheden", _external=True))


def mededeling_foto_url(mededeling):
    """Waar de foto van een mededeling staat, of None: zonder foto, of als het bestand er niet meer is."""
    if prikbord_fotos.pad(current_app.config["DATABASE"], mededeling["afbeelding"]) is None:
        return None
    return url_for("mededeling_foto", naam=mededeling["afbeelding"])


def met_tags_filter(tekst):
    """Jinja-filter: rendert @naam-vermeldingen als een opvallend label. De
    tekst wordt eerst zelf ge-escaped (het staat verder los van autoescape,
    dus dat gebeurt hier handmatig) en pas daarna vervangen we de
    @vermeldingen door veilige, vaste HTML."""
    escaped = str(escape(tekst or ""))

    def vervang(match):
        return f'<span class="tag-mention">@{escape(match.group(1))}</span>'

    return Markup(TAG_PATROON.sub(vervang, escaped))
