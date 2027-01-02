"""Start > Agenda: wat er in de kantine gebeurt, per dag op één plek, en sinds 2.31.0 ook waar je het allemaal instelt. Sinds
2.34.0 staat het op een kalender per maand (bouw_maand), met daarnaast de lijst van de komende weken (bouw_agenda).

Per dag: of de kantine open is (de vaste verkoopdagen en de uitzonderingen), de thuiswedstrijden (uit de gekoppelde
teamagenda's of zelf toegevoegd), de evenementen en feesten, de bardiensten (Kantine-tv > Bardienst), de trainingsavond
en het weer. Behalve de komende weken ook de dagen sinds de laatste telling, zodat je die nog kunt rechtzetten voor de
volgende telling (zie ook het nalopen vóór het tellen, routes/tellen/nalopen.py). De verwachte omzet per dag komt uit het
voorspelmodel en haalt de pagina apart op (zie routes/activiteiten.py), want dat rekent op de server soms enkele seconden."""

from datetime import date, datetime, timedelta

import feesten
import weer
from club_van_20.seizoenen import SEIZOEN_STARTMAAND, seizoen_van_datum
from evenementen import beschrijf
from helpers.omzet import TRAININGSDAG
from helpers.tijd import _MAANDEN_KORT, NACHT_TOT, datum_lang, now_str
from voorspelling.basis import (  # noqa: F401 (eerste_dag_na: voor routes/activiteiten.py)
    dag_is_open,
    eerste_dag_na,
    lees_bevestigd_dicht,
    lees_verkoopdagen,
    lees_wedstrijddagen,
)
from wedstrijd_agenda import team_kort, teams_kort, wedstrijd_naam

DAG_NAMEN = ["maandag", "dinsdag", "woensdag", "donderdag", "vrijdag", "zaterdag", "zondag"]
MAAND_NAMEN = ["januari", "februari", "maart", "april", "mei", "juni", "juli", "augustus", "september", "oktober",
               "november", "december"]
DAGEN_KEUZES = (14, 21, 28)
STANDAARD_DAGEN = 21
MAX_JAREN_BLADEREN = 5  # zo ver kun je op de kalender terug en vooruit


def kies_dagen(waarde):
    try:
        dagen = int(waarde)
    except (TypeError, ValueError):
        return STANDAARD_DAGEN
    return dagen if dagen in DAGEN_KEUZES else STANDAARD_DAGEN


def _per_datum(rijen):
    uitkomst = {}
    for r in rijen:
        uitkomst.setdefault(r["datum"], []).append(r)
    return uitkomst


