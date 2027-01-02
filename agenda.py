"""Haalt de team-agenda's op (iCal-feeds, bijv. van Sportlink) en zet de
komende wedstrijden in de database, zodat het dashboard kan laten zien welk
weekend het druk wordt -- handig om de verwachte omzet mee in te schatten.

De feed-links worden beheerd via Beheer > Teamagenda's in de app (tabel
agenda_feeds) -- dit script leest ze rechtstreeks uit de database, er is
geen los configbestand meer nodig.

Bedoeld om dagelijks te draaien via een PythonAnywhere Scheduled Task:

    python3 agenda.py

Gebruikt alleen de standaardbibliotheek (net als backup.py -- geen
virtualenv nodig)."""

import re
import sqlite3
import time
from datetime import datetime, timedelta
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import urlopen
from zoneinfo import ZoneInfo

BASE_DIR = Path(__file__).parent
DB_PAD = BASE_DIR / "voorraad.db"
TIMEOUT_SECONDEN = 15
# De dagelijkse taak probeert een agenda-link die niet lukt (een storing of een trage server bij de bond) nog twee keer
# (2.31.0). De knop "Nu verversen" niet: daar wacht iemand op.
TAAK_POGINGEN = 3
OPNIEUW_NA_SECONDEN = 25

# Deelstring waarmee we onze eigen club herkennen in de wedstrijdomschrijving
# (bijv. "Blauw Geel'15 2-Potetos 4"), om te bepalen of het een thuis- of
# uitwedstrijd is. Hoofdletterongevoelig vergeleken.
CLUBNAAM = "blauw geel"

# Ons eigen veld, zoals Sportlink het als LOCATION meegeeft ("Sportpark Coendersborg Kooiweg 4 9722BZ GRONINGEN").
# Staat er een locatie bij, dan beslist die of het een thuiswedstrijd is, en niet de volgorde van de ploegen: bij een
# 7-tegen-7-avond op ons veld staat Blauw-Geel in twee van de drie wedstrijden als tweede ploeg ("HSC 18+1-Blauw
# Geel'15 18+1"). Alleen het adres, niet "Coendersborg": dat sportpark delen we, met Oranje Nassau op Kooiweg 1 en
# Amicitia VMC op Kooiweg 3, elk met een eigen kantine.
THUIS_LOCATIE = re.compile(r"\bkooiweg 4\b", re.IGNORECASE)

# Een afgelaste wedstrijd herkennen we aan STATUS:CANCELLED in de feed, of aan een
# woord als "afgelast" in de omschrijving. Dat woord halen we uit de omschrijving
# weg, zodat een wedstrijd die later alsnog als afgelast in de feed komt dezelfde
# rij blijft en niet dubbel in de database komt.
AFGELAST_WOORDEN = r"afgelast|afgelasting|geannuleerd|cancelled|canceled"
_AFGELAST_PATROON = re.compile(rf"\b(?:{AFGELAST_WOORDEN})\b", re.IGNORECASE)
_AFGELAST_MARKERING = re.compile(
    rf"[\(\[]?\b(?:{AFGELAST_WOORDEN})\b[\)\]]?\s*[:\-\u2013]?\s*", re.IGNORECASE
)


def _schoon_afgelasting(samenvatting, status_geannuleerd=False):
    """(omschrijving zonder afgelast-markering, afgelast?)."""
    afgelast = status_geannuleerd or bool(_AFGELAST_PATROON.search(samenvatting))
    schoon = _AFGELAST_MARKERING.sub("", samenvatting).strip(" -:") or samenvatting
    return schoon, afgelast


def _team_naam(tekst):
    match = re.search(r"X-WR-CALNAME:(.+)", tekst)
    if not match:
        return None
    naam = match.group(1).strip()
    # "Voetbal.nl - Blauw Geel'15 O23-1" -> "Blauw Geel'15 O23-1". Splitst op
    # " - " (spatie-streepje-spatie) i.p.v. los streepje, want een teamnaam
    # als "O23-1" heeft zelf ook een streepje, zonder spaties eromheen.
    return naam.split(" - ", 1)[-1].strip()


