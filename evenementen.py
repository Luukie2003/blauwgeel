"""Evenementen op de agenda (de tabel evenementen): voor wie, wat voor iets, en hoe vaak (2.34.0, zie Start > Agenda).

Voor wie een evenement is (de kolom groep, zoals 'UC') kies je overal uit de namen die je eerder gebruikte, zie
templates/_voor_wie.html. Zo heet dezelfde groep altijd hetzelfde, en leert de prognose per groep hoe druk het wordt
(voorspelling/basis.py). Een nieuwe naam typ je één keer; een typefout haal je weg door de naam te wijzigen (hernoem).

Het klaarzetten van een feest (dia's, bardienst, bestellen) staat in feesten.py."""

import re
from datetime import date

import feesten
from helpers.wedstrijden import agenda_teams

# Altijd in de keuzelijst, ook als hij nog nooit gebruikt is: een carnaval of kerstborrel is voor iedereen.
IEDEREEN = "De hele club"
NIEUWE_NAAM = "__nieuw__"  # de keuze "Nieuwe naam": de naam zelf staat dan in het veld '<veld>_nieuw'
MAX_GROEP = 40
MAX_BIJZONDERHEDEN = 500
MAX_PERSONEN = 5000
MAX_JAREN = 2  # een evenement over meer dan twee jaar (of zo lang geleden) is een typefout in het jaartal

# Wat voor iets het is, met of het druk of rustig telt (voor de prognose, tot je zelf iets anders kiest) en waaraan je het
# in de naam herkent. Dezelfde patronen gebruikt het formulier op de agenda (static/agenda.js); de eerste die past, wint.
TYPES = {
    "feest": {"naam": "Feest", "soort": "druk",
              "patroon": r"feest|carnaval|halloween|bingo|disco|quiz|sinterklaas|kampioen|jubileum|verjaardag|bruiloft|karaoke|oud en nieuw"},
    "toernooi": {"naam": "Toernooi", "soort": "druk", "patroon": r"toernooi|clubdag|voetbaldag|sportdag|open dag"},
    "borrel": {"naam": "Borrel", "soort": "druk", "patroon": r"borrel|receptie|afscheid"},
    "verhuur": {"naam": "Verhuur", "soort": "druk", "patroon": r"verhuur|\bhuur\b|\bzaal\b"},
    "eten": {"naam": "Lunch of diner", "soort": "rustig", "patroon": r"lunch|diner|\beten\b|bbq|barbecue|ontbijt|brunch|buffet|gourmet"},
    "vergadering": {"naam": "Vergadering", "soort": "rustig", "patroon": r"vergader|\balv\b|overleg"},
    "anders": {"naam": "Iets anders", "soort": "druk", "patroon": None},
}
# 'Kerstborrel' en 'Verhuur feest' zijn eerder een borrel en een verhuur dan een feest: 'feest' kijkt als laatste mee.
RAAD_VOLGORDE = ("toernooi", "borrel", "verhuur", "eten", "vergadering", "feest")


# ---------- Voor wie ----------


def bekende_groepen(db):
    """De namen die al eens bij een evenement zijn ingevuld (bijv. 'UC'), op alfabet."""
    return [r[0] for r in db.execute(
        "SELECT DISTINCT groep FROM evenementen WHERE groep IS NOT NULL AND groep != '' ORDER BY groep COLLATE NOCASE"
    ).fetchall()]


def gekozen_groep(formulier, veld="groep"):
    """Wat er bij 'Voor wie' gekozen is: een naam uit de lijst, of wat er bij 'Nieuwe naam' is getypt."""
    keuze = formulier.get(veld) or ""
    return (formulier.get(f"{veld}_nieuw") or "") if keuze == NIEUWE_NAAM else keuze


def schoon_groep(db, ingevuld):
    """De naam zoals hij bewaard wordt, of None als er niets staat. Een bekende naam houdt de schrijfwijze van eerder."""
    groep = " ".join((ingevuld or "").split())[:MAX_GROEP]
    if not groep:
        return None
    return next((g for g in (IEDEREEN, *bekende_groepen(db)) if g.lower() == groep.lower()), groep)


