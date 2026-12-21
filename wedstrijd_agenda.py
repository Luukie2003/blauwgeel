"""Je eigen wedstrijden in je telefoonagenda (2.32.0).

Op de Wedstrijden-pagina vink je aan bij welke thuiswedstrijden je bent. Met je eigen, geheime link haalt een agenda-app
(Apple Agenda, Google Agenda) ze op als iCalendar-bestand (RFC 5545); zo'n app kan niet inloggen, dus het token in de link
is de sleutel. Per dag staat er één afspraak:

- hij begint bij de aftrap van je eerste wedstrijd, of 1 u 15 eerder als dat de eerste thuiswedstrijd van die dag is;
- hij eindigt bij het eind van je laatste wedstrijd, of een uur later als dat de laatste thuiswedstrijd van die dag is.

Een wedstrijd duurt 1 u 45 (2 x 45 minuten en een kwartier rust): de teamagenda's geven alleen de aanvang. Een afgelaste
wedstrijd telt niet mee, ook niet als eerste of laatste van de dag; is alles wat je hebt aangevinkt afgelast, dan staat de
dag er niet meer in en haalt de agenda-app de afspraak weg. De app haalt de link zelf opnieuw op (de link vraagt om elk
uur), dus een andere aanvang of een afgelasting komt vanzelf door. Verzet de teamagenda een wedstrijd naar een andere dag,
dan gaat je vinkje mee (agenda.py).

Elke dag heeft een vaste UID per account, zodat de agenda-app een afspraak bijwerkt in plaats van hem dubbel te zetten."""

import re
import secrets
from datetime import date, datetime, time, timedelta, timezone

from agenda import CLUBNAAM
from helpers.tijd import now_str
from helpers.wedstrijden import bepaal_tegenstander

WEDSTRIJD_DUUR = timedelta(minutes=105)  # 2 x 45 minuten en een kwartier rust
VOOR_DE_EERSTE = timedelta(minutes=75)  # bij de eerste thuiswedstrijd van de dag ben je er 1 u 15 eerder
NA_DE_LAATSTE = timedelta(hours=1)  # en na de laatste thuiswedstrijd van de dag blijf je nog een uur
TERUG_DAGEN = 365  # zo lang blijven wedstrijden die geweest zijn in je agenda staan
VERVERSEN = "PT1H"  # hoe vaak de agenda-app de link opnieuw ophaalt (Google Agenda bepaalt dat zelf)
TOKEN_PATROON = re.compile(r"[A-Za-z0-9_-]{20,64}")
UID_DOMEIN = "kantineblauwgeel.nl"
# Ons eigen veld (zie THUIS_LOCATIE in agenda.py): zo kan de agenda-app de route en de reistijd geven.
THUIS_ADRES = "Sportpark Coendersborg, Kooiweg 4, 9722 BZ Groningen"
TIJDZONE = "Europe/Amsterdam"
# Wat na de clubnaam in een teamnaam staat: "Blauw Geel'15 JO19-1" -> "JO19-1", "Blauw Geel'15 18+1" -> "18+1".
_TEAM_NA_CLUB = re.compile(rf"{re.escape(CLUBNAAM.split()[-1])}\S*\s+(.+)$", re.IGNORECASE)

# De Nederlandse tijd met zomer- en wintertijd (de regels sinds 1996), want elke tijd met een TZID moet een eigen
# VTIMEZONE hebben (RFC 5545, 3.6.5).
_VTIMEZONE = [
    "BEGIN:VTIMEZONE",
    f"TZID:{TIJDZONE}",
    f"X-LIC-LOCATION:{TIJDZONE}",
    "BEGIN:DAYLIGHT",
    "TZOFFSETFROM:+0100",
    "TZOFFSETTO:+0200",
    "TZNAME:CEST",
    "DTSTART:19700329T020000",
    "RRULE:FREQ=YEARLY;BYMONTH=3;BYDAY=-1SU",
    "END:DAYLIGHT",
    "BEGIN:STANDARD",
    "TZOFFSETFROM:+0200",
    "TZOFFSETTO:+0100",
    "TZNAME:CET",
    "DTSTART:19701025T030000",
    "RRULE:FREQ=YEARLY;BYMONTH=10;BYDAY=-1SU",
    "END:STANDARD",
    "END:VTIMEZONE",
]


