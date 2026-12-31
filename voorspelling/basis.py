"""Het voorspelmodel, deel 1: de aannames, de verkoopdagen en de kalender (thuiswedstrijden, training, weer en
evenementen), en hoeveel 'gewone dagen' een periode waard is (blootstelling en drukte). Zie voorspelling/__init__.py
voor hoe het model als geheel werkt."""

import sqlite3
from datetime import date, datetime, time, timedelta

from helpers import TRAININGSDAG

# ---- Aannames waar het model mee begint en wat het erbij leert ----
PRIOR = {"wedstrijd": 0.30, "training": 0.20, "weer": 0.12, "evenement": 1.0, "rustig": -0.7}
# Hoe zeker we van de aanname zijn (standaardafwijking van het effect). Hoe
# kleiner, hoe meer data er nodig is om ervan af te wijken.
ONZEKERHEID = {"wedstrijd": 0.5, "training": 0.35, "weer": 0.15, "evenement": 1.0, "rustig": 0.3}
GRENZEN = {
    "wedstrijd": (0.0, 1.5), "training": (0.0, 1.0), "weer": (-0.25, 0.5), "evenement": (0.0, 4.0),
    # Een rustige activiteit (lunch, vergadering) op een dag dat de kantine anders dicht is: een fractie van een gewone
    # verkoopdag. -0,7 betekent 'ongeveer 30% van een gewone dag'.
    "rustig": (-0.95, 0.5),
}
# De ruimere grenzen (2.28.0). Met de gewone grenzen kan een trainingsavond niet rustiger zijn dan 'een gewone dag', en
# zo'n dag is er bij jullie niet: alleen de woensdag (training) en de zaterdag met een thuiswedstrijd zijn open. Het model
# zat daardoor tegen de grens aan (training 0%) en voorspelde de woensdag te hoog en een wedstrijdweekend te laag. Met
# deze grenzen mag de woensdag een klein deel van een wedstrijddag zijn. Welke van de twee geldt, kiest de prognose zelf
# met de terugtoets (voorspelling._kies_berekening): alleen als het daar beter uitkomt.
GRENZEN_RUIM = {"training": (-0.95, 1.0)}
EFFECT_NAMEN = {
    "wedstrijd": "Thuiswedstrijd",
    "training": "Trainingsavond",
    "weer": "Weer (mooi plus, regen min)",
    "evenement": "Evenement (toernooi, feest, verhuur)",
    "rustig": "Rustige activiteit (lunch, vergadering)",
}

DAG_BEGIN_UUR = 12  # een kantinedag loopt van 12.00 tot 12.00 uur
HALVERING_WEKEN = 6.0  # recente verkoop telt zwaarder
MAX_WEKEN_GESCHIEDENIS = 30  # oudere verkoop weegt toch bijna niets meer mee
MODEL_MAX_PRODUCTEN = 30  # alleen de best verkopende producten leren de effecten
MIN_RIJEN_PER_PRODUCT = 2
TERUGTOETS_START = 4  # pas terugtoetsen vanaf de 4e telling

MODEL_ONZEKERHEID_DAG = 0.12  # ruimte voor drukte die we niet kunnen voorspellen
DEKKING_SERVICENIVEAU = 0.9  # bestelling dekt de vraag in 9 van de 10 gevallen

_WEEKDAG = ["maandag", "dinsdag", "woensdag", "donderdag", "vrijdag", "zaterdag", "zondag"]
_WEEKDAG_KORT = ["ma", "di", "wo", "do", "vr", "za", "zo"]

VERKOOPDAGEN_STANDAARD = (2, 5)  # woensdag en zaterdag (maandag = 0)
_LEGE_DAG = {
    "wedstrijden": 0, "training": False, "weer": None, "open": True, "evenementen": 0, "rustig": False, "groepen": (),
    "teams": (), "weekend": False,
}

# Per groep (bijv. 'UC', zie Start > Agenda) leert het model een bijstelling bovenop de soort (druk of rustig):
# een effect 'groep:uc' dat bij 0 begint. Zo leren 'UC Lunch' en 'UC Activiteit' samen hoe UC afwijkt van een
# gemiddeld evenement van die soort, ook als het aantal mensen niet bekend is.
GROEP_PREFIX = "groep:"
GROEP_ONZEKERHEID = 0.5
GROEP_GRENZEN = (-0.3, 2.0)


