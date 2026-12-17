"""Een stand van voetbal.nl plakken (2.30.0) in plaats van W, GL en V overtypen (Kantine-tv > Diashow > Standen bijwerken).

Op voetbal.nl selecteer je de hele tabel, hier plak je hem in één vak. De site ziet aan de teams om welke poule het gaat en
neemt W, GL, V, de punten in mindering en de volgorde over. Meer poules na elkaar in hetzelfde vak mag. Komen er teams bij of
gaan er af (een nieuwe competitie), of lijkt het een oude stand, dan laat de site eerst zien wat er verandert."""

import re
import unicodedata
from difflib import SequenceMatcher

from agenda import CLUBNAAM
from helpers import club_van_team_naam

MAX_TEKST = 60_000
GETAL = re.compile(r"[+\-−–]?\d{1,3}")
MIN_GETALLEN = 5  # G, W, GL, V en P
MAX_GETALLEN = 8  # en daarna doelpunten voor, tegen en punten in mindering
MAX_MINDERING = 12
ZOALS_VOETBAL_NL = (0, 1, 2, 3, 4)  # G, W, GL, V, P
LIJKT_OP = 0.72  # zo veel moet een iets anders geschreven clubnaam lijken


class StandFout(ValueError):
    """Wat er mis is met het geplakte, in gewone woorden."""


# ---------- Lezen ----------


def _klopt(getallen, marge=0):
    """G = W + GL + V en P = 3 x W + GL, op hooguit 'marge' punten in mindering na."""
    g, w, gl, v, p = getallen
    return min(getallen) >= 0 and g == w + gl + v and 0 <= 3 * w + gl - p <= marge


def _regel(woorden):
    """(naam, getallen) van een rij die met spaties op één regel staat: "3 Haren 2 5 4 1 0 13 19 8 0". Ook de naam kan op een
    getal eindigen, dus de getallen beginnen waar ze bij elkaar optellen."""
    aantal = 0
    while aantal < len(woorden) and GETAL.fullmatch(woorden[-1 - aantal]):
        aantal += 1
    begin = len(woorden) - aantal
    for eerste in range(max(begin, len(woorden) - MAX_GETALLEN), len(woorden) - MIN_GETALLEN + 1):
        getallen = [_getal(w) for w in woorden[eerste:]]
        if eerste and (_klopt(getallen[:5], MAX_MINDERING)):
            return " ".join(woorden[:eerste]), getallen
    return " ".join(woorden), []


def _getal(woord):
    return int(re.sub(r"[−–]", "-", woord))


def _cellen(tekst):
    """De geplakte tabel als losse cellen, in de volgorde waarin ze stonden: een getal of een stuk tekst. Uit de browser komt
    een tabel met tabs of met elke cel op een eigen regel, uit een pdf of app met spaties."""
    cellen = []
    for stuk in re.split(r"[\t\r\n]+", tekst[:MAX_TEKST].replace("\xa0", " ")):
        woorden = stuk.split()
        if not woorden:
            continue
        if all(GETAL.fullmatch(w) for w in woorden):
            cellen.extend(_getal(w) for w in woorden)
            continue
        if len(woorden) > 1 and re.fullmatch(r"\d{1,2}\.?", woorden[0]) and not GETAL.fullmatch(woorden[1]):
            cellen.append(int(woorden.pop(0).rstrip(".")))  # de plaats vooraan de regel
        naam, getallen = _regel(woorden)
        cellen.extend([naam, *getallen])
    return cellen


def _rijen(cellen):
    """Elke tekst waar minstens vijf getallen op volgen is een team; al het andere (koppen, reclame) telt niet."""
    rijen, i = [], 0
    while i < len(cellen):
        if not isinstance(cellen[i], str):
            i += 1
            continue
        einde = i + 1
        while einde < len(cellen) and not isinstance(cellen[einde], str):
            einde += 1
        if einde - i > MIN_GETALLEN:
            plaats = cellen[i - 1] if i and not isinstance(cellen[i - 1], str) else None
            rijen.append({"naam": cellen[i], "getallen": cellen[i + 1:einde], "plaats": plaats})
        i = einde
    return rijen


def _volgorde(rijen):
    """Op welke plek G, W, GL, V en P staan: zoals op voetbal.nl, en klopt dat niet, dan de plek waar alle rijen wél bij elkaar
    optellen (een andere site zet de punten soms achteraan). None als er geen plek past."""
    breed = min(len(r["getallen"]) for r in rijen)
    plekken = [ZOALS_VOETBAL_NL] + [
        (g, w, w + 1, w + 2, p)
        for g in range(breed) for w in range(breed - 2) for p in range(breed) if len({g, w, w + 1, w + 2, p}) == 5
    ]
    for marge in (0, MAX_MINDERING):
        for plek in plekken:
            if all(_klopt([r["getallen"][i] for i in plek], marge) for r in rijen):
                return plek
    return None