def bouw_dagen(db, vandaag, van, tot, doen=None):
    """Elke dag van van t/m tot (date) met alles wat er dan is, en hoe hij op de agenda staat ('labels', 'wanneer' en
    'voorlezen'). 'leeg' is een dag waarop er niets is: de kantine dicht, en geen wedstrijd, evenement of bardienst.
    doen: wat er op een dag uiterlijk gedaan moet zijn (agenda_doen.te_doen); de app vraagt daar niet naar."""
    if tot < van:
        return []
    van_iso, tot_iso = van.isoformat(), tot.isoformat()
    weekdagen, uitzonderingen = lees_verkoopdagen(db)
    wedstrijddagen = lees_wedstrijddagen(db)
    bevestigd_dicht = lees_bevestigd_dicht(db)
    opmerkingen = {
        r["datum"]: r["opmerking"]
        for r in db.execute("SELECT datum, opmerking FROM verkoop_uitzonderingen WHERE datum >= ? AND datum <= ?", (van_iso, tot_iso))
    }
    wedstrijden = _per_datum([
        {**dict(w), "kort": team_kort(w)}
        for w in db.execute(
            """SELECT id, datum, tijd, team, omschrijving, afgelast, handmatig FROM wedstrijden
               WHERE thuis = 1 AND afgelast_bron IS NOT 'weg' AND datum >= ? AND datum <= ?
               ORDER BY datum, COALESCE(tijd, ''), team""",
            (van_iso, tot_iso),
        ).fetchall()
    ])
    rijen = db.execute("SELECT * FROM evenementen WHERE datum >= ? AND datum <= ? ORDER BY datum, id", (van_iso, tot_iso)).fetchall()
    bezig = feesten.met_iets_klaar(db) if rijen else set()
    evenementen = _per_datum([beschrijf(r, feesten.is_klaargezet(db, r, bezig)) for r in rijen])
    # Een dienst die na middernacht begint, staat bij de avond ervoor (zoals de nachtdienst van een feest), en niet op
    # een dag dat de kantine dicht is. Alleen op de eerste dag blijft hij staan: de avond ervoor staat er niet meer bij.
    bardiensten = {}
    for b in db.execute(
        "SELECT datum, start_tijd, eind_tijd, namen FROM kiosk_bardiensten WHERE datum >= ? AND datum <= ? ORDER BY datum, start_tijd",
        (van_iso, (tot + timedelta(days=1)).isoformat()),
    ).fetchall():
        dag = b["datum"]
        if b["start_tijd"] and b["start_tijd"] < NACHT_TOT and dag > van_iso:
            dag = (date.fromisoformat(dag) - timedelta(days=1)).isoformat()
        if dag <= tot_iso:
            bardiensten.setdefault(dag, []).append(b)
    weer_per_dag = {
        w["datum"]: w
        for w in db.execute("SELECT * FROM weer_voorspelling WHERE datum >= ? AND datum <= ?", (van_iso, tot_iso)).fetchall()
    }

    uitkomst = []
    for i in range((tot - van).days + 1):
        dag = van + timedelta(days=i)
        iso = dag.isoformat()
        vast_open = dag.weekday() in weekdagen
        thuis = any(not w["afgelast"] for w in wedstrijden.get(iso, []))
        standaard_open = dag_is_open(dag, weekdagen, {}, wedstrijddagen, thuis)
        open_ = (dag_is_open(dag, weekdagen, uitzonderingen, wedstrijddagen, thuis) or iso in evenementen) \
            and iso not in bevestigd_dicht
        w = weer_per_dag.get(iso)
        regel = {
            "datum": iso,
            "dag": dag,
            "anker": f"dag-{iso}",
            "weekdag": DAG_NAMEN[dag.weekday()],
            "datum_tekst": f"{dag.day} {MAAND_NAMEN[dag.month - 1]}",
            "vandaag": dag == vandaag,
            "morgen": dag == vandaag + timedelta(days=1),
            "geweest": dag < vandaag,
            "open": open_,
            # Afwijkend van de vaste dagen: een gesloten vaste verkoopdag, of een extra open dag.
            "uitzondering": None if iso not in uitzonderingen else ("dicht" if not uitzonderingen[iso] else "open"),
            "uitzondering_tekst": opmerkingen.get(iso),
            "bevestigd_dicht": iso in bevestigd_dicht,
            "dicht_op_vaste_dag": vast_open and not open_,
            # Een thuiswedstrijd op een dag waarop je normaal niet verkoopt, en er is nog niets over vastgelegd.
            "onbeslist": thuis and not standaard_open and not open_ and iso not in uitzonderingen,
            "wedstrijden": wedstrijden.get(iso, []),
            "evenementen": evenementen.get(iso, []),
            "bardiensten": bardiensten.get(iso, []),
            "doen": (doen or {}).get(iso, []),
            # Niet in de winterstop: dan is de kantine alleen open omdat er een evenement is.
            "training": open_ and dag.weekday() == TRAININGSDAG and bool(uitzonderingen.get(iso, True)),
            "weer": {"label": weer.weer_label(w["weercode"]), "icoon": weer.weer_icoon(w["weercode"]),
                     "max_temp": w["max_temp"], "neerslag_kans": w["neerslag_kans"]} if w else None,
        }
        regel["leeg"] = not (open_ or regel["wedstrijden"] or regel["evenementen"] or regel["bardiensten"] or regel["doen"]
                             or regel["dicht_op_vaste_dag"])
        regel["band"] = None  # alleen op de kalender, zie _zet_banden
        regel["labels"], regel["wanneer"], regel["voorlezen"] = _labels(regel), wanneer(dag, vandaag), _voorlezen(regel)
        uitkomst.append(regel)
    return uitkomst