# ---------- Vinkjes en de link ----------


def aanwezig_ids(db, gebruiker_id):
    """De wedstrijden (id's) die dit account heeft aangevinkt."""
    return {r[0] for r in db.execute("SELECT wedstrijd_id FROM wedstrijd_aanwezig WHERE gebruiker_id = ?", (gebruiker_id,))}


def zet_aanwezig(db, gebruiker_id, wedstrijd_id, aanwezig):
    """Aan- of uitvinken. Committen doet de aanroeper."""
    if aanwezig:
        db.execute(
            "INSERT OR IGNORE INTO wedstrijd_aanwezig (gebruiker_id, wedstrijd_id, aangevinkt_op) VALUES (?, ?, ?)",
            (gebruiker_id, wedstrijd_id, now_str()),
        )
    else:
        db.execute("DELETE FROM wedstrijd_aanwezig WHERE gebruiker_id = ? AND wedstrijd_id = ?", (gebruiker_id, wedstrijd_id))


def link_token(db, gebruiker_id):
    """Het token van de link van dit account, of None als die er nog niet is."""
    rij = db.execute("SELECT token FROM wedstrijd_agenda_links WHERE gebruiker_id = ?", (gebruiker_id,)).fetchone()
    return rij["token"] if rij else None


def maak_link(db, gebruiker_id):
    """Een nieuw token voor de link; een oud token werkt daarna niet meer. Committen doet de aanroeper."""
    token = secrets.token_urlsafe(24)
    db.execute(
        "INSERT OR REPLACE INTO wedstrijd_agenda_links (gebruiker_id, token, aangemaakt_op) VALUES (?, ?, ?)",
        (gebruiker_id, token, now_str()),
    )
    return token


def gebruiker_bij_token(db, token):
    """Het account bij een link, of None: een onbekend of vervangen token, of een geblokkeerd account."""
    if not TOKEN_PATROON.fullmatch(token or ""):
        return None
    return db.execute(
        """SELECT g.id, g.naam FROM wedstrijd_agenda_links l JOIN gebruikers g ON g.id = l.gebruiker_id
           WHERE l.token = ? AND g.actief = 1""",
        (token,),
    ).fetchone()


# ---------- De afspraken ----------


def _moment(datum, tijd):
    return datetime.combine(date.fromisoformat(datum), time.fromisoformat(tijd))


def dag_afspraken(db, gebruiker_id, vanaf):
    """Per dag vanaf 'vanaf' (date) met minstens één aangevinkte thuiswedstrijd die doorgaat:
    {'datum', 'begin', 'eind', 'eerste_van_de_dag', 'laatste_van_de_dag', 'wedstrijden', 'afgelast', 'zonder_tijd'}.
    begin en eind zijn None als van geen van je wedstrijden die dag de aanvang bekend is: dan wordt het een afspraak voor
    de hele dag. Of een wedstrijd de eerste of laatste van de dag is, gaat over alle thuiswedstrijden die die dag doorgaan,
    ook die je niet hebt aangevinkt."""
    mijn = db.execute(
        """SELECT w.id, w.datum, w.tijd, w.team, w.omschrijving, w.afgelast FROM wedstrijd_aanwezig a
           JOIN wedstrijden w ON w.id = a.wedstrijd_id
           WHERE a.gebruiker_id = ? AND w.thuis = 1 AND w.datum >= ?
           ORDER BY w.datum, COALESCE(NULLIF(w.tijd, ''), '99:99'), w.team, w.id""",
        (gebruiker_id, vanaf.isoformat()),
    ).fetchall()
    per_dag = {}
    for w in mijn:
        per_dag.setdefault(w["datum"], []).append(w)
    if not per_dag:
        return []
    grenzen = {
        r["datum"]: (r["eerste"], r["laatste"])
        for r in db.execute(
            f"""SELECT datum, MIN(tijd) AS eerste, MAX(tijd) AS laatste FROM wedstrijden
                WHERE thuis = 1 AND afgelast = 0 AND tijd IS NOT NULL AND tijd != ''
                      AND datum IN ({",".join("?" * len(per_dag))})
                GROUP BY datum""",
            tuple(per_dag),
        )
    }
    afspraken = []
    for datum, lijst in per_dag.items():
        doorgaand = [w for w in lijst if not w["afgelast"]]
        if not doorgaand:
            continue
        met_tijd = [w for w in doorgaand if w["tijd"]]
        afspraak = {
            "datum": date.fromisoformat(datum),
            "begin": None,
            "eind": None,
            "eerste_van_de_dag": False,
            "laatste_van_de_dag": False,
            "wedstrijden": met_tijd,
            "zonder_tijd": [w for w in doorgaand if not w["tijd"]],
            "afgelast": [w for w in lijst if w["afgelast"]],
        }
        if met_tijd:
            eerste, laatste = met_tijd[0]["tijd"], met_tijd[-1]["tijd"]
            dag_eerste, dag_laatste = grenzen.get(datum, (eerste, laatste))
            afspraak["eerste_van_de_dag"] = eerste <= dag_eerste
            afspraak["laatste_van_de_dag"] = laatste >= dag_laatste
            afspraak["begin"] = _moment(datum, eerste) - (VOOR_DE_EERSTE if afspraak["eerste_van_de_dag"] else timedelta(0))
            afspraak["eind"] = _moment(datum, laatste) + WEDSTRIJD_DUUR + (
                NA_DE_LAATSTE if afspraak["laatste_van_de_dag"] else timedelta(0)
            )
        afspraken.append(afspraak)
    return afspraken


