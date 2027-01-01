"""Evenementen op de agenda (de tabel evenementen): voor wie, wat voor iets, en hoe vaak (2.34.0, zie Start > Agenda).

Voor wie een evenement is (de kolom groep, zoals 'UC') kies je overal uit de namen die je eerder gebruikte, zie
templates/_voor_wie.html. Zo heet dezelfde groep altijd hetzelfde, en leert de prognose per groep hoe druk het wordt
(voorspelling/basis.py). Een nieuwe naam typ je één keer; een typefout haal je weg door de naam te wijzigen (hernoem).

Het klaarzetten van een feest (dia's, bardienst, bestellen) staat in feesten.py."""

import re
from collections import Counter
from datetime import date, datetime, time, timedelta

import feesten
from helpers.wedstrijden import agenda_teams
from wedstrijd_agenda import teams_kort

# Altijd in de keuzelijst, ook als hij nog nooit gebruikt is: een carnaval of kerstborrel is voor iedereen.
IEDEREEN = "De hele club"
NIEUWE_NAAM = "__nieuw__"  # de keuze "Nieuwe naam": de naam zelf staat dan in het veld '<veld>_nieuw'
MAX_GROEP = 40
MAX_BIJZONDERHEDEN = 500
MAX_PERSONEN = 5000
WEET_NIET = 0  # bij personen: hoeveel mensen er waren, weet niemand meer. De agenda vraagt er dan niet meer naar.
MAX_JAREN = 2  # een evenement over meer dan twee jaar (of zo lang geleden) is een typefout in het jaartal
MAX_OP_TV = 3  # hooguit zo veel affiches tegelijk op de kantine-tv, anders komt er niets anders meer langs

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


def naam_met_type(evenement):
    """De naam met vooraan wat voor iets het is: 'Feest: UC 50 jaar'. Zegt de naam dat zelf al ('Kerstborrel'), dan alleen de
    naam."""
    naam, type_ = evenement["naam"], type_van(evenement)
    return naam if type_ == "anders" or raad_type(naam) else f"{TYPES[type_]['naam']}: {naam}"


def tijd_tekst(evenement):
    begin, einde = evenement["begin_tijd"], evenement["eind_tijd"]
    if begin and einde:
        return f"{begin} tot {einde}"
    return f"vanaf {begin}" if begin else f"tot {einde}" if einde else ""


def details_tekst(evenement):
    """Wat er bij de naam staat: 'voor UC, 20:00 tot 01:00, 60 mensen', of niets als er niets bekend is."""
    personen = evenement["personen"]
    delen = [voor_tekst(evenement["groep"]), tijd_tekst(evenement),
             f"{personen} {'persoon' if personen == 1 else 'mensen'}" if personen else ""]
    return ", ".join(d for d in delen if d)


def beschrijf(evenement, klaargezet):
    """Een evenement zoals de agenda het laat zien. 'feest': er is al iets klaargezet bij Start > Feesten."""
    type_ = type_van(evenement)
    return {
        "id": evenement["id"], "datum": evenement["datum"], "naam": evenement["naam"], "soort": evenement["soort"] or "druk",
        "groep": evenement["groep"], "feest": klaargezet, "type": type_, "type_naam": TYPES[type_]["naam"],
        "begin_tijd": evenement["begin_tijd"], "eind_tijd": evenement["eind_tijd"], "personen": evenement["personen"],
        "bijzonderheden": evenement["bijzonderheden"], "op_tv": evenement["op_tv"], "details": details_tekst(evenement),
    }


def lijst(db, vandaag, maximaal=300):
    """Alle evenementen voor de lijst op de agenda: {"komend": [de eerste bovenaan], "geweest": [de laatste bovenaan]}.
    'alleen': er was die dag niets anders, dus de verkoop van die dag hoort bij dit evenement."""
    bezig = feesten.met_iets_klaar(db)
    rijen = db.execute("SELECT * FROM evenementen ORDER BY datum DESC, id DESC LIMIT ?", (maximaal,)).fetchall()
    per_dag, thuis = Counter(r["datum"] for r in rijen), _thuisdagen(db)
    alles = [
        {**beschrijf(r, feesten.is_klaargezet(db, r, bezig)), "alleen": per_dag[r["datum"]] == 1 and r["datum"] not in thuis}
        for r in rijen
    ]
    grens = vandaag.isoformat()
    return {"komend": [e for e in reversed(alles) if e["datum"] >= grens], "geweest": [e for e in alles if e["datum"] < grens]}


def _thuisdagen(db):
    return {r[0] for r in db.execute("SELECT DISTINCT datum FROM wedstrijden WHERE thuis = 1 AND afgelast = 0")}