def lees(tekst):
    """De tabellen uit het geplakte: per tabel een lijst teams {"naam", "gespeeld", "gewonnen", "gelijk", "verloren", "punten",
    "mindering"}, op volgorde van de stand. Geeft StandFout als er geen stand in staat of als de getallen niet kloppen."""
    tabellen = []
    for rij in _rijen(_cellen(tekst or "")):
        vorige = tabellen[-1][-1] if tabellen else None
        opnieuw = vorige and (
            (rij["plaats"] is not None and vorige["plaats"] is not None and rij["plaats"] <= vorige["plaats"])
            or any(_sleutel(r["naam"]) == _sleutel(rij["naam"]) for r in tabellen[-1])
        )
        if vorige is None or opnieuw:
            tabellen.append([])
        tabellen[-1].append(rij)
    tabellen = [t for t in tabellen if len(t) > 1]
    if not tabellen:
        raise StandFout("Hier staat geen stand in. Selecteer op voetbal.nl de hele tabel, van de eerste tot de laatste regel, "
                        "kopieer die en plak hem hier.")
    uit = []
    for tabel in tabellen:
        plek = _volgorde(tabel)
        if plek is None:
            fout = next((r for r in tabel if not _klopt(r["getallen"][:5], MAX_MINDERING)), tabel[0])
            g, w, gl, v, p = fout["getallen"][:5]
            raise StandFout(f"Bij {fout['naam']} kloppen de getallen niet: {g} gespeeld, {w} gewonnen, {gl} gelijk, {v} verloren "
                            f"en {p} punten. Er is niets veranderd. Kopieer de hele tabel nog een keer.")
        teams = []
        for r in tabel:
            g, w, gl, v, p = (r["getallen"][i] for i in plek)
            teams.append({"naam": r["naam"], "gespeeld": g, "gewonnen": w, "gelijk": gl, "verloren": v, "punten": p,
                          "mindering": 3 * w + gl - p})
        uit.append(teams)
    return uit


# ---------- Om welke poule gaat het ----------


def _sleutel(naam):
    """Een naam zonder wat per site verschilt: hoofdletters, spaties, streepjes en aanhalingstekens."""
    plat = unicodedata.normalize("NFKD", naam or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9+]+", "", plat)


def _delen(naam):
    """(club, teamnummer), zoals ("drachtsterboys", "o231")."""
    club = club_van_team_naam(naam)
    return _sleutel(club), _sleutel(naam[len(club):])


def _koppel(rijen, teams):
    """{nummer van de rij: team}. Eerst de namen die gelijk zijn (ook de naam waaronder het team de vorige keer geplakt is),
    dan wat er sterk op lijkt. Het teamnummer moet altijd kloppen: 'Haren 2' is nooit 'Haren 3'."""
    gevonden, over = {}, list(teams)
    for veld in ("naam", "bron_naam"):
        for i, rij in enumerate(rijen):
            team = next((t for t in over if t[veld] and _sleutel(t[veld]) == _sleutel(rij["naam"])), None)
            if i not in gevonden and team is not None:
                gevonden[i] = team
                over.remove(team)
    kansen = []
    for i, rij in enumerate(rijen):
        club, nummer = _delen(rij["naam"])
        for team in over if i not in gevonden else ():
            team_club, team_nummer = _delen(team["naam"])
            if club and team_club and (nummer == team_nummer or not nummer or not team_nummer):
                lijkt = 1.0 if min(len(club), len(team_club)) >= 4 and (club in team_club or team_club in club) else (
                    SequenceMatcher(None, club, team_club).ratio())
                if lijkt >= LIJKT_OP:
                    kansen.append((lijkt, i, team))
    for _lijkt, i, team in sorted(kansen, key=lambda k: -k[0]):
        if i not in gevonden and team in over:
            gevonden[i] = team
            over.remove(team)
    return gevonden, over


def _poules(db):
    return db.execute("SELECT * FROM kiosk_stand_poules ORDER BY volgorde, id").fetchall()


def _teams(db, sleutel):
    return db.execute("SELECT * FROM kiosk_stand_teams WHERE poule = ? ORDER BY volgorde, id", (sleutel,)).fetchall()


def _herken(db, rijen, bezet):
    """De poule waar de meeste van deze teams in staan. Na een nieuwe indeling is dat soms alleen het eigen team, en dat is
    genoeg. None als niets erop wijst."""
    beste, hoogste = None, 0
    for poule in _poules(db):
        if poule["sleutel"] in bezet:
            continue
        gevonden, _over = _koppel(rijen, _teams(db, poule["sleutel"]))
        eigen = any(t["eigen_team"] for t in gevonden.values())
        score = len(gevonden) + (0.5 if eigen else 0)
        if score > hoogste and (eigen or len(gevonden) * 2 >= len(rijen)):
            beste, hoogste = poule, score
    return beste