def bouw_agenda(db, vandaag, dagen=STANDAARD_DAGEN, van=None, tot=None, doen=None):
    """[{'week', 'van', 'tot', 'dagen': [...]}]: per week de dagen waarop er iets is (de kantine open, een wedstrijd,
    een evenement of een bardienst, of een vaste verkoopdag die dicht is). Een dag zonder iets blijft weg. Standaard
    vanaf vandaag de komende 'dagen' dagen; met van en tot (date) een andere reeks, zoals de dagen sinds de laatste
    telling (die krijgen 'geweest')."""
    weken = []
    for regel in bouw_dagen(db, vandaag, van or vandaag, tot or vandaag + timedelta(days=dagen - 1), doen):
        if regel["leeg"]:
            continue
        dag = regel["dag"]
        jaar, week, _ = dag.isocalendar()
        if not weken or weken[-1]["week"] != week:
            maandag = dag - timedelta(days=dag.weekday())
            weken.append({"week": week, "jaar": jaar, "van": maandag, "tot": maandag + timedelta(days=6), "dagen": []})
        weken[-1]["dagen"].append(regel)
    return weken


# ---------- De kalender (2.34.0) ----------


def lees_dag(tekst):
    try:
        return date.fromisoformat((tekst or "").strip())
    except ValueError:
        return None


def kies_maand(tekst, dag, vandaag):
    """De eerste dag van de maand die de kalender laat zien: die van dag (een dag die je aanwees), anders van tekst
    ('2027-01'), anders deze maand."""
    gekozen = dag or lees_dag(f"{(tekst or '').strip()}-01") or vandaag
    if abs(gekozen.year - vandaag.year) > MAX_JAREN_BLADEREN:
        gekozen = vandaag
    return gekozen.replace(day=1)