def groep_sleutel(groep):
    return GROEP_PREFIX + groep.strip().lower()


# Hoeveel mensen er op een evenement komen (2.35.0): een feest voor 150 mensen telt zwaarder dan een voor 30. Het gewicht is
# het aantal mensen gedeeld door de gewone grootte: het middelste aantal van de evenementen die al geweest zijn. Zo leert het
# model wat er per persoon verkocht wordt, en rekent een volgend evenement daarmee. Is er nog maar van een paar evenementen een
# aantal bekend, dan zegt die gewone grootte nog weinig: het gewicht telt dan maar voor een deel mee (de macht n / (n + 2), dus
# een derde bij één bekend aantal en de helft bij twee). Zonder aantal is het gewicht 1, een gewoon evenement van die soort.
GROOTTE_VOORZICHTIG = 2
GROOTTE_GRENZEN = (0.25, 4.0)


def grootte_gewicht(personen, gewoon):
    """Hoe zwaar de evenementen van een dag samen tellen; 1 is een gewoon evenement. personen: per evenement het aantal mensen,
    of None; gewoon: (de gewone grootte, hoe zwaar die meetelt), zie gewone_groottes. Is er ook een evenement zonder aantal
    bij, dan is het samen minstens een gewoon evenement."""
    aantal, macht = gewoon
    bekend = sum(p for p in personen if p)
    if not bekend or not aantal:
        return 1.0
    gewicht = min(GROOTTE_GRENZEN[1], max(GROOTTE_GRENZEN[0], (bekend / aantal) ** macht))
    return gewicht if all(personen) else max(1.0, gewicht)


# Per team leert het model hoeveel drukker (of rustiger) een thuiswedstrijd van dat team is dan een gemiddelde
# thuiswedstrijd: een effect 'team:blauw geel'15 2' dat bij 0 begint, bovenop het effect van een thuiswedstrijd. Zo
# trekt het eerste elftal na een tijdje meer publiek dan een jeugdteam, zonder dat je dat hoeft in te stellen.
TEAM_PREFIX = "team:"
TEAM_ONZEKERHEID = 0.4
TEAM_GRENZEN = (-0.3, 1.0)
# Met de ruimere grenzen (2.28.2) mag een team ook rustige thuiswedstrijden hebben: de 7-tegen-7 van 18+1 op vrijdagavond
# trekt veel minder dan een zaterdag met het tweede. In de gewone grenzen zat 18+1 tegen de ondergrens (-30%), en dan
# rekenden de manieren met de woensdag apart zo'n vrijdag als een drukke wedstrijddag.
TEAM_GRENZEN_RUIM = (-2.5, 1.5)
TEAM_ONZEKERHEID_RUIM = 1.0


def team_sleutel(team):
    return TEAM_PREFIX + (team or "").strip().lower()


# Per soort product (de categorie, zoals Bier of Voorgemixte) een eigen patroon (2.28.0): bovenop het effect van een
# thuiswedstrijd en een trainingsavond leert het model per soort hoeveel drukker of rustiger die soort het dan heeft. Bozu
# gaat bijvoorbeeld bijna alleen op wedstrijddagen en feesten, en op een woensdag vrijwel niet. Zonder dit kregen alle
# producten hetzelfde patroon. Het begint bij 0 (geen verschil met de rest) en leert alleen bij waar data voor is.
SOORT_PREFIX = "soort:"
SOORT_ONZEKERHEID = 0.5
SOORT_GRENZEN = {"wedstrijd": (-1.0, 3.0), "training": (-0.9, 1.5)}
SOORT_EFFECTEN = tuple(SOORT_GRENZEN)  # de effecten die per soort mogen verschillen


def soort_sleutel(soort, effect):
    """'soort:bier:wedstrijd': de bijstelling van 'effect' (wedstrijd of training) voor deze soort product."""
    return f"{SOORT_PREFIX}{(soort or '').strip().lower()}:{effect}"