def voorstel(db, tabellen, keuzes=None):
    """Per tabel wat er gebeurt als je hem overneemt: {"poule" (de rij, of None), "titel", "teams", "weg", "nieuw",
    "waarschuwing", "direct"}. keuzes: {nummer van de tabel: sleutel van de poule, of "" voor een nieuwe}. direct: het zijn
    dezelfde teams met een nieuwere stand, dus er valt niets na te kijken."""
    keuzes, uit, bezet = keuzes or {}, [], set()
    poules = {p["sleutel"]: p for p in _poules(db)}
    bezet.update(s for s in keuzes.values() if s)
    for nummer, rijen in enumerate(tabellen):
        poule = poules.get(keuzes[nummer]) if nummer in keuzes else _herken(db, rijen, bezet)
        if poule is not None:
            bezet.add(poule["sleutel"])
        teams = _teams(db, poule["sleutel"]) if poule is not None else []
        gevonden, over = _koppel(rijen, teams)
        plaats = {t["id"]: i + 1 for i, t in enumerate(teams)}
        regels, minder, zeker = [], 0, True
        for i, rij in enumerate(rijen):
            team = gevonden.get(i)
            if team is not None:
                minder += rij["gespeeld"] < team["gewonnen"] + team["gelijk"] + team["verloren"]
                zeker = zeker and _sleutel(rij["naam"]) in (_sleutel(team["naam"]), _sleutel(team["bron_naam"]))
            regels.append({**rij, "team": team, "toon": team["naam"] if team is not None else rij["naam"],
                           "eigen": bool(team["eigen_team"]) if team is not None else CLUBNAAM in rij["naam"].lower(),
                           "was": plaats[team["id"]] if team is not None else None})
        nieuw = sum(1 for r in regels if r["team"] is None)
        waarschuwing = None
        if minder:
            waarschuwing = (f"Bij {minder} {'team' if minder == 1 else 'teams'} staan er minder wedstrijden dan nu op de tv. Is "
                            "dit een oude stand, of de stand van één periode?")
        elif over and not nieuw:
            waarschuwing = "Er staan minder teams in dan nu op de tv. Heb je de hele tabel geselecteerd?"
        uit.append({
            "poule": poule, "titel": poule["titel"] if poule is not None else "", "teams": regels, "weg": over, "nieuw": nieuw,
            "waarschuwing": waarschuwing, "direct": poule is not None and not (nieuw or over or minder) and zeker,
        })
    return uit


# ---------- Bewaren ----------


def bewaar(db, sleutel, deel, nu_tekst):
    """Zet de stand van één poule: de bekende teams krijgen hun nieuwe getallen en plaats (de naam en het logo blijven), nieuwe
    teams komen erbij en wie er niet meer in staat gaat eraf."""
    heeft_eigen = any(r["team"] is not None and r["team"]["eigen_team"] for r in deel["teams"])
    for volgorde, r in enumerate(deel["teams"]):
        waarden = (r["gewonnen"], r["gelijk"], r["verloren"], r["mindering"], volgorde, r["naam"])
        if r["team"] is not None:
            db.execute(
                """UPDATE kiosk_stand_teams SET gewonnen = ?, gelijk = ?, verloren = ?, mindering = ?, volgorde = ?, bron_naam = ?
                   WHERE id = ?""", (*waarden, r["team"]["id"]))
            continue
        eigen = 1 if r["eigen"] and not heeft_eigen else 0
        heeft_eigen = heeft_eigen or bool(eigen)
        db.execute(
            """INSERT INTO kiosk_stand_teams (gewonnen, gelijk, verloren, mindering, volgorde, bron_naam, poule, naam, club, eigen_team)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (*waarden, sleutel, r["naam"], club_van_team_naam(r["naam"]), eigen))
    for team in deel["weg"]:
        db.execute("DELETE FROM kiosk_stand_teams WHERE id = ?", (team["id"],))
    db.execute("UPDATE kiosk_stand_poules SET bijgewerkt_op = ? WHERE sleutel = ?", (nu_tekst, sleutel))


def uitslag(deel):
    """Eén zin over een poule die net bijgewerkt is: 'Zaterdag 2 (wij staan 2e met 18 punten)'."""
    for plaats, r in enumerate(deel["teams"], start=1):
        if r["eigen"]:
            return f"{deel['titel']} (wij staan {plaats}e met {r['punten']} {'punt' if r['punten'] == 1 else 'punten'})"
    return deel["titel"]