def _parse_ics(tekst):
    """Minimalistische iCal-parser: leest per VEVENT-blok de SUMMARY, DTSTART
    en LOCATION. Geen externe library nodig voor deze paar velden -- ICS is een
    simpel regelformaat, en we hebben alleen datum + omschrijving (+ eventueel
    aanvangstijd en plek) nodig."""
    wedstrijden = []
    for blok in tekst.split("BEGIN:VEVENT")[1:]:
        blok = blok.split("END:VEVENT")[0]
        samenvatting_match = re.search(r"SUMMARY:(.+)", blok)
        # Groep 1: datumcijfers (altijd aanwezig). Groepen 2-4: uur/minuut/
        # seconde, alleen aanwezig bij een echte DTSTART:...T-tijdstip (een
        # "heel-de-dag"-event zoals DTSTART;VALUE=DATE:20260920 heeft dat
        # niet). Groep 5: een kale "Z" betekent UTC i.p.v. lokale tijd.
        datum_match = re.search(r"DTSTART[^:]*:(\d{8})(?:T(\d{2})(\d{2})\d{2}(Z)?)?", blok)
        if not samenvatting_match or not datum_match:
            continue
        try:
            datum = datetime.strptime(datum_match.group(1), "%Y%m%d").date()
        except ValueError:
            continue
        tijd = None
        if datum_match.group(2):
            uur, minuut = int(datum_match.group(2)), int(datum_match.group(3))
            if datum_match.group(4):
                # UTC-tijdstip -- omzetten naar Europe/Amsterdam kan de datum
                # zelf ook verschuiven (net na middernacht lokaal).
                lokaal = datetime(
                    datum.year, datum.month, datum.day, uur, minuut, tzinfo=ZoneInfo("UTC")
                ).astimezone(ZoneInfo("Europe/Amsterdam"))
                datum = lokaal.date()
                tijd = lokaal.strftime("%H:%M")
            else:
                tijd = f"{uur:02d}:{minuut:02d}"
        samenvatting = samenvatting_match.group(1).strip().replace("\\,", ",").replace("\\;", ";")
        samenvatting, afgelast = _schoon_afgelasting(
            samenvatting, status_geannuleerd=bool(re.search(r"STATUS:\s*CANCELLED", blok, re.IGNORECASE))
        )
        # Een lange regel mag in iCal over meer regels lopen (een vervolgregel begint met een spatie): voor de locatie
        # eerst weer aan elkaar, anders valt "Coenders" + "borg" net buiten de vergelijking.
        locatie_match = re.search(r"^LOCATION[^:]*:(.*)$", re.sub(r"\r?\n[ \t]", "", blok), re.MULTILINE)
        locatie = re.sub(r"\\[nN]", " ", locatie_match.group(1)).replace("\\,", ",").replace("\\;", ";") if locatie_match else ""
        locatie = " ".join(locatie.split())
        thuisploeg = samenvatting.split("-", 1)[0]
        wedstrijden.append({
            "datum": datum.isoformat(),
            "omschrijving": samenvatting,
            "thuis": bool(THUIS_LOCATIE.search(locatie)) if locatie else CLUBNAAM in thuisploeg.lower(),
            "locatie": locatie or None,
            "tijd": tijd,
            "afgelast": afgelast,
        })
    return wedstrijden


def haal_feed_op(url):
    """Haalt en parseert 1 iCal-feed. Gooit een uitzondering door bij een
    netwerk- of parseerfout; de aanroeper bepaalt hoe dat getoond wordt."""
    with urlopen(url, timeout=TIMEOUT_SECONDEN) as response:
        tekst = response.read().decode("utf-8", errors="replace")
    team = _team_naam(tekst) or "Onbekend team"
    return team, _parse_ics(tekst)


_wacht = time.sleep  # de tests wachten niet echt (tests/conftest.py)