def groep_voor(db, naam, ingevuld):
    """De groep van een nieuw evenement: wat is ingevuld, of anders een bekende naam die in de naam van het evenement staat
    ('UC Activiteit' en 'Feest UC' -> 'UC')."""
    groep = schoon_groep(db, ingevuld)
    if groep:
        return groep
    woorden = re.findall(r"[^\s,;:()]+", naam.lower())
    bekend = [(g.lower().split(), g) for g in sorted(bekende_groepen(db), key=len, reverse=True)]  # 'UC JO17' wint van 'UC'
    for delen, g in bekend:
        if woorden[: len(delen)] == delen:
            return g
    for delen, g in bekend:  # een naam van één teken (team '1') staat te vaak toevallig in een zin
        if len(g) > 1 and any(woorden[i: i + len(delen)] == delen for i in range(1, len(woorden))):
            return g
    return None


def voor_wie_keuzes(db):
    """Voor de keuzelijst: {"iedereen", "eerder": [{"naam", "keer"}] (de vaakst gebruikte bovenaan), "teams": [teams met een
    gekoppelde agenda die er nog niet bij staan]}."""
    eerder = [
        {"naam": r["groep"], "keer": r["keer"]}
        for r in db.execute(
            """SELECT groep, COUNT(*) AS keer FROM evenementen WHERE groep IS NOT NULL AND groep != ''
               GROUP BY groep COLLATE NOCASE ORDER BY keer DESC, groep COLLATE NOCASE"""
        ).fetchall()
        if r["groep"].lower() != IEDEREEN.lower()
    ]
    gebruikt = {e["naam"].lower() for e in eerder}
    return {"iedereen": IEDEREEN, "eerder": eerder, "teams": [t for t in agenda_teams(db) if t.lower() not in gebruikt]}


def voor_tekst(groep):
    """'voor UC', 'voor de hele club', of '' als het nog niet is ingevuld."""
    if not groep:
        return ""
    return f"voor {IEDEREEN.lower() if groep.lower() == IEDEREEN.lower() else groep}"


def per_naam(db, vandaag):
    """De stand per naam: [{"naam", "keer" (hoe vaak geweest), "laatst" (iso-datum, of None), "straks" (wat eraan komt)}],
    wie er het vaakst was bovenaan."""
    uit = {}
    for e in db.execute("SELECT datum, groep FROM evenementen WHERE groep IS NOT NULL AND groep != '' ORDER BY datum, id"):
        n = uit.setdefault(e["groep"].lower(), {"keer": 0, "laatst": None, "straks": 0})
        n["naam"] = e["groep"]
        if e["datum"] < vandaag.isoformat():
            n["keer"] += 1
            n["laatst"] = e["datum"]
        else:
            n["straks"] += 1
    return sorted(uit.values(), key=lambda n: (-n["keer"], -n["straks"], n["naam"].lower()))


def hernoem(db, oud, nieuw):
    """Een naam anders schrijven, bij alle evenementen tegelijk. Bestaat de nieuwe naam al, dan worden ze één. Geeft (de naam
    zoals hij nu heet, het aantal evenementen, of het samengevoegd is). Committen doet de aanroeper."""
    varianten = [g for g in bekende_groepen(db) if g.lower() == (oud or "").strip().lower()]
    naam = " ".join((nieuw or "").split())[:MAX_GROEP]
    if not varianten or not naam:
        return naam, 0, False
    ander = next((g for g in (IEDEREEN, *bekende_groepen(db)) if g.lower() == naam.lower() and g not in varianten), None)
    naam = ander or naam
    samen = ander is not None and ander in bekende_groepen(db)
    aantal = db.execute(
        f"UPDATE evenementen SET groep = ? WHERE groep IN ({', '.join('?' * len(varianten))})", (naam, *varianten)
    ).rowcount
    return naam, aantal, samen


# ---------- Wat voor iets, en wat er in het formulier staat ----------


def raad_type(naam):
    """Wat voor iets het is volgens de naam ('Kerstborrel' -> 'borrel'), of None."""
    tekst = (naam or "").lower()
    return next((t for t in RAAD_VOLGORDE if re.search(TYPES[t]["patroon"], tekst)), None)


def type_van(evenement):
    """Het gekozen type; bij een evenement zonder type (van voor 2.34.0, of uit de app) wat de naam zegt."""
    return evenement["type"] if evenement["type"] in TYPES else raad_type(evenement["naam"]) or "anders"


def tijd_tekst(evenement):
    begin, einde = evenement["begin_tijd"], evenement["eind_tijd"]
    if begin and einde:
        return f"{begin} tot {einde}"
    return f"vanaf {begin}" if begin else f"tot {einde}" if einde else ""


