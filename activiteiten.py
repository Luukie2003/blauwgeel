"""Start > Agenda: wat er in de kantine gebeurt, per dag op één plek, en sinds 2.31.0 ook waar je het allemaal instelt.

Per dag: of de kantine open is (de vaste verkoopdagen en de uitzonderingen), de thuiswedstrijden (uit de gekoppelde
teamagenda's of zelf toegevoegd), de evenementen en feesten, de bardiensten (Kantine-tv > Bardienst), de trainingsavond
en het weer. Behalve de komende weken ook de dagen sinds de laatste telling, zodat je die nog kunt rechtzetten voor de
volgende telling (zie ook het nalopen vóór het tellen, routes/tellen/nalopen.py). De verwachte omzet per dag komt uit het
voorspelmodel en haalt de pagina apart op (zie routes/activiteiten.py), want dat rekent op de server soms enkele seconden."""

from datetime import date, datetime, timedelta

import feesten
import weer
from helpers.omzet import TRAININGSDAG
from helpers.tijd import NACHT_TOT, now_str
from voorspelling.basis import (  # noqa: F401 (eerste_dag_na: voor routes/activiteiten.py)
    dag_is_open,
    eerste_dag_na,
    lees_bevestigd_dicht,
    lees_verkoopdagen,
    lees_wedstrijddagen,
)

DAG_NAMEN = ["maandag", "dinsdag", "woensdag", "donderdag", "vrijdag", "zaterdag", "zondag"]
MAAND_NAMEN = ["januari", "februari", "maart", "april", "mei", "juni", "juli", "augustus", "september", "oktober",
               "november", "december"]
DAGEN_KEUZES = (14, 21, 28)
STANDAARD_DAGEN = 21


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


def bouw_agenda(db, vandaag, dagen=STANDAARD_DAGEN, van=None, tot=None):
    """[{'week', 'van', 'tot', 'dagen': [...]}]: per week de dagen waarop er iets is (de kantine open, een wedstrijd,
    een evenement of een bardienst, of een vaste verkoopdag die dicht is). Een dag zonder iets blijft weg. Standaard
    vanaf vandaag de komende 'dagen' dagen; met van en tot (date) een andere reeks, zoals de dagen sinds de laatste
    telling (die krijgen 'geweest')."""
    van = van or vandaag
    tot = tot or vandaag + timedelta(days=dagen - 1)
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
    wedstrijden = _per_datum(db.execute(
        """SELECT id, datum, tijd, team, omschrijving, afgelast, handmatig FROM wedstrijden
           WHERE thuis = 1 AND datum >= ? AND datum <= ? ORDER BY datum, COALESCE(tijd, ''), team""",
        (van_iso, tot_iso),
    ).fetchall())
    evenementen = _per_datum([
        {"id": r["id"], "datum": r["datum"], "naam": r["naam"], "soort": r["soort"] or "druk", "groep": r["groep"],
         "feest": feesten.is_klaargezet(db, r)}
        for r in db.execute("SELECT * FROM evenementen WHERE datum >= ? AND datum <= ? ORDER BY datum, id", (van_iso, tot_iso))
    ])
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

    weken = []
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
            "training": open_ and dag.weekday() == TRAININGSDAG,
            "weer": {"label": weer.weer_label(w["weercode"]), "icoon": weer.weer_icoon(w["weercode"]),
                     "max_temp": w["max_temp"], "neerslag_kans": w["neerslag_kans"]} if w else None,
        }
        if not (open_ or regel["wedstrijden"] or regel["evenementen"] or regel["bardiensten"] or regel["dicht_op_vaste_dag"]):
            continue
        jaar, week, _ = dag.isocalendar()
        if not weken or weken[-1]["week"] != week:
            maandag = dag - timedelta(days=dag.weekday())
            weken.append({"week": week, "jaar": jaar, "van": maandag, "tot": maandag + timedelta(days=6), "dagen": []})
        weken[-1]["dagen"].append(regel)
    return weken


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