# De berekeningen waaruit de prognose kiest (2.28.0, zie voorspelling._kies_berekening): de gewone van voor 2.28.0, met de
# ruimere grenzen, en met daarbovenop een eigen patroon per soort product. De prognose neemt de eenvoudigste die in de
# terugtoets het best scoort; een uitgebreidere moet dan echt beter zijn.
BEREKENINGEN = {
    "gewoon": {"ruim": False, "per_soort": False},
    "ruim": {"ruim": True, "per_soort": False},
    "per_soort": {"ruim": True, "per_soort": True},
    "dagbedrag": {"dagbedrag": True},  # een heel andere manier (2.29.0), zie voorspelling/dagbedrag.py
}
BEREKENING_NAMEN = {
    "gewoon": "de berekening van voor 2.28.0",
    "ruim": "de woensdag en rustige wedstrijden apart",
    "per_soort": "de woensdag en rustige wedstrijden apart, per soort product",
    "dagbedrag": "een bedrag per soort dag",
}


def aanname(naam):
    """De aanname (voorkennis) van een effect: uit PRIOR, of 0 voor de bijstelling van een groep."""
    return PRIOR.get(naam, 0.0)


def onzekerheid(naam, ruim=False):
    if naam.startswith(TEAM_PREFIX):
        return TEAM_ONZEKERHEID_RUIM if ruim else TEAM_ONZEKERHEID
    if naam.startswith(SOORT_PREFIX):
        return SOORT_ONZEKERHEID
    return ONZEKERHEID.get(naam, GROEP_ONZEKERHEID)


def grenzen(naam, ruim=False):
    if ruim and naam in GRENZEN_RUIM:
        return GRENZEN_RUIM[naam]
    if naam.startswith(TEAM_PREFIX):
        return TEAM_GRENZEN_RUIM if ruim else TEAM_GRENZEN
    if naam.startswith(SOORT_PREFIX):
        return SOORT_GRENZEN[naam.rsplit(":", 1)[1]]
    return GRENZEN.get(naam, GROEP_GRENZEN)


def lees_verkoopdagen(db):
    """(weekdagen, uitzonderingen): de weekdagen waarop standaard verkocht wordt
    (maandag = 0) en {datum-tekst: True/False} voor losse datums die daarvan
    afwijken (True = wel open, False = dicht). Zonder instelling: woensdag
    en zaterdag."""
    tekst = None
    try:
        rij = db.execute("SELECT verkoopdagen FROM instellingen WHERE id = 1").fetchone()
        tekst = rij["verkoopdagen"] if rij else None
    except Exception:  # kolom bestaat nog niet (oude database)
        pass
    dagen = {int(x) for x in (tekst or "").split(",") if x.strip().isdigit() and 0 <= int(x) <= 6}
    try:
        uitzonderingen = {
            r["datum"]: bool(r["open"]) for r in db.execute("SELECT datum, open FROM verkoop_uitzonderingen")
        }
    except Exception:  # tabel bestaat nog niet
        uitzonderingen = {}
    return (dagen or set(VERKOOPDAGEN_STANDAARD)), uitzonderingen


def lees_bevestigd_dicht(db):
    """De datums (tekst) die met de hand dicht zijn gezet, op de agenda of bij het nalopen vóór het tellen (2.31.0): daar
    is echt niets verkocht, dus ook een evenement maakt die dag niet open. Een gewone uitzondering 'dicht' (zoals de
    winterstop) doet dat wel: een feest in de winterstop is gewoon een verkoopdag."""
    try:
        return {r[0] for r in db.execute("SELECT datum FROM verkoop_uitzonderingen WHERE open = 0 AND bevestigd = 1")}
    except Exception:  # kolom bestaat nog niet (oude database)
        return set()


def lees_wedstrijddagen(db):
    """De weekdagen (maandag = 0) waarop de kantine alleen open is als er een thuiswedstrijd is, bijvoorbeeld zaterdag:
    zonder thuiswedstrijd is het dan dicht. Staat apart van de vaste verkoopdagen (zie lees_verkoopdagen)."""
    try:
        rij = db.execute("SELECT verkoopdagen_wedstrijd FROM instellingen WHERE id = 1").fetchone()
    except Exception:  # kolom bestaat nog niet (oude database)
        return set()
    tekst = rij[0] if rij else ""
    return {int(x) for x in (tekst or "").split(",") if x.strip().isdigit() and 0 <= int(x) <= 6}