def _haal_feed_op_met_pogingen(url, pogingen):
    """haal_feed_op, en bij een netwerkfout nog eens (tot 'pogingen' keer). Een link die niet bestaat of geen toegang
    geeft (een 4xx-antwoord) of een agenda die niet te lezen is, lukt de volgende keer ook niet: die meteen opgeven."""
    for poging in range(1, pogingen + 1):
        try:
            return haal_feed_op(url)
        except HTTPError as fout:
            if poging == pogingen or 400 <= fout.code < 500:
                raise
            reden = fout
        except OSError as fout:  # geen verbinding, time-out, ...
            if poging == pogingen:
                raise
            reden = fout
        print(f"[agenda] Poging {poging} mislukt ({reden}), over {OPNIEUW_NA_SECONDEN} s opnieuw")
        _wacht(OPNIEUW_NA_SECONDEN)


def controleer_feeds(urls):
    """Test elke feed-link zonder de database te wijzigen -- voor de
    'Controleren'-knop bij Teamagenda's."""
    resultaten = []
    for url in urls:
        try:
            team, wedstrijden = haal_feed_op(url)
            resultaten.append({"url": url, "ok": True, "team": team, "aantal": len(wedstrijden)})
        except Exception as fout:
            resultaten.append({"url": url, "ok": False, "team": None, "fout": str(fout)})
    return resultaten


def _werk_afgelasting_bij(conn, team, wedstrijden):
    """Wedstrijden die al in de database stonden: zet ze op afgelast als de agenda dat
    nu meldt, en haal een afgelasting weg die alleen de agenda had gezet als de agenda
    weer zegt dat de wedstrijd gewoon doorgaat. Ook een wedstrijd die een tijd niet in de
    agenda stond ('weg', zie _markeer_verdwenen_wedstrijden) komt zo terug. Wat iemand
    handmatig heeft gekozen (afgelast of juist "toch spelen") blijft staan. Geeft de
    (datum, omschrijving) terug van wat er weer doorgaat."""
    terug = set()
    for wedstrijd in wedstrijden:
        sleutel = (wedstrijd["datum"], wedstrijd["omschrijving"])
        if wedstrijd["afgelast"]:
            conn.execute(
                """UPDATE wedstrijden SET afgelast = 1, afgelast_bron = 'agenda'
                   WHERE team = ? AND datum = ? AND omschrijving = ?
                         AND (afgelast = 0 OR afgelast_bron = 'weg') AND afgelast_bron IS NOT 'handmatig'""",
                (team, *sleutel),
            )
        elif conn.execute(
            """UPDATE wedstrijden SET afgelast = 0, afgelast_bron = NULL
               WHERE team = ? AND datum = ? AND omschrijving = ?
                     AND afgelast = 1 AND afgelast_bron IN ('agenda', 'weg')""",
            (team, *sleutel),
        ).rowcount:
            terug.add(sleutel)
    return terug