def _maand_verder(maand, aantal):
    totaal = maand.year * 12 + maand.month - 1 + aantal
    return date(totaal // 12, totaal % 12 + 1, 1)


def _maand_link(maand):
    return {"iso": f"{maand:%Y-%m}", "naam": f"{MAAND_NAMEN[maand.month - 1]} {maand.year}", "kort": _MAANDEN_KORT[maand.month - 1]}


def _labels(d):
    """Wat er in het vakje van een dag staat: [{"soort", "tekst", "tijd", "lang", "bij"}], het belangrijkste eerst: een
    thuiswedstrijd (met de eerste aftrap en de teams), dan de evenementen. 'lang' (in plaats van tekst) en 'bij' zijn voor de
    lijsten, waar meer ruimte is: voor wie een evenement is, hoe laat, en met hoeveel."""
    uit = []
    spelen = [w for w in d["wedstrijden"] if not w["afgelast"]]
    if spelen:
        teams = teams_kort([w for w in spelen if w["kort"] != "Thuiswedstrijd"])  # dat staat er al
        uit.append({"soort": "thuis", "tekst": teams, "tijd": next((w["tijd"] for w in spelen if w["tijd"]), None)})
    uit += [{"soort": e["soort"], "tekst": e["naam"], "bij": e["details"]} for e in d["evenementen"]]
    if d["wedstrijden"] and not spelen:
        uit.append({"soort": "afgelast", "tekst": "wedstrijd afgelast"})
    if d["onbeslist"]:
        uit.append({"soort": "vraag", "tekst": "open of dicht?"})
    elif d["uitzondering"] == "open" and not d["evenementen"]:
        uit.append({"soort": "extra", "tekst": d["uitzondering_tekst"] or "extra open"})
    elif d["uitzondering"] == "dicht" and not d["open"] and not d["band"]:
        niets = d["bevestigd_dicht"] and d["geweest"]
        uit.append({"soort": "gesloten", "tekst": "niets verkocht" if niets else d["uitzondering_tekst"] or "dicht"})
    uit += [{"soort": x["soort"], "tekst": x["kort"], "lang": x["tekst"], "bij": x["bij"], "te_laat": x["te_laat"]} for x in d["doen"]]
    if d["training"]:
        uit.append({"soort": "training", "tekst": "training"})
    return uit


def wanneer(dag, vandaag):
    dagen = (dag - vandaag).days
    if abs(dagen) <= 1:
        return ("gisteren", "vandaag", "morgen")[dagen + 1]
    return f"over {dagen} dagen" if dagen > 0 else f"{-dagen} dagen geleden"


def _voorlezen(d):
    """Een dag in één regel, voor wie de kalender niet ziet en als je de muis erop houdt."""
    delen = [("afgelast: " if w["afgelast"] else "thuis: ") + wedstrijd_naam(w) + (f" om {w['tijd']}" if w["tijd"] else "")
             for w in d["wedstrijden"]]
    delen += [e["naam"] + (f" ({e['details']})" if e["details"] else "") for e in d["evenementen"]]
    if d["training"]:
        delen.append("trainingsavond")
    delen += [("te laat: " if x["te_laat"] else "te doen: ") + x["tekst"] for x in d["doen"]]
    kantine = "kantine open" if d["open"] else "kantine dicht" + (f" ({d['uitzondering_tekst']})" if d["uitzondering_tekst"] else "")
    return f"{datum_lang(d['dag'])}, {kantine}{': ' + '; '.join(delen) if delen else ''}"


def _zet_banden(dagen):
    """Een periode dat de kantine dicht is (minstens twee dagen met dezelfde opmerking, zoals de winterstop) loopt als een band
    door de kalender. Zet bij die dagen 'band': de tekst."""
    begin = 0
    for i in range(len(dagen) + 1):
        d = dagen[i] if i < len(dagen) else None
        eerste = dagen[begin]
        if d and d["uitzondering"] == "dicht" and eerste["uitzondering"] == "dicht" and d["uitzondering_tekst"] == eerste["uitzondering_tekst"]:
            continue
        if i - begin >= 2 and eerste["uitzondering"] == "dicht":
            for x in dagen[begin:i]:
                x["band"] = x["uitzondering_tekst"] or "Dicht"
        begin = i


def _banden(week, dagen):
    """De stukken band in één week: [{"van", "tot" (de kolommen, 1 t/m 7), "tekst", "begint", "eindigt"}]."""
    uit = []
    plek = dagen.index(week[0])
    for i, d in enumerate(week):
        if not d["band"]:
            continue
        if uit and uit[-1]["tot"] == i and uit[-1]["tekst"] == d["band"]:
            uit[-1]["tot"] = i + 1
        else:
            vorige = dagen[plek + i - 1] if plek + i > 0 else None
            uit.append({"van": i + 1, "tot": i + 1, "tekst": d["band"], "begint": bool(vorige) and vorige["band"] != d["band"]})
        volgende = dagen[plek + i + 1] if plek + i + 1 < len(dagen) else None
        uit[-1]["eindigt"] = bool(volgende) and volgende["band"] != d["band"]
    return uit


def bouw_maand(db, vandaag, maand, doen=None):
    """De kalender van een maand (maand: de eerste dag ervan), in hele weken: {"naam", "iso", "vorige", "volgende", "nu" (het is
    deze maand), "weken": [{"week", "dagen" (zeven, zie bouw_dagen), "banden"}], "doen" (welke soorten er bij Te doen staan)}."""
    laatste = _maand_verder(maand, 1) - timedelta(days=1)
    van, tot = maand - timedelta(days=maand.weekday()), laatste + timedelta(days=6 - laatste.weekday())
    dagen = bouw_dagen(db, vandaag, van, tot, doen)
    _zet_banden(dagen)
    for d in dagen:
        d["andere_maand"] = d["dag"].month != maand.month
        d["labels"] = _labels(d)  # opnieuw: binnen een band hoeft er niet bij elke dag 'dicht' te staan
    weken = [dagen[i: i + 7] for i in range(0, len(dagen), 7)]
    return {
        **_maand_link(maand), "vorige": _maand_link(_maand_verder(maand, -1)), "volgende": _maand_link(_maand_verder(maand, 1)),
        "nu": maand == vandaag.replace(day=1), "doen": {x["soort"] for d in dagen for x in d["doen"]},
        "weken": [{"week": w[0]["dag"].isocalendar()[1], "dagen": w, "banden": _banden(w, dagen)} for w in weken],
    }


def begin_dag(blad, gekozen, vandaag):
    """De dag die openstaat als je de kalender opent: de dag die je aanwees, anders vandaag, en in een andere maand de eerste dag
    met een evenement of een wedstrijd."""
    dagen = [d for w in blad["weken"] for d in w["dagen"]]
    voor = {d["dag"] for d in dagen}
    if gekozen in voor:
        return gekozen
    if blad["nu"]:
        return vandaag
    eigen = [d for d in dagen if not d["andere_maand"]]
    keuze = next((d for d in eigen if d["evenementen"]), None) or next((d for d in eigen if d["wedstrijden"]), eigen[0])
    return keuze["dag"]


def seizoensbalk(db, maand, vandaag):
    """De twaalf maanden van het seizoen waar deze maand in valt, met het aantal evenementen per maand: {"seizoen", "maanden":
    [{"iso", "naam", "kort", "aantal", "gekozen", "nu"}]}."""
    begin = date(maand.year if maand.month >= SEIZOEN_STARTMAAND else maand.year - 1, SEIZOEN_STARTMAAND, 1)
    maanden = [_maand_verder(begin, i) for i in range(12)]
    aantallen = dict(db.execute(
        "SELECT substr(datum, 1, 7), COUNT(*) FROM evenementen WHERE datum >= ? AND datum < ? GROUP BY 1",
        (begin.isoformat(), _maand_verder(begin, 12).isoformat()),
    ).fetchall())
    return {"seizoen": seizoen_van_datum(maand), "maanden": [
        {**_maand_link(m), "aantal": aantallen.get(f"{m:%Y-%m}", 0), "gekozen": m == maand, "nu": m == vandaag.replace(day=1)}
        for m in maanden
    ]}


def laatste_telling(db):
    """Wanneer er het laatst geteld is (datetime), of None."""
    rij = db.execute("SELECT datum FROM tellingen ORDER BY datum DESC, id DESC LIMIT 1").fetchone()
    try:
        return datetime.strptime(rij["datum"][:16], "%Y-%m-%d %H:%M") if rij else None
    except ValueError:
        return None


def zet_dag(db, dag, open_, opmerking=None):
    """Eén dag open of dicht zetten, op de agenda of bij het nalopen vóór het tellen (2.31.0). Dicht betekent: er is die
    dag echt niets verkocht, dus ook een evenement maakt hem niet open (bevestigd). Wat de vaste verkoopdagen (en een
    evenement) toch al zeggen, wordt geen uitzondering; een dag uit een periode (de winterstop) houdt zijn opmerking, zodat
    die periode in het overzicht één periode blijft. Committen doet de aanroeper."""
    iso = dag.isoformat()
    weekdagen, _ = lees_verkoopdagen(db)
    thuis = db.execute(
        "SELECT 1 FROM wedstrijden WHERE thuis = 1 AND afgelast = 0 AND datum = ?", (iso,)
    ).fetchone() is not None
    vanzelf_open = dag_is_open(dag, weekdagen, {}, lees_wedstrijddagen(db), thuis) or db.execute(
        "SELECT 1 FROM evenementen WHERE datum = ?", (iso,)
    ).fetchone() is not None
    bestaand = db.execute("SELECT open, opmerking FROM verkoop_uitzonderingen WHERE datum = ?", (iso,)).fetchone()
    if open_:
        if vanzelf_open:
            db.execute("DELETE FROM verkoop_uitzonderingen WHERE datum = ?", (iso,))
        elif not (bestaand and bestaand["open"]):
            db.execute(
                "INSERT OR REPLACE INTO verkoop_uitzonderingen (datum, open, opmerking, bevestigd) VALUES (?, 1, ?, 0)",
                (iso, opmerking),
            )
    elif vanzelf_open or (bestaand and bestaand["open"]):
        if not vanzelf_open:  # alleen een 'extra open' die weg moet
            db.execute("DELETE FROM verkoop_uitzonderingen WHERE datum = ?", (iso,))
        else:
            houden = bestaand["opmerking"] if bestaand and not bestaand["open"] and bestaand["opmerking"] else opmerking
            db.execute(
                "INSERT OR REPLACE INTO verkoop_uitzonderingen (datum, open, opmerking, bevestigd) VALUES (?, 0, ?, 1)",
                (iso, houden),
            )


NALOPEN_GELDIG_UREN = 12  # zo lang na het nalopen vraagt het tellen er niet nog eens naar


def moet_nalopen(db, nu=None):
    """Of de dagen sinds de laatste telling nog nagelopen moeten worden voordat er geteld wordt: niet als dat na de
    laatste telling al gebeurd is, in de afgelopen twaalf uur (anders zijn er intussen weer dagen bij gekomen)."""
    nu = nu or datetime.now()
    telling = laatste_telling(db)
    if telling is None:
        return False
    try:
        rij = db.execute("SELECT dagen_nagelopen_op FROM instellingen WHERE id = 1").fetchone()
        nagelopen = datetime.strptime(rij[0][:16], "%Y-%m-%d %H:%M") if rij and rij[0] else None
    except (ValueError, TypeError):
        nagelopen = None
    return not (nagelopen and nagelopen > telling and nu - nagelopen < timedelta(hours=NALOPEN_GELDIG_UREN))


def markeer_nagelopen(db):
    db.execute("UPDATE instellingen SET dagen_nagelopen_op = ? WHERE id = 1", (now_str(),))