def _team_kort(wedstrijd):
    """"Blauw Geel'15 O23-1" -> "O23-1". Een zelf toegevoegde wedstrijd zonder team van de club: de omschrijving."""
    team = wedstrijd["team"] or ""
    if CLUBNAAM in team.lower():
        gevonden = _TEAM_NA_CLUB.search(team)
        return gevonden.group(1).strip() if gevonden else team
    return wedstrijd["omschrijving"]


def _tegenstander(wedstrijd):
    """De andere ploeg. Eerst met de teamnaam zelf (die kan een streepje hebben, zoals "O23-1"), anders zoals elders."""
    team, omschrijving = wedstrijd["team"] or "", (wedstrijd["omschrijving"] or "").strip()
    if team and omschrijving.startswith(team):
        rest = omschrijving[len(team):].lstrip()
        if rest.startswith("-"):
            return rest[1:].strip() or None
    if team and omschrijving.endswith(team):
        rest = omschrijving[: -len(team)].rstrip()
        if rest.endswith("-"):
            return rest[:-1].strip() or None
    return bepaal_tegenstander(omschrijving)


def _namen(lijst):
    return lijst[0] if len(lijst) == 1 else ", ".join(lijst[:-1]) + " en " + lijst[-1]


def titel(afspraak):
    """Wat er in de agenda staat, bijvoorbeeld "Blauw-Geel 1 tegen VV Voorbeeld 1" of "Blauw-Geel 1, 2 en O23-1"."""
    wedstrijden = afspraak["wedstrijden"] + afspraak["zonder_tijd"]
    if len(wedstrijden) == 1:
        w = wedstrijden[0]
        kort = _team_kort(w)
        if kort == w["omschrijving"]:
            return kort
        tegen = _tegenstander(w)
        return f"Blauw-Geel {kort}" + (f" tegen {tegen}" if tegen else "")
    korte = list(dict.fromkeys(_team_kort(w) for w in wedstrijden))
    if len(korte) == 1:
        return f"Blauw-Geel {korte[0]} ({len(wedstrijden)} wedstrijden)"
    return f"Blauw-Geel {_namen(korte)}"


def beschrijving(afspraak, pagina_url=None):
    """De wedstrijden met hun aanvang, wat er is afgelast, en waarom de afspraak zo laat begint en eindigt."""
    regels = [f"{w['tijd']}  {w['omschrijving']}" for w in afspraak["wedstrijden"]]
    regels += [f"Aanvang nog onbekend: {w['omschrijving']}" for w in afspraak["zonder_tijd"]]
    regels += [f"Afgelast: {w['omschrijving']}" for w in afspraak["afgelast"]]
    if afspraak["begin"]:
        regels.append("")
        regels.append(
            f"Vanaf {afspraak['begin']:%H:%M}: "
            + ("1 u 15 voor de eerste wedstrijd van de dag." if afspraak["eerste_van_de_dag"] else "de aftrap.")
        )
        regels.append(
            f"Tot {afspraak['eind']:%H:%M}: "
            + ("een uur na de laatste wedstrijd van de dag." if afspraak["laatste_van_de_dag"] else "het eind van de wedstrijd.")
        )
    if pagina_url:
        regels += ["", f"Aanpassen: {pagina_url}"]
    return "\n".join(regels)