def _markeer_verdwenen_wedstrijden(conn, team, wedstrijden, dagen_vooruit=14, vandaag=None):
    """Een komende wedstrijd die nog in de database staat maar niet meer in de agenda van dit team: eruit gehaald, verzet
    naar een andere dag, of de tegenstander is uit de poule gestapt. In de komende twee weken gaat hij als afgelast door
    ('agenda'): dat hij niet doorgaat, moet je dan zien. Verder weg verdwijnt hij van de site ('weg', 2.37.2): hij staat in
    geen enkele lijst meer en telt nergens mee, ook later niet. De rij blijft wel bestaan, met wat iemand erbij had
    aangevinkt, zodat alles er weer staat als de agenda hem terugzet (_werk_afgelasting_bij).

    Een agenda die opeens leeg of afgekapt is, mag niet voor een stapel valse afgelastingen zorgen. Wat na de laatste
    wedstrijd in de agenda komt, blijft daarom staan. Alleen verder weg, en als het om één speeldag gaat, verdwijnt het toch:
    dan is de laatste wedstrijd van het seizoen eruit. En er verdwijnt niets als dat meer wedstrijden zijn dan de agenda er
    zelf nog heeft. Geeft terug wat er van de site verdwenen is."""
    if not wedstrijden:
        return []
    vandaag = vandaag or datetime.now(ZoneInfo("Europe/Amsterdam")).date()
    grens = (vandaag + timedelta(days=dagen_vooruit)).isoformat()
    in_feed = {(w["datum"], w["omschrijving"]) for w in wedstrijden}
    laatste_in_feed = max(w["datum"] for w in wedstrijden)
    verdwenen = [
        rij
        for rij in conn.execute(
            """SELECT id, team, datum, omschrijving, afgelast FROM wedstrijden
               WHERE team = ? AND handmatig = 0 AND datum >= ?
                     AND COALESCE(afgelast_bron, '') NOT IN ('handmatig', 'weg')""",
            (team, vandaag.isoformat()),
        ).fetchall()
        if (rij["datum"], rij["omschrijving"]) not in in_feed
    ]
    afgelast = [r for r in verdwenen if r["datum"] <= min(grens, laatste_in_feed) and not r["afgelast"]]

    speeldagen_erna = {r["datum"] for r in verdwenen if r["datum"] > laatste_in_feed and not r["afgelast"]}
    weg = [r for r in verdwenen if r["datum"] > grens and (r["datum"] <= laatste_in_feed or len(speeldagen_erna) <= 1)]
    if len(weg) > sum(datum >= vandaag.isoformat() for datum, _ in in_feed):
        weg = []

    for bron, rijen in (("agenda", afgelast), ("weg", weg)):
        conn.executemany("UPDATE wedstrijden SET afgelast = 1, afgelast_bron = ? WHERE id = ?", [(bron, r["id"]) for r in rijen])
    return weg


def _tabel_bestaat(conn, naam):
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (naam,)).fetchone() is not None


def _zorg_voor_kolommen(conn):
    """De site werkt de database bij, maar de nachtelijke taak draait daar los van en kan na een nieuwe versie net eerder zijn.
    Dan zet hij de kolommen waar hij zelf mee werkt er alvast bij; de site slaat ze daarna over (zie KOLOM_MIGRATIES)."""
    from database.migraties import KOLOM_MIGRATIES

    for tabel, kolom, definitie in KOLOM_MIGRATIES:
        if tabel in ("wedstrijden", "wedstrijd_aanwezig") and _tabel_bestaat(conn, tabel):
            if kolom not in {r["name"] for r in conn.execute(f"PRAGMA table_info({tabel})")}:
                conn.execute(f"ALTER TABLE {tabel} ADD COLUMN {kolom} {definitie}")


def _vervang_handmatige_wedstrijden(conn, team, wedstrijden):
    """Een zelf toegevoegde thuiswedstrijd (Wedstrijden-pagina) was een plaatshouder: heeft de agenda van hetzelfde
    team op die dag nu zelf een thuiswedstrijd, dan maakt de handmatige plaats voor de echte. Gebeurt vóór het
    toevoegen, zodat een handmatige met precies dezelfde omschrijving de echte niet tegenhoudt. Geeft terug wat iemand bij
    zo'n plaatshouder had aangevinkt ([(datum, gebruiker_id, bardienst, erbij)], zie wedstrijd_agenda.py): die vinkjes
    gaan naar de echte (_zet_vinkjes_op_echte)."""
    datums = {w["datum"] for w in wedstrijden if w["thuis"]}
    if not datums:
        return []
    plaatshouders = f"SELECT id FROM wedstrijden WHERE handmatig = 1 AND team = ? AND datum IN ({','.join('?' * len(datums))})"
    waarden = (team, *sorted(datums))
    vinkjes = []
    if _tabel_bestaat(conn, "wedstrijd_aanwezig"):
        # Deze verbinding heeft geen foreign keys aan, dus de vinkjes gaan niet vanzelf mee weg.
        vinkjes = [
            tuple(r)
            for r in conn.execute(
                f"""SELECT w.datum, a.gebruiker_id, a.bardienst, a.erbij FROM wedstrijd_aanwezig a
                    JOIN wedstrijden w ON w.id = a.wedstrijd_id WHERE a.wedstrijd_id IN ({plaatshouders})""",
                waarden,
            ).fetchall()
        ]
        conn.execute(f"DELETE FROM wedstrijd_aanwezig WHERE wedstrijd_id IN ({plaatshouders})", waarden)
    conn.execute(f"DELETE FROM wedstrijden WHERE id IN ({plaatshouders})", waarden)
    return vinkjes