def lees_personen(tekst, bestaand=None):
    """Het aantal mensen uit een formulier, of None als er niets (of onzin) staat. Heb je bij dit evenement (bestaand) eerder
    gezegd dat je het niet weet (WEET_NIET), dan blijft dat zo als het veld leeg is."""
    tekst = (tekst or "").strip()
    if tekst.isdecimal() and 0 < int(tekst) <= MAX_PERSONEN:
        return int(tekst)
    return WEET_NIET if bestaand is not None and bestaand["personen"] == WEET_NIET else None


def uit_formulier(db, formulier, vandaag, bestaand=None, mag_tv=False):
    """Wat er op de agenda is ingevuld: (de velden voor de tabel, of None; de foutmelding, of None). Bij een nieuw evenement
    zonder 'voor wie' telt wat er in de naam staat (groep_voor); wijzig je er een (bestaand), dan is leeg ook echt leeg.
    mag_tv: of wie dit invult over de kantine-tv gaat (lees_op_tv)."""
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
        "personen": lees_personen(formulier.get("personen"), bestaand),
        "bijzonderheden": " ".join((formulier.get("bijzonderheden") or "").split())[:MAX_BIJZONDERHEDEN] or None,
        "op_tv": lees_op_tv(formulier, bestaand, mag_tv),
    }, None


def wijzig(db, bestaand, velden, vandaag):
    """Een evenement veranderen. Staat er al iets klaar bij Feesten, dan schuiven de dia's, de acties en de open taken mee
    (feesten.wijzig), en blijft het een druk evenement: bij Feesten staan alleen die."""
    klaargezet = feesten.is_klaargezet(db, bestaand)
    feesten.wijzig(db, bestaand, velden["naam"], date.fromisoformat(velden["datum"]), velden["begin_tijd"], velden["eind_tijd"],
                   vandaag=vandaag)
    db.execute(
        "UPDATE evenementen SET soort = ?, type = ?, groep = ?, personen = ?, bijzonderheden = ?, op_tv = ? WHERE id = ?",
        ("druk" if klaargezet else velden["soort"], velden["type"], velden["groep"], velden["personen"], velden["bijzonderheden"],
         velden["op_tv"], bestaand["id"]),
    )
    db.commit()


# ---------- Het affiche: op de agenda, en op de kantine-tv (2.35.0) ----------


def aftellen(type_, dagen):
    """Hoe lang het nog duurt, in drie stukken voor de sticker op het affiche: {"boven", "groot", "onder"}. Naar een feest,
    toernooi of borrel tel je in nachtjes ('nog 11 nachtjes slapen'), naar iets anders in dagen ('over 11 dagen')."""
    if dagen <= 0:
        return {"boven": "", "groot": "Vandaag", "onder": ""}
    if type_ in ("feest", "toernooi", "borrel"):
        return {"boven": "nog", "groot": str(dagen), "onder": "nachtje slapen" if dagen == 1 else "nachtjes slapen"}
    if dagen == 1:
        return {"boven": "", "groot": "Morgen", "onder": ""}
    return {"boven": "over", "groot": str(dagen), "onder": "dagen"}


def lees_op_tv(formulier, bestaand=None, mag=False):
    """Of het affiche op de kantine-tv mag: 1 of 0. Alleen wie over de tv gaat (mag) beslist daarover; bij een ander blijft het
    zoals het was. Een vinkje dat uit staat stuurt de browser niet mee, daarom staat er 'op_tv_gevraagd' bij."""
    if mag and "op_tv_gevraagd" in formulier:
        return 1 if formulier.get("op_tv") else 0
    return bestaand["op_tv"] if bestaand is not None else 0


def affiche_tot(evenement):
    """Tot wanneer het affiche op de tv hangt (datetime): tot het evenement voorbij is, en nooit langer dan die dag zelf."""
    middernacht = datetime.combine(feesten.datum_van(evenement) + timedelta(days=1), time.min)
    einde = feesten.tijden(evenement)[1]
    return min(einde, middernacht) if einde else middernacht


def op_tv(db, nu):
    """De evenementen waarvan het affiche nu op de kantine-tv hangt, het eerste bovenaan: aangevinkt en nog niet voorbij, en
    hooguit MAX_OP_TV."""
    rijen = db.execute("SELECT * FROM evenementen WHERE op_tv = 1 AND datum >= ? ORDER BY datum, COALESCE(begin_tijd, ''), id",
                       (nu.date().isoformat(),)).fetchall()
    return [e for e in rijen if nu < affiche_tot(e)][:MAX_OP_TV]


