"""Haalt een weersverwachting op (Open-Meteo -- gratis, geen account of
API-sleutel nodig) en zet 'm in de database. Wordt samen met de
teamagenda's (agenda.py) gebruikt om in te schatten hoe druk een dag wordt:
mooi weer plus een thuiswedstrijd trekt meer mensen dan een wedstrijd bij
regen.

Bedoeld om dagelijks te draaien via een PythonAnywhere Scheduled Task, net
als agenda.py en backup.py:

    python3 weer.py

Gebruikt alleen de standaardbibliotheek -- geen virtualenv nodig."""

import tijdzone  # noqa: F401  (het weer per Nederlandse dag)

import json
from datetime import datetime
import sqlite3
from pathlib import Path
from urllib.request import urlopen

BASE_DIR = Path(__file__).parent
DB_PAD = BASE_DIR / "voorraad.db"
TIMEOUT_SECONDEN = 15

# Coördinaten van Groningen (Kooiweg, 9722 BZ) -- pas aan bij verhuizing
# van de club. Voor een weersverwachting is stadsniveau precies genoeg,
# het weer verschilt niet merkbaar binnen een stad.
LATITUDE = 53.21917
LONGITUDE = 6.56667

VOORSPELLING_DAGEN = 10

# Vereenvoudigde vertaling van de WMO-weercodes die Open-Meteo gebruikt.
WEERCODE_LABELS = {
    0: "helder",
    1: "overwegend helder",
    2: "half bewolkt",
    3: "bewolkt",
    45: "mist",
    48: "mist",
    51: "lichte motregen",
    53: "motregen",
    55: "motregen",
    61: "lichte regen",
    63: "regen",
    65: "zware regen",
    71: "lichte sneeuw",
    73: "sneeuw",
    75: "zware sneeuw",
    80: "regenbuien",
    81: "regenbuien",
    82: "zware regenbuien",
    95: "onweer",
    96: "onweer met hagel",
    99: "onweer met hagel",
}


def weer_label(weercode):
    return WEERCODE_LABELS.get(weercode, "onbekend")


# Puur voor het kantine scherm (zie bereken_komende_thuiswedstrijden in
# helpers.py) -- een emoji kost geen icoonbibliotheek en werkt overal.
WEERCODE_ICONEN = {
    0: "☀️",
    1: "🌤️",
    2: "⛅",
    3: "☁️",
    45: "🌫️",
    48: "🌫️",
    51: "🌦️",
    53: "🌦️",
    55: "🌧️",
    61: "🌧️",
    63: "🌧️",
    65: "🌧️",
    71: "🌨️",
    73: "🌨️",
    75: "❄️",
    80: "🌦️",
    81: "🌧️",
    82: "⛈️",
    95: "⛈️",
    96: "⛈️",
    99: "⛈️",
}


def weer_icoon(weercode):
    return WEERCODE_ICONEN.get(weercode, "🌡️")


def haal_voorspelling_op():
    """Haalt de dagelijkse verwachting op. Gooit een uitzondering door bij
    een netwerkfout; de aanroeper bepaalt hoe dat afgehandeld wordt."""
    url = (
        "https://api.open-meteo.com/v1/forecast"
        f"?latitude={LATITUDE}&longitude={LONGITUDE}"
        "&daily=weathercode,temperature_2m_max,precipitation_probability_max"
        f"&timezone=Europe%2FAmsterdam&forecast_days={VOORSPELLING_DAGEN}"
    )
    with urlopen(url, timeout=TIMEOUT_SECONDEN) as response:
        data = json.loads(response.read().decode("utf-8"))
    dagen = data["daily"]
    return [
        {
            "datum": datum,
            "max_temp": dagen["temperature_2m_max"][i],
            "neerslag_kans": dagen["precipitation_probability_max"][i],
            "weercode": dagen["weathercode"][i],
        }
        for i, datum in enumerate(dagen["time"])
    ]


def ververs_weer(db_pad=None, mislukt=None):
    """Haalt de verwachting op en vervangt de inhoud van de
    weer_voorspelling-tabel. Geeft het aantal weggeschreven dagen terug, of
    None als het ophalen mislukte. Geef je een lijst mee als 'mislukt', dan
    komt de reden daarin (voor de geplande taken)."""
    db_pad = db_pad or DB_PAD
    if not Path(db_pad).exists():
        print("[weer] Database bestaat nog niet -- niets te doen.")
        return None
    try:
        voorspelling = haal_voorspelling_op()
    except Exception as fout:
        print(f"[weer] Ophalen mislukt: {fout}")
        if mislukt is not None:
            mislukt.append(str(fout))
        return None

    conn = sqlite3.connect(db_pad)
    conn.execute(
        """CREATE TABLE IF NOT EXISTS weer_historie (
               datum TEXT PRIMARY KEY, max_temp REAL, neerslag_kans INTEGER, bijgewerkt_op TEXT)"""
    )
    nu = datetime.now().strftime("%Y-%m-%d %H:%M")
    for dag in voorspelling:
        # Per dag de laatst bekende verwachting bewaren, ook als de dag voorbij is.
        conn.execute(
            """INSERT INTO weer_historie (datum, max_temp, neerslag_kans, bijgewerkt_op)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(datum) DO UPDATE SET max_temp = excluded.max_temp,
                   neerslag_kans = excluded.neerslag_kans, bijgewerkt_op = excluded.bijgewerkt_op""",
            (dag["datum"], dag["max_temp"], dag["neerslag_kans"], nu),
        )
    conn.execute("DELETE FROM weer_voorspelling")
    for dag in voorspelling:
        conn.execute(
            """INSERT INTO weer_voorspelling (datum, max_temp, neerslag_kans, weercode)
               VALUES (?, ?, ?, ?)""",
            (dag["datum"], dag["max_temp"], dag["neerslag_kans"], dag["weercode"]),
        )
    conn.commit()
    conn.close()
    print(f"[weer] {len(voorspelling)} dagen weersvoorspelling bijgewerkt")
    return len(voorspelling)


def dagelijkse_taak(db_pad=None):
    """Wat de PythonAnywhere-taak elke dag doet: het weer verversen en de uitkomst vastleggen voor de geplande taken
    (taakstatus.py)."""
    import taakstatus

    mislukt = []
    try:
        aantal = ververs_weer(db_pad, mislukt=mislukt)
    except Exception as fout:
        taakstatus.registreer("weer", False, f"Verversen gecrasht: {fout}", db_pad=db_pad)
        raise
    if aantal is not None:
        taakstatus.registreer("weer", True, f"Verwachting voor {aantal} dagen", db_pad=db_pad)
    elif mislukt:
        taakstatus.registreer("weer", False, f"Ophalen mislukt: {mislukt[0]}", db_pad=db_pad)
    return aantal


if __name__ == "__main__":
    dagelijkse_taak()