def _zet_vinkjes_op_echte(conn, team, vinkjes):
    """Wat iemand bij een plaatshouder had aangevinkt, geldt nu voor de thuiswedstrijd(en) van dat team op die dag uit de
    agenda."""
    nu = datetime.now(ZoneInfo("Europe/Amsterdam")).strftime("%Y-%m-%d %H:%M")
    for datum, *keuze in vinkjes:
        conn.execute(
            """INSERT OR IGNORE INTO wedstrijd_aanwezig (wedstrijd_id, aangevinkt_op, gebruiker_id, bardienst, erbij)
               SELECT id, ?, ?, ?, ? FROM wedstrijden WHERE team = ? AND datum = ? AND thuis = 1 AND handmatig = 0""",
            (nu, *keuze, team, datum),
        )


def _verhuis_vinkjes(conn, team, wedstrijden, nieuw, vandaag=None):
    """Verzet de agenda een wedstrijd naar een andere dag, dan wordt dat een nieuwe rij (de datum hoort bij de sleutel)
    en gaat de oude als afgelast door of verdwijnt hij (_markeer_verdwenen_wedstrijden). Wat iemand bij de oude had
    aangevinkt (wedstrijd_agenda.py), geldt daarna voor de nieuwe: zo schuift de afspraak in zijn agenda mee. Alleen als het
    zeker is: de oude gaat volgens de agenda niet (meer) door, terwijl de agenda die dag nog wel beslaat, en dezelfde
    wedstrijd (team, omschrijving, en thuis of uit) is bij deze verversing precies één keer op een andere dag binnengekomen,
    vanaf vandaag. nieuw: de (datum, omschrijving) die bij deze verversing voor het eerst binnenkwamen of weer doorgaan.
    Speelt een team twee keer thuis tegen dezelfde club (competitie en beker), dan gaat het vinkje dus niet naar de
    wedstrijd die er al stond als de andere zonder nieuwe datum uit de agenda verdwijnt.

    Krijgt het team op dezelfde dag een andere tegenstander (of schrijft de agenda de naam opeens anders), dan gaat het
    vinkje naar die wedstrijd: je staat die middag nog steeds achter de bar."""
    if not wedstrijden or not nieuw or not _tabel_bestaat(conn, "wedstrijd_aanwezig"):
        return
    vandaag = (vandaag or datetime.now(ZoneInfo("Europe/Amsterdam")).date()).isoformat()
    doorgaand = {(w["datum"], w["omschrijving"]) for w in wedstrijden if not w["afgelast"]}
    laatste_in_feed = max(w["datum"] for w in wedstrijden)
    for rij in conn.execute(
        """SELECT DISTINCT w.id, w.datum, w.omschrijving, w.thuis, w.afgelast, w.afgelast_bron FROM wedstrijden w
           JOIN wedstrijd_aanwezig a ON a.wedstrijd_id = w.id WHERE w.team = ? AND w.handmatig = 0 AND w.datum >= ?""",
        (team, vandaag),
    ).fetchall():
        valt_buiten_de_agenda = rij["datum"] > laatste_in_feed and rij["afgelast_bron"] != "weg"
        if (rij["datum"], rij["omschrijving"]) in doorgaand or valt_buiten_de_agenda:
            continue
        binnengekomen = {
            (w["datum"], w["omschrijving"]) for w in wedstrijden
            if (w["datum"], w["omschrijving"]) in nieuw and not w["afgelast"] and w["datum"] >= vandaag
            and w["thuis"] == bool(rij["thuis"])
        }
        naar = {w for w in binnengekomen if w[1] == rij["omschrijving"]}
        if not naar and rij["afgelast"]:
            naar = {w for w in binnengekomen if w[0] == rij["datum"]}
        if len(naar) != 1:
            continue
        doel = conn.execute(
            "SELECT id FROM wedstrijden WHERE team = ? AND datum = ? AND omschrijving = ? AND thuis = ?",
            (team, *naar.pop(), rij["thuis"]),
        ).fetchone()
        if doel is None:
            continue
        conn.execute(
            """INSERT OR IGNORE INTO wedstrijd_aanwezig (gebruiker_id, wedstrijd_id, aangevinkt_op, bardienst, erbij)
               SELECT gebruiker_id, ?, aangevinkt_op, bardienst, erbij FROM wedstrijd_aanwezig WHERE wedstrijd_id = ?""",
            (doel["id"], rij["id"]),
        )
        conn.execute("DELETE FROM wedstrijd_aanwezig WHERE wedstrijd_id = ?", (rij["id"],))


