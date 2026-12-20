"""De nieuwste versie van de handterminal-app, om in de app zelf bij te werken (2.31.0).

Tot 3.4.0 ging een nieuwe versie van de app via de Drive: downloaden op de Zebra en met de hand installeren. Nu zet het
script dat de site live zet (scripts/zet_live.py) de nieuwe APK ook op de server (POST /uitrollen/app/<naam>, met
dezelfde handtekening als het live zetten zelf). De app ziet op het startscherm dat er een nieuwere is en haalt hem op
(/api/app/download/<naam>.apk, met de inlog van de app); Android vraagt dan of hij geïnstalleerd mag worden.

De bestanden staan naast de database in de map app_updates (niet in git: de repository is openbaar en een APK is groot):
<naam>.apk en <naam>.json met {"versie", "code", "grootte", "sha256", "geplaatst"}. Een APK die niet met de vaste sleutel
is ondertekend, installeert Android niet over de bestaande heen; dat controleert zet_live.py vóór het versturen.
"""

import hashlib
import json
import os
import re
import tempfile
from datetime import datetime
from pathlib import Path

# Welke apps zichzelf kunnen bijwerken. De tablet-app ("Kantine Beheer") deelt de code, maar heeft (nog) geen APK op de
# server: daar blijft het de melding dat er een nieuwe versie is.
APPS = ("handterminal",)
MAX_GROOTTE = 18 * 1024 * 1024  # ruim onder de uploadgrens van de site (MAX_CONTENT_LENGTH)
_VERSIE = re.compile(r"\d{1,3}(\.\d{1,3}){1,3}")


def _map(database_pad):
    return Path(database_pad).resolve().parent / "app_updates"


def apk_pad(database_pad, naam):
    return _map(database_pad) / f"{naam}.apk"


def info(database_pad, naam):
    """{"versie", "code", "grootte", "sha256", "geplaatst"} van de APK op de server, of None (geen, of niet compleet)."""
    if naam not in APPS or not database_pad:
        return None
    try:
        gegevens = json.loads((_map(database_pad) / f"{naam}.json").read_text(encoding="utf-8"))
        if apk_pad(database_pad, naam).stat().st_size != gegevens["grootte"]:
            return None  # half geschreven of vervangen zonder de gegevens: liever niets dan een kapotte download
    except (OSError, ValueError, KeyError, TypeError):
        return None
    return gegevens


def te_ondertekenen(naam, versie, code, inhoud):
    """Wat de handtekening van een upload dekt: de app, de versie en de APK zelf (zie uitrollen.maak_handtekening)."""
    return f"{naam}|{versie}|{code}|".encode() + inhoud


def versie_tuple(versie):
    return tuple(int(deel) for deel in versie.split("."))


def bewaar(database_pad, naam, versie, code, inhoud, nu=None):
    """Zet een nieuwe APK klaar. Geeft (gegevens, nieuw): nieuw is False als precies deze al klaarstond. ValueError bij
    iets dat geen APK van een bekende app is, of een versie die niet nieuwer is dan wat er al staat."""
    if naam not in APPS:
        raise ValueError(f"onbekende app: {naam}")
    if not isinstance(versie, str) or not _VERSIE.fullmatch(versie):
        raise ValueError(f"ongeldige versie: {versie!r}")
    try:
        code = int(code)
    except (TypeError, ValueError):
        raise ValueError(f"ongeldige versiecode: {code!r}") from None
    if code < 1:
        raise ValueError(f"ongeldige versiecode: {code}")
    if not inhoud or len(inhoud) > MAX_GROOTTE or not inhoud.startswith(b"PK\x03\x04"):
        raise ValueError("dit is geen APK (of hij is te groot)")
    sha256 = hashlib.sha256(inhoud).hexdigest()
    huidig = info(database_pad, naam)
    if huidig and huidig["sha256"] == sha256:
        return huidig, False
    if huidig and code <= huidig["code"]:
        raise ValueError(f"versiecode {code} is niet hoger dan die op de server ({huidig['code']}, versie {huidig['versie']})")
    gegevens = {
        "versie": versie, "code": code, "grootte": len(inhoud), "sha256": sha256,
        "geplaatst": (nu or datetime.now()).strftime("%Y-%m-%d %H:%M"),
    }
    map_ = _map(database_pad)
    map_.mkdir(exist_ok=True)
    # Eerst de APK, dan de gegevens, allebei in één keer op hun plek: een app die tussendoor kijkt, ziet de oude
    # gegevens met een APK van een andere grootte en krijgt dus even niets (zie info), nooit een verkeerde download.
    for doel, data in ((apk_pad(database_pad, naam), inhoud),
                       (map_ / f"{naam}.json", json.dumps(gegevens).encode("utf-8"))):
        with tempfile.NamedTemporaryFile(dir=map_, suffix=".tmp", delete=False) as f:
            f.write(data)
            tijdelijk = f.name
        os.replace(tijdelijk, doel)
    return gegevens, True