def gewone_groottes(db):
    """{"druk": (het gewone aantal mensen, hoe zwaar het meetelt), "rustig": ...}: het middelste aantal van de evenementen van
    die soort waar het bij staat, en (0, 0) als er nog geen is. Alleen van evenementen tot en met de laatste telling (en niet
    ouder dan waar het model van leert): dan verandert het gewicht van een dag niet door iets wat nog moet komen, en rekent
    elk onderdeel van de prognose met dezelfde maat. Zie grootte_gewicht."""
    uit = {"druk": (0, 0.0), "rustig": (0, 0.0)}
    try:
        laatste = (db.execute("SELECT MAX(datum) FROM tellingen").fetchone()[0] or "")[:10]
        if not laatste:
            return uit
        eerste = (date.fromisoformat(laatste) - timedelta(weeks=MAX_WEKEN_GESCHIEDENIS)).isoformat()
        rijen = db.execute(
            """SELECT datum, CASE WHEN soort = 'rustig' THEN 'rustig' ELSE 'druk' END AS soort, personen FROM evenementen
               WHERE personen > 0 AND datum >= ? AND datum <= ? ORDER BY personen""", (eerste, laatste)
        ).fetchall()
    except sqlite3.OperationalError:  # oudere database zonder deze tabel of kolom
        return uit
    dicht = lees_bevestigd_dicht(db)  # daar is niets verkocht, dus het ging niet door
    for soort in uit:
        aantallen = [r["personen"] for r in rijen if r["soort"] == soort and r["datum"] not in dicht]
        n = len(aantallen)
        if n:
            uit[soort] = ((aantallen[(n - 1) // 2] + aantallen[n // 2]) / 2, n / (n + GROOTTE_VOORZICHTIG))
    return uit


def dag_is_open(dag, weekdagen, uitzonderingen, wedstrijddagen=(), thuiswedstrijd=False):
    """Wordt er op deze datum (date) verkocht? Een uitzondering wint; anders een vaste verkoopdag, of een dag die
    alleen bij een thuiswedstrijd open is en waarop er een is."""
    standaard = dag.weekday() in weekdagen or (dag.weekday() in wedstrijddagen and thuiswedstrijd)
    return uitzonderingen.get(dag.isoformat(), standaard)


# ---------------------------------------------------------------------------
# Kalender: wat gebeurt er op welke dag?
# ---------------------------------------------------------------------------


def wedstrijd_gewicht(aantal):
    """Drukte-gewicht van een dag met 'aantal' thuiswedstrijden: de eerste telt
    voor 1, elke extra voor 0,25 erbij (met een maximum van 4 wedstrijden)."""
    if aantal <= 0:
        return 0.0
    return 1.0 + 0.25 * (min(aantal, 4) - 1)


def weer_score(max_temp, neerslag_kans):
    """+1 bij mooi weer (warm en droog), -1 bij regen, anders 0. None als er
    geen weergegevens zijn."""
    if max_temp is None or neerslag_kans is None:
        return None
    if neerslag_kans >= 60:
        return -1.0
    if max_temp >= 18 and neerslag_kans < 30:
        return 1.0
    return 0.0


def lees_kalender(db, van, tot):
    """{datum: {wedstrijden, training, weer, open, ...}} voor van t/m tot (date-objecten).
    Wedstrijden komen uit de gekoppelde teamagenda's, het weer uit de
    opgeslagen weergeschiedenis (laatst bekende verwachting per dag) en voor
    de komende dagen uit de actuele verwachting. Staat er bij een evenement hoeveel
    mensen er komen, dan zegt 'grootte' hoe zwaar het telt (en 'groep_grootte' per
    groep), zie grootte_gewicht; 'alleen_evenement': zonder evenement was het dicht."""
    wedstrijden, teams = {}, {}
    for r in db.execute(
        """SELECT datum, team FROM wedstrijden
           WHERE thuis = 1 AND afgelast = 0 AND datum >= ? AND datum <= ?""",
        (van.isoformat(), tot.isoformat()),
    ).fetchall():
        wedstrijden[r["datum"]] = wedstrijden.get(r["datum"], 0) + 1
        teams.setdefault(r["datum"], set()).add(team_sleutel(r["team"]))
    weer = {}
    for tabel in ("weer_historie", "weer_voorspelling"):  # voorspelling wint (vers)
        try:
            rijen = db.execute(
                f"SELECT datum, max_temp, neerslag_kans FROM {tabel} WHERE datum >= ? AND datum <= ?",
                (van.isoformat(), tot.isoformat()),
            ).fetchall()
        except Exception:  # tabel bestaat nog niet (oude database)
            rijen = []
        for r in rijen:
            weer[r["datum"]] = weer_score(r["max_temp"], r["neerslag_kans"])
    evenementen = lees_evenementen(db, van, tot)
    weekdagen, uitzonderingen = lees_verkoopdagen(db)
    wedstrijddagen = lees_wedstrijddagen(db)
    for iso in lees_bevestigd_dicht(db):  # echt niets verkocht: een evenement die dag telt dan niet mee
        evenementen.pop(iso, None)
    gewoon = gewone_groottes(db) if evenementen else None

    def gewicht(lijst):  # zijn er drukke evenementen bij, dan tellen alleen die: een lunch op de dag van een feest niet
        druk = [personen for _, soort, _, personen in lijst if soort != "rustig"]
        return grootte_gewicht(druk or [personen for *_, personen in lijst], gewoon["druk" if druk else "rustig"])

    kalender = {}
    dag = van
    while dag <= tot:
        iso = dag.isoformat()
        # Een evenement is altijd een verkoopdag, ook op een dag dat de kantine anders dicht is. Een druk evenement
        # (toernooi, feest) maakt de dag drukker; een rustige activiteit (lunch, vergadering) op een dag dat de kantine
        # anders dicht is, telt als een klein deel van een gewone dag. Op een gewone verkoopdag verandert die niets.
        lijst = evenementen.get(iso, [])
        soorten = [soort for _, soort, _, _ in lijst]
        gewoon_open = dag_is_open(dag, weekdagen, uitzonderingen, wedstrijddagen, bool(wedstrijden.get(iso)))
        # De bijstelling van een groep geldt waar het effect van zijn evenement geldt: een druk evenement altijd, een
        # rustige activiteit alleen op een dag dat de kantine anders dicht is.
        tellen_mee = [e for e in lijst if e[1] != "rustig" or not gewoon_open]
        groepen = tuple(sorted({groep_sleutel(groep) for _, _, groep, _ in tellen_mee if groep}))
        kalender[dag] = {
            "wedstrijden": wedstrijden.get(iso, 0),
            # In de winterstop wordt er niet getraind, ook niet als de kantine die woensdag open is voor een evenement.
            "training": dag.weekday() == TRAININGSDAG and bool(uitzonderingen.get(iso, True)),
            "weer": weer.get(iso),
            "open": gewoon_open or bool(soorten),
            "evenementen": sum(1 for soort in soorten if soort != "rustig"),
            "rustig": bool(soorten) and not gewoon_open and all(soort == "rustig" for soort in soorten),
            "groepen": groepen,
            "alleen_evenement": bool(soorten) and not gewoon_open,
            "grootte": gewicht(tellen_mee) if tellen_mee else 1.0,
            "groep_grootte": {g: gewicht([e for e in tellen_mee if e[2] and groep_sleutel(e[2]) == g]) for g in groepen},
            "personen": sum(personen or 0 for *_, personen in tellen_mee),
            "teams": tuple(sorted(teams.get(iso, ()))) if gewoon_open or soorten else (),
            "weekend": dag.weekday() >= 5,
        }
        dag += timedelta(days=1)
    return kalender


def lees_evenementen(db, van, tot):
    """{datum (tekst): [(naam, soort, groep, personen), ...]} van de evenementen van van t/m tot (date-objecten), zie Start >
    Agenda. Soort is 'druk' of 'rustig'; groep is bijv. 'UC' of None; personen is het aantal mensen of None."""
    uitkomst = {}
    try:
        rijen = db.execute(
            """SELECT datum, naam, COALESCE(soort, 'druk') AS soort, groep, personen FROM evenementen
               WHERE datum >= ? AND datum <= ? ORDER BY datum, id""",
            (van.isoformat(), tot.isoformat()),
        ).fetchall()
    except sqlite3.OperationalError:  # oudere database zonder deze tabel
        rijen = []
    for r in rijen:
        uitkomst.setdefault(r["datum"], []).append((r["naam"], r["soort"], r["groep"], r["personen"]))
    return uitkomst


def dagsoorten(kenmerken, met_grootte=True):
    """Wat voor dag het is, voor de manier met een bedrag per soort dag (2.29.0, zie voorspelling/dagbedrag.py): {soort dag:
    hoe vaak}, met de kenmerken uit lees_kalender. Op één dag kan meer zijn: een training, een wedstrijd en een evenement
    tellen bij elkaar op. Een evenement telt zwaarder of lichter naar het aantal mensen (zonder met_grootte: gewoon als één).
    Leeg als de kantine dicht is."""
    if not kenmerken.get("open", True):
        return {}
    soorten = {}
    wedstrijden = kenmerken.get("wedstrijden", 0)
    if wedstrijden and kenmerken.get("weekend"):
        soorten["weekendwedstrijd"] = 1.0
        if wedstrijden > 1:
            soorten["extra"] = min(wedstrijden, 4) - 1.0
    elif wedstrijden:  # een avond door de week (een vrijdag 7-tegen-7): hoeveel wedstrijden er dan zijn, maakt weinig uit
        soorten["avondwedstrijd"] = 1.0
    if kenmerken.get("training"):
        soorten["trainingsavond"] = 1.0
    grootte = kenmerken.get("grootte", 1.0) if met_grootte else 1.0
    if kenmerken.get("evenementen"):
        soorten["feest"] = grootte
    if kenmerken.get("rustig"):
        soorten["activiteit"] = grootte
    return soorten or {"gewone_dag": 1.0}


def _dag_venster(dag):
    begin = datetime.combine(dag, time(DAG_BEGIN_UUR, 0))
    return begin, begin + timedelta(days=1)


def eerste_dag_na(tijdstip):
    """De eerste kantinedag (die loopt van 12.00 tot 12.00 uur) die voor het grootste deel na dit tijdstip valt (2.31.0):
    na een telling op zaterdag om 18.00 uur is dat de zaterdag zelf, na een telling om 10.00 uur ook (de vrijdag is dan
    al bijna om), na een telling om 01.00 uur 's nachts de dag erna."""
    dag = (tijdstip - timedelta(hours=DAG_BEGIN_UUR)).date()
    return dag + timedelta(days=1) if _dag_venster(dag)[1] - tijdstip < timedelta(hours=12) else dag


def blootstelling(start, einde, kalender):
    """Hoeveel 'dag-equivalent' een periode bevat, opgesplitst:
    D = open dagen, M = wedstrijddagen (gewogen), T = trainingsavonden, S = weerscore
    (mooi +, regen -), W = dagen waarvan het weer bekend is, E en R = evenementen en
    rustige activiteiten (gewogen naar het aantal mensen, zie grootte_gewicht),
    B = de gewone dag waar dat bovenop komt (D, maar een dag die alleen voor een
    evenement open is telt zo zwaar als dat evenement), K = de dagen per soort dag
    (zie dagsoorten) en N = hetzelfde zonder dat gewicht. Een dag telt
    mee naar rato van hoeveel van zijn 12-12-venster in de periode valt. Een dag
    waarop niet verkocht wordt (zie lees_verkoopdagen) telt helemaal niet mee."""
    D = B = M = MD = T = S = W = E = R = 0.0
    G, K, N = {}, {}, {}
    dag = (start - timedelta(hours=DAG_BEGIN_UUR)).date()
    while True:
        d_begin, d_eind = _dag_venster(dag)
        if d_begin >= einde:
            break
        deel = (min(einde, d_eind) - max(start, d_begin)).total_seconds() / 86400
        k = kalender.get(dag) or _LEGE_DAG
        if deel > 0 and k.get("open", True):
            grootte, groep_grootte = k.get("grootte", 1.0), k.get("groep_grootte") or {}
            D += deel
            B += deel * (grootte if k.get("alleen_evenement") else 1.0)
            M += deel * wedstrijd_gewicht(k["wedstrijden"])
            MD += deel * (1.0 if k["wedstrijden"] else 0.0)  # wedstrijddagen, ongewogen (zie model: team-effecten)
            T += deel * (1.0 if k["training"] else 0.0)
            E += deel * (grootte if k.get("evenementen") else 0.0)
            R += deel * (grootte if k.get("rustig") else 0.0)
            for sleutel in (*k.get("groepen", ()), *k.get("teams", ())):  # bijstellingen per groep en per team
                G[sleutel] = G.get(sleutel, 0.0) + deel * groep_grootte.get(sleutel, 1.0)
            for soorten, som in ((dagsoorten(k), K), (dagsoorten(k, met_grootte=False), N)):
                for soort_dag, aantal in soorten.items():
                    som[soort_dag] = som.get(soort_dag, 0.0) + deel * aantal
            if k["weer"] is not None:
                S += deel * k["weer"]
                W += deel
        dag += timedelta(days=1)
    return {"D": D, "B": B, "M": M, "MD": MD, "T": T, "S": S, "W": W, "E": E, "R": R, "G": G, "K": K, "N": N}


def gewone_dagen(b):
    """De gewone dagen in een blootstelling, waar de effecten bovenop komen (B; zonder evenementen gelijk aan D)."""
    return b.get("B", b["D"])


def _drukte_per_dagsoort(aantallen, effecten, soort):
    """De drukte volgens de manier met een bedrag per soort dag: aantallen = {soort dag: hoe vaak}. Een soort product die de
    tellingen niet kennen, krijgt de drukte van alles samen."""
    factor = effecten["dagen"].get(soort) or effecten["dagen"][None]
    return sum(factor[soort_dag] * aantal for soort_dag, aantal in aantallen.items())


def drukte(b, effecten, soort=None):
    """Aantal 'normale dagen' dat deze blootstelling waard is (nooit minder dan 0). soort: de soort product (de
    categorie), voor de bijstelling per soort als het model die heeft geleerd (zie SOORT_PREFIX)."""
    if "dagen" in effecten:
        return _drukte_per_dagsoort(b["K"], effecten, soort)
    totaal = (
        gewone_dagen(b) + effecten["wedstrijd"] * b["M"] + effecten["training"] * b["T"] + effecten["weer"] * b["S"]
        + effecten.get("evenement", 0.0) * b.get("E", 0.0)
        + effecten.get("rustig", 0.0) * b.get("R", 0.0)
        + sum(effecten.get(groep, 0.0) * deel for groep, deel in b.get("G", {}).items())
    )
    if soort:
        totaal += (effecten.get(soort_sleutel(soort, "wedstrijd"), 0.0) * b["M"]
                   + effecten.get(soort_sleutel(soort, "training"), 0.0) * b["T"])
    return max(0.0, totaal)


def dag_drukte(kenmerken, effecten, soort=None):
    """Hoeveel 'normale dagen' één dag waard is, met de kenmerken uit lees_kalender (0 als de kantine dicht is, nooit
    minder dan 0). Dezelfde som als drukte(), maar voor een hele dag."""
    if not kenmerken.get("open", True):
        return 0.0
    if "dagen" in effecten:
        return _drukte_per_dagsoort(dagsoorten(kenmerken), effecten, soort)
    m = wedstrijd_gewicht(kenmerken.get("wedstrijden", 0))
    t = 1.0 if kenmerken.get("training") else 0.0
    grootte, groep_grootte = kenmerken.get("grootte", 1.0), kenmerken.get("groep_grootte") or {}
    totaal = (
        (grootte if kenmerken.get("alleen_evenement") else 1.0)
        + effecten["wedstrijd"] * m + effecten["training"] * t + effecten["weer"] * (kenmerken.get("weer") or 0.0)
        + effecten.get("evenement", 0.0) * (grootte if kenmerken.get("evenementen") else 0.0)
        + effecten.get("rustig", 0.0) * (grootte if kenmerken.get("rustig") else 0.0)
        + sum(effecten.get(s, 0.0) * groep_grootte.get(s, 1.0)
              for s in (*kenmerken.get("groepen", ()), *kenmerken.get("teams", ())))
    )
    if soort:
        totaal += effecten.get(soort_sleutel(soort, "wedstrijd"), 0.0) * m + effecten.get(soort_sleutel(soort, "training"), 0.0) * t
    return max(0.0, totaal)
