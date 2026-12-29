"""De foto bij een mededeling op het prikbord (2.33.0), bijvoorbeeld van iets wat kapot is.

De bestanden staan naast de database in de map prikbord_fotos, en niet in static: wat daar staat, kan iedereen zonder
inloggen openen. De site geeft ze alleen aan wie is ingelogd (mededeling_foto in routes/dashboard.py). Ze horen niet in
git (de repository is openbaar), en gaan weg als de mededeling wordt verwijderd."""

import re
import secrets
from pathlib import Path

GRENS = 1280  # px, langste zijde: genoeg om op een computer groot te bekijken

_NAAM = re.compile(r"[0-9a-f]{32}\.jpg")


def _map(database_pad):
    return Path(database_pad).resolve().parent / "prikbord_fotos"


def bewaar(database_pad, jpeg):
    """Zet de foto (JPEG, zie helpers.afbeeldingen.foto_uit_bytes) op zijn plek en geeft de bestandsnaam terug."""
    naam = f"{secrets.token_hex(16)}.jpg"
    map_ = _map(database_pad)
    map_.mkdir(exist_ok=True)
    (map_ / naam).write_bytes(jpeg)
    return naam


def pad(database_pad, naam):
    """Het bestand, of None als het er niet (meer) is, zoals na het terugzetten van een back-up van de database."""
    if not _NAAM.fullmatch(naam or ""):
        return None
    bestand = _map(database_pad) / naam
    return bestand if bestand.is_file() else None


def verwijder(database_pad, naam):
    bestand = pad(database_pad, naam)
    if bestand is not None:
        bestand.unlink(missing_ok=True)