def ververs_wedstrijden(db_pad=None, mislukt=None, pogingen=1, weg=None):
    """Haalt alle ingestelde feeds op en voegt nieuwe wedstrijden toe aan de
    database -- zowel komende als al gespeelde, want gespeelde wedstrijden
    blijven bewust bewaard als geschiedenis in plaats van verwijderd te
    worden. INSERT OR IGNORE (samen met de unieke index op
    team+datum+omschrijving) zorgt dat een wedstrijd die al bekend was niet
    dubbel wordt weggeschreven bij een volgende ververs-ronde. Werkt de
    teamnaam per feed bij zodra die bekend is. Geeft het aantal nieuw
    toegevoegde wedstrijden terug, of None als er geen feeds zijn
    ingesteld. Geef je een lijst mee als 'mislukt', dan komt daar per feed
    die niet lukte {"feed", "team", "fout"} in (voor de geplande taken), en
    als 'weg' de wedstrijden die van de site verdwenen omdat de agenda ze
    niet meer heeft (zie _markeer_verdwenen_wedstrijden).
    pogingen: hoe vaak een feed met een netwerkfout geprobeerd wordt (zie
    TAAK_POGINGEN). Eerst wordt alles opgehaald en pas daarna geschreven:
    zo blijft de database niet bezet terwijl er gewacht wordt."""
    db_pad = db_pad or DB_PAD
    if not Path(db_pad).exists():
        print("[agenda] Database bestaat nog niet -- niets te doen.")
        return None

    conn = sqlite3.connect(db_pad)
    conn.row_factory = sqlite3.Row
    feeds = conn.execute("SELECT id, url, team FROM agenda_feeds ORDER BY id").fetchall()
    if not feeds:
        conn.close()
        print("[agenda] Geen agenda-links ingesteld -- niets te doen.")
        return None

    opgehaald = []
    for feed in feeds:
        try:
            team, wedstrijden = _haal_feed_op_met_pogingen(feed["url"], pogingen)
        except Exception as fout:
            print(f"[agenda] Ophalen mislukt voor feed #{feed['id']}: {fout}")
            if mislukt is not None:
                mislukt.append({"feed": feed["id"], "team": feed["team"], "fout": str(fout)})
            continue
        opgehaald.append((feed, team, wedstrijden))

    _zorg_voor_kolommen(conn)
    per_team = {}  # twee links van hetzelfde team zijn samen één agenda: wat in de ene niet staat, is daarmee nog niet weg
    for feed, team, wedstrijden in opgehaald:
        conn.execute("UPDATE agenda_feeds SET team = ? WHERE id = ?", (team, feed["id"]))
        per_team.setdefault(team, []).extend(wedstrijden)
    aantal, verdwenen = 0, []
    for team, wedstrijden in per_team.items():
        vinkjes = _vervang_handmatige_wedstrijden(conn, team, wedstrijden)
        nieuw = set()  # wat bij deze verversing voor het eerst binnenkomt of weer doorgaat (zie _verhuis_vinkjes)
        for wedstrijd in wedstrijden:
            cursor = conn.execute(
                """INSERT OR IGNORE INTO wedstrijden (team, datum, omschrijving, thuis, tijd, afgelast, afgelast_bron)
                   VALUES (?, ?, ?, ?, ?, ?, CASE WHEN ? = 1 THEN 'agenda' END)""",
                (
                    team,
                    wedstrijd["datum"],
                    wedstrijd["omschrijving"],
                    int(wedstrijd["thuis"]),
                    wedstrijd["tijd"],
                    1 if wedstrijd["afgelast"] else 0,
                    1 if wedstrijd["afgelast"] else 0,
                ),
            )
            if cursor.rowcount:
                aantal += 1
                nieuw.add((wedstrijd["datum"], wedstrijd["omschrijving"]))
            elif wedstrijd["tijd"]:
                # Was al bekend (bijv. van vóór de tijd werd meegenomen uit de
                # feed) -- tijd alsnog bijwerken, want INSERT OR IGNORE raakt
                # een bestaande rij verder niet aan.
                conn.execute(
                    """UPDATE wedstrijden SET tijd = ?
                       WHERE team = ? AND datum = ? AND omschrijving = ?
                             AND (tijd IS NULL OR tijd != ?)""",
                    (
                        wedstrijd["tijd"],
                        team,
                        wedstrijd["datum"],
                        wedstrijd["omschrijving"],
                        wedstrijd["tijd"],
                    ),
                )
            if wedstrijd["locatie"]:
                # De plek zelf, voor het adres in je eigen agenda. Stond de wedstrijd er al, dan met de oude regel (de
                # volgorde van de ploegen), of was de plek toen nog niet bekend: zet ook thuis of uit goed volgens de
                # plek. Een zelf toegevoegde wedstrijd blijft zoals hij is.
                plek = (int(wedstrijd["thuis"]), wedstrijd["locatie"])
                conn.execute(
                    """UPDATE wedstrijden SET thuis = ?, locatie = ?
                       WHERE team = ? AND datum = ? AND omschrijving = ? AND handmatig = 0
                             AND (thuis != ? OR locatie IS NOT ?)""",
                    (*plek, team, wedstrijd["datum"], wedstrijd["omschrijving"], *plek),
                )

        _zet_vinkjes_op_echte(conn, team, vinkjes)
        nieuw |= _werk_afgelasting_bij(conn, team, wedstrijden)
        verdwenen += _markeer_verdwenen_wedstrijden(conn, team, wedstrijden)
        _verhuis_vinkjes(conn, team, wedstrijden, nieuw)

    conn.commit()
    conn.close()
    print(f"[agenda] {aantal} nieuwe wedstrijden toegevoegd, {len(verdwenen)} niet meer in de agenda")
    if weg is not None:
        weg += [{"team": r["team"], "datum": r["datum"], "omschrijving": r["omschrijving"]} for r in verdwenen]
    return aantal