def tv_bericht(db, evenement_id, nu):
    """Wat er met het affiche gebeurt nu iemand het vinkje heeft omgezet: (de melding, de soort melding voor flash)."""
    evenement = feesten.vind(db, evenement_id)
    naam = evenement["naam"]
    if not evenement["op_tv"]:
        return f"Het affiche van {naam} staat niet meer op de kantine-tv.", "success"
    if nu >= affiche_tot(evenement):
        return f"{naam} is al voorbij. Het affiche komt dus niet meer op de kantine-tv.", "warning"
    if not db.execute("SELECT toon_feesten FROM kiosk_scherm_instellingen WHERE id = 1").fetchone()[0]:
        return "Het vinkje staat aan, maar het onderdeel Feesten staat uit. Zet het aan bij Kantine-tv, Diashow.", "warning"
    if evenement_id not in [e["id"] for e in op_tv(db, nu)]:
        return (f"Het vinkje staat aan. Er hangen al {MAX_OP_TV} affiches op de tv, dus {naam} komt erop zodra het eerste feest "
                "voorbij is.", "warning")
    return f"Het affiche van {naam} draait nu mee op de kantine-tv.", "success"


# ---------- Hulp bij het invullen (2.35.0) ----------


def die_dag(db, datum, behalve=None):
    """Wat er op een dag (iso-datum) al op de agenda staat: 'Kerstborrel (voor UC, 19:00 tot 01:00) en een thuiswedstrijd (JO17-1
    om 14:30)', of None. behalve: het id van het evenement dat je aan het wijzigen bent."""
    delen = []
    for e in db.execute("SELECT * FROM evenementen WHERE datum = ? AND id != ? ORDER BY id", (datum, behalve or 0)).fetchall():
        details = details_tekst(e)
        delen.append(e["naam"] + (f" ({details})" if details else ""))
    spelen = db.execute(
        """SELECT * FROM wedstrijden WHERE thuis = 1 AND afgelast = 0 AND datum = ?
           ORDER BY COALESCE(NULLIF(tijd, ''), '99'), team""", (datum,)
    ).fetchall()
    if spelen:
        tijd = spelen[0]["tijd"]
        delen.append(f"een thuiswedstrijd ({teams_kort(spelen)}{f' om {tijd}' if tijd else ''})" if len(spelen) == 1 else
                     f"{len(spelen)} thuiswedstrijden{f', de eerste om {tijd}' if tijd else ''}")
    return " en ".join(filter(None, [", ".join(delen[:-1]), delen[-1]])) if delen else None


def vorige_keer(db, voor, naam, groep, soort="druk", type_=None, behalve=None):
    """Het evenement van vóór 'voor' (iso-datum) dat het meest lijkt op wat je aan het invullen bent, of None: met dezelfde naam
    ('Kerstborrel'), of van dezelfde groep ('UC') en even druk. Wat voor de hele club is, lijkt alleen op elkaar als het ook
    hetzelfde soort iets is."""
    naam, groep = (naam or "").strip().lower(), (groep or "").strip().lower()
    type_ = type_ if type_ in TYPES else raad_type(naam) or "anders"
    beste = None
    for e in db.execute("SELECT * FROM evenementen WHERE datum < ? AND id != ? ORDER BY datum DESC, id DESC", (voor, behalve or 0)):
        van = (e["groep"] or "").lower()
        zelfde_type = type_van(e) == type_
        zelfde_naam = bool(naam) and e["naam"].strip().lower() == naam and (not groep or not van or van == groep)
        zelfde_groep = bool(groep) and van == groep and (e["soort"] or "druk") == soort and (zelfde_type or groep != IEDEREEN.lower())
        lijkt = (zelfde_naam, zelfde_groep, zelfde_type)
        if (zelfde_naam or zelfde_groep) and (beste is None or lijkt > beste[0]):
            beste = (lijkt, e)
    return beste[1] if beste else None


def per_persoon(db, evenement, omzet):
    """Wat er per persoon verkocht is, of None als dat niet te zeggen is: het aantal mensen of de omzet is niet bekend, of er was
    die dag nog iets anders."""
    if not omzet or not evenement["personen"] or die_dag(db, evenement["datum"], evenement["id"]):
        return None
    return omzet / evenement["personen"]


def hoe_het_ging(db, evenement):
    """Een evenement dat geweest is, voor 'De vorige keer' bij het invullen: {"naam", "datum", "personen", "omzet" (van die dag, of
    None zolang er niet geteld is), "per_persoon" (zie per_persoon), "ook" (wat er die dag nog meer was, of None)}."""
    omzet = feesten.omzetten(db, [evenement]).get(evenement["id"]) or None
    return {"naam": evenement["naam"], "datum": evenement["datum"], "personen": evenement["personen"], "omzet": omzet,
            "ook": die_dag(db, evenement["datum"], evenement["id"]), "per_persoon": per_persoon(db, evenement, omzet)}