def beschrijf(evenement, klaargezet):
    """Een evenement zoals de agenda het laat zien. 'feest': er is al iets klaargezet bij Start > Feesten."""
    type_, personen = type_van(evenement), evenement["personen"]
    delen = [voor_tekst(evenement["groep"]), tijd_tekst(evenement),
             f"{personen} {'persoon' if personen == 1 else 'mensen'}" if personen else ""]
    return {
        "id": evenement["id"], "datum": evenement["datum"], "naam": evenement["naam"], "soort": evenement["soort"] or "druk",
        "groep": evenement["groep"], "feest": klaargezet, "type": type_, "type_naam": TYPES[type_]["naam"],
        "begin_tijd": evenement["begin_tijd"], "eind_tijd": evenement["eind_tijd"], "personen": personen,
        "bijzonderheden": evenement["bijzonderheden"], "details": ", ".join(d for d in delen if d),
    }


def lijst(db, vandaag, maximaal=300):
    """Alle evenementen voor de lijst op de agenda: {"komend": [de eerste bovenaan], "geweest": [de laatste bovenaan]}."""
    bezig = feesten.met_iets_klaar(db)
    alles = [
        beschrijf(r, feesten.is_klaargezet(db, r, bezig))
        for r in db.execute("SELECT * FROM evenementen ORDER BY datum DESC, id DESC LIMIT ?", (maximaal,)).fetchall()
    ]
    grens = vandaag.isoformat()
    return {"komend": [e for e in reversed(alles) if e["datum"] >= grens], "geweest": [e for e in alles if e["datum"] < grens]}


def lees_personen(tekst):
    """Het aantal mensen uit een formulier, of None als er niets (of onzin) staat."""
    tekst = (tekst or "").strip()
    return int(tekst) if tekst.isdecimal() and 0 < int(tekst) <= MAX_PERSONEN else None


def uit_formulier(db, formulier, vandaag, bestaand=None):
    """Wat er op de agenda is ingevuld: (de velden voor de tabel, of None; de foutmelding, of None). Bij een nieuw evenement
    zonder 'voor wie' telt wat er in de naam staat (groep_voor); wijzig je er een (bestaand), dan is leeg ook echt leeg."""
    try:
        datum = date.fromisoformat((formulier.get("datum") or "").strip())
    except ValueError:
        return None, "Kies een geldige datum."
    naam = " ".join((formulier.get("naam") or "").split())[:80]
    if not naam:
        return None, "Geef het evenement een naam, bijvoorbeeld 'Jeugdtoernooi'."
    if abs((datum - vandaag).days) > MAX_JAREN * 366:
        return None, f"Klopt het jaartal? Je koos {datum.day}-{datum.month}-{datum.year}."
    type_ = formulier.get("type") if formulier.get("type") in TYPES else None
    soort = formulier.get("soort")
    if soort not in ("druk", "rustig"):
        soort = TYPES[type_]["soort"] if type_ else "druk"
    gekozen = gekozen_groep(formulier)
    return {
        "datum": datum.isoformat(), "naam": naam, "soort": soort, "type": type_,
        "groep": schoon_groep(db, gekozen) if bestaand is not None else groep_voor(db, naam, gekozen),
        "begin_tijd": feesten.schoon_tijd(formulier.get("begin")), "eind_tijd": feesten.schoon_tijd(formulier.get("einde")),
        "personen": lees_personen(formulier.get("personen")),
        "bijzonderheden": " ".join((formulier.get("bijzonderheden") or "").split())[:MAX_BIJZONDERHEDEN] or None,
    }, None


def wijzig(db, bestaand, velden, vandaag):
    """Een evenement veranderen. Staat er al iets klaar bij Feesten, dan schuiven de dia's, de acties en de open taken mee
    (feesten.wijzig), en blijft het een druk evenement: bij Feesten staan alleen die."""
    klaargezet = feesten.is_klaargezet(db, bestaand)
    feesten.wijzig(db, bestaand, velden["naam"], date.fromisoformat(velden["datum"]), velden["begin_tijd"], velden["eind_tijd"],
                   vandaag=vandaag)
    db.execute(
        "UPDATE evenementen SET soort = ?, type = ?, groep = ?, personen = ?, bijzonderheden = ? WHERE id = ?",
        ("druk" if klaargezet else velden["soort"], velden["type"], velden["groep"], velden["personen"], velden["bijzonderheden"],
         bestaand["id"]),
    )
    db.commit()