def dagelijkse_taak(db_pad=None):
    """Wat de PythonAnywhere-taak elke dag doet: de agenda's verversen en de uitkomst vastleggen voor de geplande taken
    (taakstatus.py), met de teams waarvan de agenda-link niet lukte."""
    import taakstatus

    mislukt, weg = [], []
    try:
        aantal = ververs_wedstrijden(db_pad, mislukt=mislukt, pogingen=TAAK_POGINGEN, weg=weg)
    except Exception as fout:
        taakstatus.registreer("agenda", False, f"Verversen gecrasht: {fout}", db_pad=db_pad)
        raise
    if mislukt:
        namen = ", ".join(m["team"] or f"link {m['feed']}" for m in mislukt)
        taakstatus.registreer("agenda", False, f"Niet gelukt voor {namen}: {mislukt[0]['fout']}", db_pad=db_pad)
    elif aantal is None:
        taakstatus.registreer("agenda", True, "Geen agenda-links ingesteld, niets te doen", db_pad=db_pad)
    else:
        niet_meer = f", {len(weg)} niet meer op voetbal.nl" if weg else ""
        taakstatus.registreer("agenda", True, f"{aantal} nieuwe wedstrijden{niet_meer}", db_pad=db_pad)
    return aantal


if __name__ == "__main__":
    dagelijkse_taak()