# ---------- Het iCalendar-bestand (RFC 5545) ----------


def _tekst(waarde):
    """Een TEXT-waarde (3.3.11): backslash, puntkomma, komma en een nieuwe regel krijgen een backslash."""
    return (
        str(waarde).replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\r\n", "\n").replace("\n", "\\n")
    )


def _vouw(regel):
    """Een regel is hooguit 75 octets; daarna gaat hij verder op een regel die met een spatie begint (3.1). Nooit midden
    in een teken: een ë of een emoji is meer dan één octet."""
    delen, huidig, lengte, ruimte = [], [], 0, 75
    for teken in regel:
        octets = len(teken.encode("utf-8"))
        if lengte + octets > ruimte:
            delen.append("".join(huidig))
            huidig, lengte, ruimte = [], 0, 74  # de spatie vooraan telt mee
        huidig.append(teken)
        lengte += octets
    delen.append("".join(huidig))
    return "\r\n ".join(delen)


def _lokaal(moment):
    return f"{moment:%Y%m%dT%H%M%S}"


def maak_ics(afspraken, gebruiker_id, nu=None, pagina_url=None):
    """Het hele bestand, met CRLF aan het eind van elke regel. nu: het tijdstip van maken (DTSTAMP, in UTC)."""
    nu = nu or datetime.now(timezone.utc)
    stempel = f"{nu.astimezone(timezone.utc):%Y%m%dT%H%M%SZ}"
    regels = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//s.v. Blauw-Geel 1915//Kantine Beheer//NL",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "X-WR-CALNAME:Blauw-Geel: mijn wedstrijden",
        f"X-WR-CALDESC:{_tekst('De thuiswedstrijden waar je bij bent, uit Kantine Beheer')}",
        f"X-WR-TIMEZONE:{TIJDZONE}",
        f"REFRESH-INTERVAL;VALUE=DURATION:{VERVERSEN}",
        f"X-PUBLISHED-TTL:{VERVERSEN}",
        *_VTIMEZONE,
    ]
    for afspraak in afspraken:
        dag = afspraak["datum"]
        regels += ["BEGIN:VEVENT", f"UID:wedstrijddag-{dag:%Y%m%d}-{gebruiker_id}@{UID_DOMEIN}", f"DTSTAMP:{stempel}"]
        if afspraak["begin"]:
            regels += [
                f"DTSTART;TZID={TIJDZONE}:{_lokaal(afspraak['begin'])}",
                f"DTEND;TZID={TIJDZONE}:{_lokaal(afspraak['eind'])}",
            ]
        else:
            regels += [f"DTSTART;VALUE=DATE:{dag:%Y%m%d}", f"DTEND;VALUE=DATE:{dag + timedelta(days=1):%Y%m%d}"]
        regels += [
            f"SUMMARY:{_tekst(titel(afspraak))}",
            f"DESCRIPTION:{_tekst(beschrijving(afspraak, pagina_url))}",
            f"LOCATION:{_tekst(THUIS_ADRES)}",
        ]
        if pagina_url:
            regels.append(f"URL:{pagina_url}")
        regels += ["STATUS:CONFIRMED", f"TRANSP:{'OPAQUE' if afspraak['begin'] else 'TRANSPARENT'}", "END:VEVENT"]
    regels.append("END:VCALENDAR")
    return "".join(_vouw(regel) + "\r\n" for regel in regels)


def agenda_voor(db, gebruiker_id, vandaag, nu=None, pagina_url=None):
    """Het bestand voor de link van dit account: de afgelopen TERUG_DAGEN en alles wat komt."""
    afspraken = dag_afspraken(db, gebruiker_id, vandaag - timedelta(days=TERUG_DAGEN))
    return maak_ics(afspraken, gebruiker_id, nu=nu, pagina_url=pagina_url)
