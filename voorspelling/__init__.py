"""Verkoopvoorspelling voor de kantine: wat gaat er de komende dagen verkocht
worden, welke producten raken op en hoeveel moet er besteld worden.

Hoe het werkt, in het kort
--------------------------
* Elke telling zegt per product hoeveel er verkocht is sinds de vorige keer
  dat dat product geteld werd. Zo'n stuk tijd noemen we hier een "periode"
  (per product, want niet elke telling bevat alle producten). Een telling is
  dus nooit "een week": ze komen op onregelmatige dagen. Daarom rekent dit
  model per dag in plaats van per week.
* Een dag in de kantine loopt van 12.00 uur tot 12.00 uur de volgende dag
  (een zaterdagse wedstrijd valt dan bij zaterdag, ook als er 's avonds nog
  gedronken wordt). Een periode van 3 dagen telt zo precies 3 dagen mee,
  met een telling om 14.00 uur ruim een dag niet-tellend.
* Er wordt niet elke dag verkocht: standaard alleen op woensdag en zaterdag
  (instelbaar, met uitzonderingen per datum, zie lees_verkoopdagen). Op een
  gesloten dag is de verwachte verkoop 0 en telt hij niet mee in de
  blootstelling van een periode.
* Per open dag is de "drukte" 1 + effect(thuiswedstrijd) + effect(training) +
  effect(weer). De drie effecten starten bij een aanname (+30%, +20%,
  +-12%) en worden bijgeleerd uit de eigen tellingen: hoe meer data, hoe
  meer het model de aanname loslaat (Bayesiaans: aanname = voorkennis,
  strafterm in de doelfunctie).
* Een evenement telt naar het aantal mensen, als dat op de agenda staat
  (2.35.0, zie basis.grootte_gewicht): een feest voor 150 mensen weegt
  zwaarder dan een voor 30.
* Per product volgt de verkoop een (over-gespreide) Poisson-verdeling met
  een eigen basissnelheid per dag. Die snelheid is een gewogen gemiddelde
  waarin recente periodes zwaarder tellen (halvering per 6 weken) en
  periodes waarin het product uitverkocht raakte (te lage verkoop) niet
  meetellen.
* Daarnaast is er sinds 2.29.0 een eenvoudiger manier: een bedrag per soort
  dag, dat na elke telling meeschuift (voorspelling/dagbedrag.py). Welke
  manier gebruikt wordt, beslist de terugtoets (zie _kies_berekening).
* Voor de komende dagen geeft dat per product een verwachte verkoop, een
  bandbreedte, de kans dat de voorraad niet toereikend is en een advies voor
  de bestelhoeveelheid. De nauwkeurigheid wordt gecontroleerd door het
  model steeds op het verleden los te laten (terugtoetsing).

Alles is gewoon Python (geen numpy), zodat het op de hosting zonder extra
pakketten draait.
"""

# De code staat in vier delen: voorspelling/basis.py (aannames en kalender), voorspelling/model.py (leren uit de
# tellingen en kansrekening), voorspelling/dagbedrag.py (de manier met een bedrag per soort dag) en dit bestand (de
# prognose, de omzet per dag en week en het bewaren van uitkomsten). Alles blijft bereikbaar als voorspelling.<naam>,
# zoals voorheen.

import contextlib
import functools
import hashlib
import math
import os
import pickle
import sqlite3
import tempfile
import threading
from datetime import date, datetime, time, timedelta
from pathlib import Path
from statistics import NormalDist

from helpers import TRAININGSDAG, bestel_suggesties, omzet_per_eenheid

from voorspelling import dagbedrag as dagbedragen
from voorspelling.basis import (  # noqa: F401
    aanname,
    BEREKENING_NAMEN,
    BEREKENINGEN,
    dag_drukte,
    SOORT_PREFIX,
    soort_sleutel,
    lees_wedstrijddagen,
    blootstelling,
    GROEP_PREFIX,
    GROOTTE_GRENZEN,
    TEAM_PREFIX,
    groep_sleutel,
    team_sleutel,
    grenzen,
    onzekerheid,
    DAG_BEGIN_UUR,
    dag_is_open,
    _dag_venster,
    DEKKING_SERVICENIVEAU,
    eerste_dag_na,
    drukte,
    EFFECT_NAMEN,
    GRENZEN,
    HALVERING_WEKEN,
    lees_bevestigd_dicht,
    gewone_groottes,
    lees_evenementen,
    lees_kalender,
    lees_verkoopdagen,
    _LEGE_DAG,
    MAX_WEKEN_GESCHIEDENIS,
    MIN_RIJEN_PER_PRODUCT,
    MODEL_MAX_PRODUCTEN,
    MODEL_ONZEKERHEID_DAG,
    ONZEKERHEID,
    PRIOR,
    TERUGTOETS_START,
    VERKOOPDAGEN_STANDAARD,
    wedstrijd_gewicht,
    _WEEKDAG,
    _WEEKDAG_KORT,
    weer_score,
)
from voorspelling.model import (  # noqa: F401
    _cdf_stappen,
    _doelfunctie,
    _gewicht,
    _halve_afwijking,
    kans_meer_dan,
    kwantiel,
    _leer_effecten,
    lees_rijen,
    _nb_parameters,
    _parse,
    pas_model_aan,
    _schat_overspreiding,
    _snelheden,
    START_OVERSPREIDING,
    terugtoetsen,
    toets_tellingen,
    vat_toets_samen,
    _voeg_blootstelling_toe,
    _voorbewerk,
)


# ---------------------------------------------------------------------------
# De prognose zelf
# ---------------------------------------------------------------------------


def _status(waarnemingen_dagen, drempels=(3, 8)):
    if waarnemingen_dagen < drempels[0]:
        return "aanname"
    if waarnemingen_dagen < drempels[1]:
        return "deels"
    return "geleerd"


def _waargenomen_dagen(rijen, kalender, soort):
    """Op hoeveel verschillende dagen kon het model dit effect waarnemen?"""
    dagen = set()
    for r in rijen:
        dag = (r["start"] - timedelta(hours=DAG_BEGIN_UUR)).date()
        while _dag_venster(dag)[0] < r["einde"]:
            k = kalender.get(dag)
            if k and k.get("open", True):
                if (soort == "wedstrijd" and k["wedstrijden"]) or (soort == "training" and k["training"]) or (
                    soort == "weer" and k["weer"] not in (None, 0.0)
                ) or (soort == "evenement" and k.get("evenementen")) or (soort == "rustig" and k.get("rustig")) or (
                    soort in k.get("groepen", ()) or soort in k.get("teams", ())
                ):
                    dagen.add(dag)
            dag += timedelta(days=1)
    return len(dagen)


def _gemeenschappelijke_schommeling(rijen, effecten, snelheid):
    """Hoe ver de totale omzet van een telling gemiddeld van de verwachting
    zit, als fractie. Dat is de schommeling die alle producten tegelijk raakt
    (een stille of een drukke week) en die je niet per product kunt wegmiddelen.
    Staat tussen 0,10 en 0,70; zonder genoeg tellingen 0,30."""
    per_telling = {}
    for r in rijen:
        mu = snelheid.get(r["pid"], 0.0) * drukte(r["b"], effecten, r.get("soort")) * r["prijs"]
        groep = per_telling.setdefault(r["tid"], [0.0, 0.0, 0, 0.0])
        groep[0] += r["V"] * r["prijs"]
        groep[1] += mu
        groep[2] += 1
        groep[3] = max(groep[3], r["w"])
    afwijkingen = [
        (((waar - verwacht) / verwacht) ** 2, w)
        for waar, verwacht, n, w in per_telling.values()
        if n >= 5 and verwacht > 1e-9
    ]
    if len(afwijkingen) < 3:
        return 0.30
    gemiddeld = sum(a * w for a, w in afwijkingen) / sum(w for _, w in afwijkingen)
    return min(0.70, max(0.10, math.sqrt(gemiddeld) * 1.15))


def _groep_namen(db):
    """{groep_sleutel: naam zoals ingevuld} voor de uitleg op de prognosepagina ('groep:uc' -> 'UC')."""
    try:
        return {groep_sleutel(r["groep"]): r["groep"] for r in db.execute(
            "SELECT DISTINCT groep FROM evenementen WHERE groep IS NOT NULL AND groep != ''"
        ).fetchall()}
    except sqlite3.OperationalError:
        return {}


def _team_namen(db):
    """{team_sleutel: teamnaam} voor de uitleg op de prognosepagina ('team:blauw geel'15 2' -> 'Blauw Geel'15 2')."""
    return {team_sleutel(r[0]): r[0] for r in db.execute(
        "SELECT DISTINCT team FROM wedstrijden WHERE team IS NOT NULL AND team != ''"
    ).fetchall()}


def _prognose_fit(db, nu):
    """Het zware deel van de prognose: alles wat alleen van de telgeschiedenis, de kalender (wedstrijden,
    training, verkoopdagen) en het weer afhangt -- het model aanpassen en terugtoetsen. Hangt niet af van de
    voorspelperiode (7 of 14 dagen, of de bestelperiode van een leverancier) en ook niet van de voorraad of de
    bestellingen: het wordt één keer per kantinedag gerekend voor alle periodes samen, en opnieuw zodra de
    geschiedenis verandert (een telling, een wedstrijd, het weer; zie historie_vingerafdruk). Het tijdstip telt
    daarbinnen niet: alle gewichten (zie model._gewicht) schuiven even hard mee, dus hun verhouding blijft gelijk."""
    rijen, tellingen = lees_rijen(db, nu)
    if not rijen:
        return {
            "beschikbaar": False,
            "reden": "Er zijn minstens twee tellingen nodig om te kunnen voorspellen "
            f"(nu {len(tellingen)}). Na de volgende telling verschijnt de prognose.",
        }

    kalender = lees_kalender(db, min(r["start"] for r in rijen).date() - timedelta(days=2), nu.date() + timedelta(days=2))
    _voeg_blootstelling_toe(rijen, kalender, nu)
    # Welke berekening (2.28.0): de eenvoudigste die in de terugtoets het best scoort, zie _kies_berekening.
    keuze = _kies_berekening(rijen, nu, _toets_map(db))
    berekening = keuze["gekozen"]
    _LAATSTE_KEUZE[_db_pad(db)] = berekening
    effecten, overspreiding, informatie = pas_model_aan(rijen, **BEREKENINGEN[berekening])
    snelheid = _snelheden(rijen, effecten)
    sigma_gemeenschappelijk = _gemeenschappelijke_schommeling(rijen, effecten, snelheid)

    rijen_per_product = {}
    for r in rijen:
        rijen_per_product.setdefault(r["pid"], []).append(r)
    gewicht_som = _gewicht_som(rijen_per_product)
    gewicht_blootstelling = _gewicht_blootstelling(rijen_per_product, effecten)

    effect_lijst = []
    per_soort_dag = "dagen" in effecten  # de manier met een bedrag per soort dag: geen effecten, maar bedragen
    groepen = sorted(n for n in effecten if n.startswith(GROEP_PREFIX))
    teams = sorted(n for n in effecten if n.startswith(TEAM_PREFIX))
    groep_namen = _groep_namen(db)
    team_namen = _team_namen(db)

    def effect_naam(sleutel):
        if sleutel in EFFECT_NAMEN:
            return EFFECT_NAMEN[sleutel]
        if sleutel.startswith(TEAM_PREFIX):
            return f"Thuiswedstrijd van {team_namen.get(sleutel, sleutel[len(TEAM_PREFIX):])} (bovenop een thuiswedstrijd)"
        return f"{groep_namen.get(sleutel, sleutel[len(GROEP_PREFIX):])} (bovenop de soort)"

    for sleutel in () if per_soort_dag else ("wedstrijd", "training", "weer", "evenement", "rustig", *groepen, *teams):
        waargenomen = _waargenomen_dagen(rijen, kalender, sleutel)
        effect_lijst.append(
            {
                "sleutel": sleutel,
                "naam": effect_naam(sleutel),
                "waarde": effecten[sleutel],
                "aanname": aanname(sleutel),
                "waargenomen_dagen": waargenomen,
                "status": _status(waargenomen) if informatie[sleutel] > 0.3 else "aanname",
            }
        )
    eerste = min(r["start"] for r in rijen)
    nauwkeurigheid = keuze["uitslag"][berekening]  # dezelfde terugtoets, met de gekozen berekening
    weken_data = (nu - eerste).total_seconds() / (7 * 86400)
    if len(tellingen) < 15 or weken_data < 8 or nauwkeurigheid is None:
        betrouwbaarheid = "laag"
    elif nauwkeurigheid["mape_model"] < 0.25:
        betrouwbaarheid = "goed"
    elif nauwkeurigheid["mape_model"] < 0.45:
        betrouwbaarheid = "redelijk"
    else:
        betrouwbaarheid = "laag"
    soorten = {pid: lijst[-1].get("soort") or "" for pid, lijst in rijen_per_product.items()}
    return {
        "beschikbaar": True,
        "effecten": effecten,
        "overspreiding": overspreiding,
        "snelheid": snelheid,
        "soorten": soorten,  # product -> soort (de categorie), voor het patroon per soort
        "sigma_gemeenschappelijk": sigma_gemeenschappelijk,
        "rijen_per_product": rijen_per_product,
        "gewicht_som": gewicht_som,
        "gewicht_blootstelling": gewicht_blootstelling,
        "model": {
            "berekening": berekening,
            "berekening_naam": BEREKENING_NAMEN[berekening],
            "vergelijking": {
                naam: {"naam": BEREKENING_NAMEN[naam], "fout_product": u["fout_product"], "mape_model": u["mape_model"],
                       "aantal": u["aantal"], "per_telling": keuze["per_telling"].get(naam, {})}
                for naam, u in keuze["uitslag"].items() if u
            },
            "dagwaarde": _dagwaarde(effecten, snelheid, rijen_per_product, soorten),
            "effecten": effect_lijst,
            "dagbedragen": [dict(d, status=_status(d["gezien"])) for d in dagbedragen.uitleg(effecten)] if per_soort_dag else [],
            "groottes": gewone_groottes(db),  # hoeveel mensen er op een gewoon evenement zijn, voor de uitleg
            "overspreiding": overspreiding,
            "sigma_gemeenschappelijk": sigma_gemeenschappelijk,
            "aantal_tellingen": len(tellingen),
            "aantal_producten_in_model": len(snelheid),
            "eerste_datum": eerste,
            "weken_data": weken_data,
            "nauwkeurigheid": nauwkeurigheid,
            "betrouwbaarheid": betrouwbaarheid,
        },
    }


def _prognose_model(db, dagen, nu):
    """Het model (_prognose_fit, per kantinedag bewaard) plus het voorspelvenster van 'dagen' dagen vanaf 'nu': de
    blootstelling erin en de drukte per dag voor het overzicht. Dat laatste is licht, dus elke periode kost na de
    eerste keer van de dag bijna niets."""
    fit = _bewaard(db, "prognose-fit", nu, (), lambda: _prognose_fit(db, nu), model_vingerafdruk, tijdvak="altijd")
    if not fit["beschikbaar"]:
        return dict(fit, dagen=dagen)
    effecten = fit["effecten"]
    eind = nu + timedelta(days=dagen)
    kalender = lees_kalender(db, (nu - timedelta(days=1)).date(), eind.date() + timedelta(days=2))

    # --- blootstelling in het voorspelvenster, ook per dag voor het overzicht
    venster = blootstelling(nu, eind, kalender)
    E_h = drukte(venster, effecten)
    soorten = sorted(set(fit.get("soorten", {}).values()))
    E_h_soort = {soort: drukte(venster, effecten, soort) for soort in soorten}  # het patroon per soort (2.28.0)
    dagen_overzicht = []
    dag = (nu - timedelta(hours=DAG_BEGIN_UUR)).date()
    while _dag_venster(dag)[0] < eind:
        d_begin, d_eind = _dag_venster(dag)
        deel = (min(eind, d_eind) - max(nu, d_begin)).total_seconds() / 86400
        if deel > 0.05:
            kenmerken = kalender.get(dag) or _LEGE_DAG
            open_ = kenmerken.get("open", True)
            m = dag_drukte(kenmerken, effecten)  # 0 als de kantine dicht is
            dagen_overzicht.append(
                {
                    "open": open_,
                    "datum": dag,
                    "weekdag": _WEEKDAG[dag.weekday()],
                    "weekdag_kort": _WEEKDAG_KORT[dag.weekday()],
                    "deel": min(1.0, deel),
                    "wedstrijden": kenmerken["wedstrijden"],
                    "evenementen": kenmerken.get("evenementen", 0),
                    "rustig": kenmerken.get("rustig", False),
                    "personen": kenmerken.get("personen", 0),
                    "groepen": kenmerken.get("groepen", ()),
                    "teams": kenmerken.get("teams", ()),
                    "training": kenmerken["training"],
                    "weer_score": kenmerken["weer"],
                    "drukte": m,
                    "drukte_soort": {soort: dag_drukte(kenmerken, effecten, soort) for soort in soorten},
                    "weekend": dag.weekday() >= 5,
                }
            )
        dag += timedelta(days=1)

    return dict(fit, dagen_overzicht=dagen_overzicht, E_h=E_h, E_h_soort=E_h_soort)


def _maak_prognose(db, dagen=7, nu=None, serviceniveau=DEKKING_SERVICENIVEAU):
    """De complete prognose voor de komende 'dagen' dagen vanaf 'nu'. Zie de
    moduledocstring voor hoe het werkt. Geeft {"beschikbaar": False, ...} als er
    nog te weinig tellingen zijn."""
    nu = nu or datetime.now()
    dagen = max(1, min(int(dagen), 28))
    m = _prognose_model(db, dagen, nu)
    if not m["beschikbaar"]:
        return dict(m)
    E_h, overspreiding, snelheid = m["E_h"], m["overspreiding"], m["snelheid"]
    soorten, E_h_soort = m.get("soorten", {}), m.get("E_h_soort", {})
    sigma_gemeenschappelijk = m["sigma_gemeenschappelijk"]
    rijen_per_product, gewicht_som, gewicht_blootstelling = m["rijen_per_product"], m["gewicht_som"], m["gewicht_blootstelling"]
    dagen_overzicht = [dict(d) for d in m["dagen_overzicht"]]  # de omzet per dag hieronder is van deze aanroep

    # --- per product
    producten = {p["id"]: p for p in db.execute("SELECT * FROM producten WHERE actief = 1").fetchall()}
    op_bestellijst = {p["id"] for p in bestel_suggesties(db)}
    onderweg = {
        r["product_id"]: r["aantal"]
        for r in db.execute(
            """SELECT br.product_id, SUM(br.aantal_besteld) AS aantal FROM bestelregels br
               JOIN bestellingen b ON b.id = br.bestelling_id
               WHERE b.status = 'besteld' GROUP BY br.product_id"""
        ).fetchall()
    }
    # Wat er nu waarschijnlijk ligt (2.21.0): de voorraad in de app is de stand van de laatste telling, met wat er sindsdien
    # is geboekt. Wat er sinds die telling verkocht is, weet de app pas bij de volgende; het model schat het.
    try:
        sinds_telling = verwachte_verkoop_sinds_telling(db, nu)
    except Exception as fout:  # zonder schatting gewoon de voorraad in de app
        print(f"[voorspelling] verkoop sinds de telling mislukt: {fout}")
        sinds_telling = {}
    uitkomst, omzet_gem, omzet_toeval = [], 0.0, 0.0
    gewone_dag_soort = {}  # per soort de omzet op een gewone dag (drukte 1), voor de omzet per dag hieronder
    for pid, snel in snelheid.items():
        product = producten.get(pid)
        if product is None or snel <= 0:
            continue
        soort = soorten.get(pid, "")
        mu = snel * E_h_soort.get(soort, E_h)
        # Onzekerheid: gewone toevalsspreiding (Poisson) + de extra schommeling
        # tussen periodes (overspreiding) + onzekerheid over de snelheid zelf.
        rel_snelheid_var = 1.0 / max(snel * gewicht_blootstelling[pid], 1e-9) + overspreiding / max(gewicht_som[pid], 1.0)
        var = mu + (mu ** 2) * (overspreiding + rel_snelheid_var + 0.03 ** 2)
        in_app = max(0, product["voorraad"])
        verkocht_sinds = sinds_telling.get(pid, {}).get("verwacht", 0.0)
        voorraad = max(0, round(in_app - verkocht_sinds))
        aanwezig = voorraad + onderweg.get(pid, 0)  # wat er waarschijnlijk ligt, plus wat al besteld is
        kans = kans_meer_dan(mu, var, aanwezig)
        status = "urgent" if kans >= 0.5 else "let_op" if kans >= 0.2 else "ok"
        q90 = kwantiel(mu, var, serviceniveau)
        q10 = kwantiel(mu, var, 0.1)
        # Het besteladvies zelf rekent bestelvoorstel.advies uit (met het minimum, de bestelperiode van de leverancier
        # en een eigen bijstelling): hier alleen de verwachting en de kansen.
        per_dag = mu / dagen if dagen else 0
        opbrengst = omzet_per_eenheid(product)  # een fust, of een fles die per glas gaat: de glazen maal de prijs per glas
        omzet_gem += mu * opbrengst
        gewone_dag_soort[soort] = gewone_dag_soort.get(soort, 0.0) + snel * opbrengst
        omzet_toeval += (opbrengst ** 2) * mu
        aantal_waarnemingen = len(rijen_per_product[pid])
        uitkomst.append(
            {
                "product": product,
                "voorraad": voorraad,  # wat er nu waarschijnlijk ligt
                "voorraad_app": in_app,  # de stand van de laatste telling, met de boekingen erna
                "verwacht": mu,
                "laag": q10,
                "hoog": q90,
                "kans_tekort": kans,
                "dekking_dagen": (voorraad / per_dag) if per_dag > 1e-9 else None,
                "status": status,
                "nu_op": voorraad == 0,
                "al_op_bestellijst": pid in op_bestellijst,
                "onderweg": onderweg.get(pid, 0),
                "waarnemingen": aantal_waarnemingen,
                "weinig_data": aantal_waarnemingen < 3,
                "per_dag": per_dag,
                "snelheid": snel,  # verwachte verkoop op een gewone open dag (drukte 1)
            }
        )
    volgorde = {"urgent": 0, "let_op": 1, "ok": 2}
    uitkomst.sort(key=lambda x: (volgorde[x["status"]], -x["kans_tekort"], x["product"]["categorie"], x["product"]["naam"]))

    # Totale omzet: toeval per product + de schommeling die alle producten
    # tegelijk raakt (een stille of drukke week), die uit de eigen tellingen komt.
    relatief = math.sqrt((omzet_toeval / omzet_gem ** 2 if omzet_gem > 0 else 0.0) + sigma_gemeenschappelijk ** 2)
    sigma_ln = math.sqrt(math.log(1 + relatief ** 2))  # log-normaal: nooit onder nul
    totaal = {
        "omzet": omzet_gem,
        "laag": omzet_gem * math.exp(-1.2816 * sigma_ln),
        "hoog": omzet_gem * math.exp(1.2816 * sigma_ln),
        "gewone_dag": sum(gewone_dag_soort.values()),
    }
    for d in dagen_overzicht:
        # Per soort de eigen drukte van die dag (2.28.0): op een woensdag telt het bier mee, de Bozu bijna niet.
        per_soort = d.get("drukte_soort") or {}
        d["omzet"] = sum(waarde * per_soort.get(soort, d["drukte"]) for soort, waarde in gewone_dag_soort.items()) * d["deel"]
    drukste = max(dagen_overzicht, key=lambda d: d["omzet"], default=None)

    return {
        "beschikbaar": True,
        "nu": nu,
        "dagen": dagen,
        "dagen_overzicht": dagen_overzicht,
        "drukste_dag": drukste,
        "totaal": totaal,
        "producten": uitkomst,
        "samenvatting": {
            "urgent": sum(1 for p in uitkomst if p["status"] == "urgent"),
            "let_op": sum(1 for p in uitkomst if p["status"] == "let_op"),
            "producten": len(uitkomst),
        },
        "model": m["model"],
    }




def wedstrijden_op_gesloten_dagen(db, nu=None, weken_terug=8, dagen_vooruit=21):
    """Thuiswedstrijden op een dag waarop standaard niet verkocht wordt en waar nog
    niets over is vastgelegd: [{"datum", "weekdag", "wedstrijden": [omschrijving],
    "toekomst"}]. De pagina vraagt dan of er die dag toch verkocht wordt, want een
    wedstrijd op bijvoorbeeld zondag levert meestal wel omzet op."""
    nu = nu or datetime.now()
    weekdagen, uitzonderingen = lees_verkoopdagen(db)
    weekdagen = weekdagen | lees_wedstrijddagen(db)  # daar is een thuiswedstrijd vanzelf een verkoopdag
    van = nu.date() - timedelta(weeks=weken_terug)
    tot = nu.date() + timedelta(days=dagen_vooruit)
    per_datum = {}
    for r in db.execute(
        "SELECT datum, omschrijving FROM wedstrijden WHERE thuis = 1 AND afgelast = 0 AND datum >= ? AND datum <= ? ORDER BY datum, id",
        (van.isoformat(), tot.isoformat()),
    ).fetchall():
        per_datum.setdefault(r["datum"], []).append(r["omschrijving"] or "Thuiswedstrijd")
    uitkomst = []
    for iso, lijst in sorted(per_datum.items()):
        dag = date.fromisoformat(iso)
        if iso in uitzonderingen or dag.weekday() in weekdagen:
            continue
        uitkomst.append(
            {"datum": dag, "weekdag": _WEEKDAG[dag.weekday()], "wedstrijden": lijst, "toekomst": dag >= nu.date()}
        )
    return uitkomst


# ---------------------------------------------------------------------------
# Wat zou er nu in het schap moeten staan? (voor de looplijst)
# ---------------------------------------------------------------------------

MIN_WAARNEMINGEN_VERWACHTING = 3  # eerder zegt het model te weinig over één product
_VERWACHT_CACHE = {}  # (database, telling, kwartier) -> uitkomst; de looplijst vraagt dit bij elk product
_VERWACHT_CACHE_MAX = 4


def _licht_model(db, nu):
    """Van _prognose_fit alleen wat verwachte_verkoop_sinds_telling nodig heeft (zonder het terugtoetsen)."""
    rijen, _ = lees_rijen(db, nu)
    if not rijen:
        return {"beschikbaar": False}
    kalender = lees_kalender(db, min(r["start"] for r in rijen).date() - timedelta(days=2), nu.date() + timedelta(days=2))
    _voeg_blootstelling_toe(rijen, kalender, nu)
    effecten, overspreiding, _informatie = pas_model_aan(rijen, **BEREKENINGEN[_LAATSTE_KEUZE.get(_db_pad(db), "gewoon")])
    rijen_per_product = {}
    for r in rijen:
        rijen_per_product.setdefault(r["pid"], []).append(r)
    return {
        "beschikbaar": True,
        "effecten": effecten,
        "overspreiding": overspreiding,
        "snelheid": _snelheden(rijen, effecten),
        "soorten": {pid: lijst[-1].get("soort") or "" for pid, lijst in rijen_per_product.items()},
        "rijen_per_product": rijen_per_product,
        "gewicht_som": _gewicht_som(rijen_per_product),
        "gewicht_blootstelling": _gewicht_blootstelling(rijen_per_product, effecten),
    }


def _gewicht_som(rijen_per_product):
    return {
        pid: sum(r["w"] for r in lijst if not r["afgekapt"]) or sum(r["w"] for r in lijst)
        for pid, lijst in rijen_per_product.items()
    }


def _gewicht_blootstelling(rijen_per_product, effecten):
    return {
        pid: sum(r["w"] * drukte(r["b"], effecten, r.get("soort")) for r in lijst if not r["afgekapt"]) or
        sum(r["w"] * drukte(r["b"], effecten, r.get("soort")) for r in lijst)
        for pid, lijst in rijen_per_product.items()
    }


def verwacht_tussen(db, van, tot, nu=None):
    """De verwachte verkoop per product in een willekeurig venster (bijvoorbeeld de eerste weken na de winterstop):
    {product_id: {"verwacht", "laag", "hoog"}}, met dezelfde snelheden en marges als de prognose. Leeg zonder voorspelling
    of als er in het venster niets open is. Rekent het model zo nodig uit, dus alleen voor iets dat na het laden komt."""
    nu = nu or datetime.now()
    fit = _bewaard(db, "prognose-fit", nu, (), lambda: _prognose_fit(db, nu), model_vingerafdruk, tijdvak="altijd")
    if not fit["beschikbaar"] or tot <= van:
        return {}
    kalender = lees_kalender(db, van.date() - timedelta(days=1), tot.date() + timedelta(days=1))
    venster = blootstelling(van, tot, kalender)
    soorten = fit.get("soorten", {})
    uit = {}
    for pid, snel in fit["snelheid"].items():
        mu = snel * drukte(venster, fit["effecten"], soorten.get(pid))
        if mu <= 0:
            continue
        rel = 1.0 / max(snel * fit["gewicht_blootstelling"][pid], 1e-9) + fit["overspreiding"] / max(fit["gewicht_som"][pid], 1.0)
        var = mu + (mu ** 2) * (fit["overspreiding"] + rel + 0.03 ** 2)
        uit[pid] = {"verwacht": mu, "laag": kwantiel(mu, var, 0.1), "hoog": kwantiel(mu, var, DEKKING_SERVICENIVEAU)}
    return uit


def evenement_deel(db, dag, nu=None):
    """Welk deel van de verkoop op deze dag (date) bij de evenementen hoort, en niet bij een wedstrijd of een training die er
    ook was: {soort product: 0 tot 1}, met None voor alles samen. Leeg zonder voorspelling of zonder evenement."""
    nu = nu or datetime.now()
    fit = _bewaard(db, "prognose-fit", nu, (), lambda: _prognose_fit(db, nu), model_vingerafdruk, tijdvak="altijd")
    kenmerken = lees_kalender(db, dag, dag)[dag]
    if not fit["beschikbaar"] or not (kenmerken["evenementen"] or kenmerken["rustig"]):
        return {}
    zonder = dict(kenmerken, evenementen=0, rustig=False, groepen=(), open=not kenmerken["alleen_evenement"])
    uit = {}
    for soort in (None, *set(fit["soorten"].values())):
        samen = dag_drukte(kenmerken, fit["effecten"], soort)
        uit[soort] = min(1.0, max(0.0, 1.0 - dag_drukte(zonder, fit["effecten"], soort) / samen)) if samen > 1e-9 else 1.0
    return uit


WEKEN_TERUG_ZOEKEN = 45  # zo ver terug zoekt per_week naar weken dat de kantine open was (een zomer- en een winterstop)


def per_week(db, weken, nu=None, alleen_bewaard=False):
    """Wat er van elk product in een gewone en in een drukke week verkocht wordt, voor de minimumvoorraad (minimums.py):
    {"weken": over hoeveel weken het gaat, "producten": {product_id: {"gewoon", "druk", "waarnemingen"}}}, of None zonder
    voorspelling. Het kijkt naar de laatste 'weken' weken dat de kantine open was: "gewoon" is wat er in de middelste week
    naar verwachting uitgaat, "druk" wat in een van de drukste weken (het 90%-punt) negen van de tien keer genoeg is. Met
    de snelheden en marges van de prognose, dus een week waarin iets uitverkocht was telt niet als 'weinig verkocht'. Een
    week met een druk evenement telt niet mee: wat een feest extra nodig heeft, bestel je apart (feesten.bestelplan), en
    anders wordt het minimum zo hoog als een feestweek.
    alleen_bewaard: None als het model nog niet klaarstaat, voor een pagina die er niet op mag wachten."""
    nu = nu or datetime.now()
    if alleen_bewaard:
        fit = _bewaard_model(db, nu)
    else:
        fit = _bewaard(db, "prognose-fit", nu, (), lambda: _prognose_fit(db, nu), model_vingerafdruk, tijdvak="altijd")
    if fit is None or not fit["beschikbaar"]:
        return None
    effecten, soorten = fit["effecten"], fit.get("soorten", {})
    maandag = nu.date() - timedelta(days=nu.date().weekday())  # de lopende week telt nog niet mee
    eerste = maandag - timedelta(weeks=WEKEN_TERUG_ZOEKEN)
    sinds = fit["model"]["eerste_datum"].date() - timedelta(days=6)  # van eerder is er geen telling
    kalender = lees_kalender(db, eerste, maandag)

    def drukte_van(week, soort=None):
        return sum(dag_drukte(kalender[week + timedelta(days=i)], effecten, soort) for i in range(7))

    def met_feest(week):
        return any(kalender[week + timedelta(days=i)]["evenementen"] for i in range(7))

    alle = [eerste + timedelta(weeks=i) for i in range(WEKEN_TERUG_ZOEKEN)]
    open_weken = [week for week in alle if week >= sinds and drukte_van(week) > 0 and not met_feest(week)][-weken:]
    if not open_weken:
        return None
    gewoon, druk = {}, {}
    for soort in set(soorten.values()):
        per = sorted(drukte_van(week, soort) for week in open_weken)
        gewoon[soort], druk[soort] = per[len(per) // 2], per[math.ceil(0.9 * len(per)) - 1]
    producten = {}
    for pid, snel in fit["snelheid"].items():
        soort = soorten.get(pid) or ""
        mu = snel * druk.get(soort, 0.0)
        if mu <= 0:
            continue
        rel = 1.0 / max(snel * fit["gewicht_blootstelling"][pid], 1e-9) + fit["overspreiding"] / max(fit["gewicht_som"][pid], 1.0)
        var = mu + (mu ** 2) * (fit["overspreiding"] + rel + 0.03 ** 2)
        producten[pid] = {
            "gewoon": snel * gewoon[soort],
            "druk": kwantiel(mu, var, DEKKING_SERVICENIVEAU),
            "waarnemingen": len(fit["rijen_per_product"][pid]),
        }
    return {"weken": len(open_weken), "producten": producten}


def verwachte_verkoop_sinds_telling(db, nu=None, alleen_bewaard=False):
    """Per product: hoeveel er volgens het model verkocht is sinds de laatste
    telling van dat product, met een ruime marge. De geregistreerde voorraad
    is namelijk de stand van de laatste telling plus wat er sindsdien is
    ingeboekt; de verkoop ertussen weet de app pas bij de volgende telling.
    Daarmee kan de looplijst tonen wat er ongeveer in het schap hoort te staan
    en een telling die daar ver naast zit laten controleren.

    Geeft {product_id: {"verwacht", "laag", "hoog", "ruim_laag", "ruim_hoog",
    "sinds", "waarnemingen"}}; leeg zolang er te weinig tellingen zijn. Het
    resultaat wordt kort bewaard (de looplijst vraagt het voor elk product opnieuw).
    alleen_bewaard: alleen als het model al klaarstaat, anders {} (Bestellijst nalopen, zie bestellen.verwachte_stand)."""
    nu = nu or datetime.now()
    laatste = db.execute(
        "SELECT COUNT(*) AS n, COALESCE(MAX(id), 0) AS laatste FROM tellingen"
    ).fetchone()
    sleutel = (db.execute("PRAGMA database_list").fetchone()[2], laatste["n"], laatste["laatste"], int(nu.timestamp() // 900))
    if sleutel in _VERWACHT_CACHE:
        return _VERWACHT_CACHE[sleutel]

    uitkomst = {}
    # Liefst het bewaarde model van de prognose. Is dat er (nog) niet, dan alleen het lichte deel ervan zelf rekenen: het
    # hele model (met het terugtoetsen) duurt op de server soms een minuut, en daar mag de looplijst niet op wachten.
    fit = _bewaard_model(db, nu)
    if fit is None and alleen_bewaard and CACHE_AAN:
        return {}
    if fit is None:
        with _los(db):
            fit = _licht_model(db, nu)
    if fit["beschikbaar"]:
        effecten, overspreiding = fit["effecten"], fit["overspreiding"]
        rijen_per_product = fit["rijen_per_product"]
        laatste_telling = {
            r["product_id"]: _parse(r["laatste"])
            for r in db.execute(
                """SELECT tr.product_id, MAX(t.datum) AS laatste
                   FROM telling_regels tr JOIN tellingen t ON t.id = tr.telling_id
                   GROUP BY tr.product_id"""
            ).fetchall()
        }
        begin = min((d for d in laatste_telling.values() if d is not None), default=nu)
        kalender = lees_kalender(db, begin.date() - timedelta(days=2), nu.date() + timedelta(days=2))
        for pid, snel in fit["snelheid"].items():
            sinds = laatste_telling.get(pid)
            lijst = rijen_per_product[pid]
            if snel <= 0 or sinds is None or sinds >= nu or len(lijst) < MIN_WAARNEMINGEN_VERWACHTING:
                continue
            gewicht_som, gewicht_blootstelling = fit["gewicht_som"][pid], fit["gewicht_blootstelling"][pid]
            mu = snel * drukte(blootstelling(sinds, nu, kalender), effecten, fit.get("soorten", {}).get(pid))
            rel_snelheid_var = 1.0 / max(snel * gewicht_blootstelling, 1e-9) + overspreiding / max(gewicht_som, 1.0)
            var = mu + (mu ** 2) * (overspreiding + rel_snelheid_var + 0.03 ** 2)
            uitkomst[pid] = {
                "verwacht": mu,
                "laag": kwantiel(mu, var, 0.1),
                "hoog": kwantiel(mu, var, 0.9),
                "ruim_laag": kwantiel(mu, var, 0.02),
                "ruim_hoog": kwantiel(mu, var, 0.98),
                "sinds": sinds,
                "waarnemingen": len(lijst),
            }
    if len(_VERWACHT_CACHE) >= _VERWACHT_CACHE_MAX:
        _VERWACHT_CACHE.clear()
    _VERWACHT_CACHE[sleutel] = uitkomst
    return uitkomst


def verwachte_voorraad(verwachting, voorraad):
    """Wat er ongeveer in het schap hoort te staan: {"verwacht", "laag", "hoog"}
    (aantallen, nooit onder 0), of None zonder bruikbare verwachting."""
    if not verwachting:
        return None
    return {
        "verwacht": max(0, round(voorraad - verwachting["verwacht"])),
        "laag": max(0, voorraad - verwachting["hoog"]),
        "hoog": max(0, voorraad - verwachting["laag"]),
    }


def telling_ver_van_verwachting(verwachting, voorraad, geteld):
    """'minder' of 'meer' als het getelde aantal ruim buiten de verwachting
    valt (ruimer dan de gewone marge, en alleen bij een merkbaar verschil),
    anders None. 'minder' kan een telfout zijn, of verlies; 'meer' wijst vaak op
    een levering die nog niet is ingeboekt."""
    if not verwachting:
        return None
    verwacht = verwachting["verwacht"]
    slack = max(2, 0.25 * verwacht)
    if geteld < voorraad - verwachting["ruim_hoog"] - slack:
        return "minder"
    if geteld > voorraad - verwachting["ruim_laag"] + slack:
        return "meer"
    return None


# ---------------------------------------------------------------------------
# Omzet per week, ook als je niet elke week op dezelfde dag telt
# ---------------------------------------------------------------------------


def _dagdrukte(dag, kalender, effecten, soort=None):
    kenmerken = kalender.get(dag) or {
        "wedstrijden": 0, "training": dag.weekday() == TRAININGSDAG, "weer": None, "open": True, "weekend": dag.weekday() >= 5,
    }
    return dag_drukte(kenmerken, effecten, soort)  # 0 als de kantine dicht is


def _verdeling(db, nu=None):
    """Verdeelt de verkoop van elke periode tussen twee tellingen over de dagen
    waarin die verkocht is, waarbij een drukke dag (thuiswedstrijd, training,
    mooi weer) zwaarder weegt dan een gewone. Zo is de verkoop van een telling
    van vrijdag tot woensdag netjes over dat weekend en de dagen erna verdeeld,
    ongeacht op welke dagen je telt. Binnen een periode is dat een schatting,
    maar de som klopt altijd met de tellingen.

    Geeft {"omzet": {datum: euro}, "producten": {datum: {product_id: [aantal,
    euro]}}, "drukte": {datum: factor}, "eerste": datetime, "laatste": datetime}
    (eerste/laatste = de eerste en laatste telling; drukte = hoeveel drukker dan
    een gewone dag het model die dag verwachtte: wedstrijd, training, weer;
    0 = gesloten), of None als er nog geen telling is."""
    nu = nu or datetime.now()
    rijen, tellingen = lees_rijen(db, nu, weken=520, eerste_meenemen=True)
    if not tellingen:
        return None
    eerste, laatste = _parse(tellingen[0]["datum"]), _parse(tellingen[-1]["datum"])
    uitkomst = {"omzet": {}, "producten": {}, "drukte": {}, "eerste": eerste, "laatste": laatste}
    if not rijen:
        return uitkomst
    kalender = lees_kalender(
        db, min(r["start"] for r in rijen).date() - timedelta(days=2), laatste.date() + timedelta(days=2)
    )
    # De effecten komen uit de recente tellingen (zoals de prognose); oudere perioden
    # worden daarmee verdeeld.
    # Liefst de effecten van het bewaarde model (2.28.0): dat is er na het voorverwarmen bijna altijd, en dan hoeft het
    # model hier niet nog eens geleerd te worden. Anders zelf, met de laatst gekozen berekening.
    fit = _bewaard_model(db, nu)
    if fit is not None and fit.get("beschikbaar"):
        effecten = fit["effecten"]
    else:
        recent = [
            r for r in rijen if r["einde"] >= nu - timedelta(weeks=MAX_WEKEN_GESCHIEDENIS) and not r.get("eerste")
        ]
        _voeg_blootstelling_toe(recent, kalender, nu)
        effecten = (pas_model_aan(recent, **BEREKENINGEN[_LAATSTE_KEUZE.get(_db_pad(db), "gewoon")])[0]
                    if recent else dict(PRIOR))

    gewichten_per_periode = {}
    for r in rijen:
        sleutel = (r["start"], r["einde"], r.get("soort"))
        if sleutel not in gewichten_per_periode:
            gewichten, delen = {}, {}
            dag = (r["start"] - timedelta(hours=DAG_BEGIN_UUR)).date()
            while _dag_venster(dag)[0] < r["einde"]:
                d_begin, d_eind = _dag_venster(dag)
                deel = (min(r["einde"], d_eind) - max(r["start"], d_begin)).total_seconds() / 86400
                if deel > 0:
                    delen[dag] = deel
                    drukte_dag = _dagdrukte(dag, kalender, effecten, r.get("soort"))
                    uitkomst["drukte"][dag] = _dagdrukte(dag, kalender, effecten)
                    gewichten[dag] = deel * drukte_dag
                dag += timedelta(days=1)
            totaal = sum(gewichten.values())
            if totaal <= 0 and delen:
                # Geen enkele open dag in deze periode, maar er is wel verkocht (bijvoorbeeld
                # een evenement op een gesloten dag): gelijk verdelen, zodat de omzet nooit verdwijnt.
                gewichten, totaal = dict(delen), sum(delen.values())
            gewichten_per_periode[sleutel] = {d: g / totaal for d, g in gewichten.items()} if totaal > 0 else {}
        for dag, aandeel in gewichten_per_periode[sleutel].items():
            if aandeel <= 0:
                continue  # gesloten dag: geen verkoop
            omzet = r["V"] * r["prijs"] * aandeel
            uitkomst["omzet"][dag] = uitkomst["omzet"].get(dag, 0.0) + omzet
            regel = uitkomst["producten"].setdefault(dag, {}).setdefault(r["pid"], [0.0, 0.0])
            regel[0] += r["V"] * aandeel
            regel[1] += omzet
    return uitkomst


# ---------------------------------------------------------------------------
# Resultaten bewaren
# ---------------------------------------------------------------------------
# Het model aanpassen en terugtoetsen kost op de server enkele seconden (zie _maak_prognose en
# _verdeling), en de Tellingen-, Prognose- en Bestellijst-pagina vragen het bij elk bezoek opnieuw,
# terwijl de uitkomst pas verandert als er iets verandert. We bewaren de uitkomst daarom, samen
# met een "vingerafdruk" van alles waar de uitkomst van afhangt: zodra een telling, voorraad,
# bestelling, wedstrijd, verkoopdag of het weer verandert, klopt de vingerafdruk niet meer en
# rekenen we opnieuw. Voor wat we over het hoofd zien geldt een maximumduur (CACHE_BUCKET_SECONDEN).

CACHE_AAN = True  # de tests zetten dit uit (tests/conftest.py), behalve de tests van de cache zelf
# 'nu' wordt op een uur afgerond: binnen dat venster verschuift het voorspelvenster zo weinig (hooguit 1 uur van 7 dagen)
# dat de uitkomst praktisch dezelfde is. Een nieuwe kantinedag (12.00 uur) rekent wel meteen opnieuw, want dan schuift
# 'vandaag' op. Een uur i.p.v. de oude 10 minuten, omdat de eerste berekening op de server enkele seconden duurt en de
# pagina's anders bijna elke keer na een pauze een koude start hadden.
CACHE_BUCKET_SECONDEN = 3600
CACHE_MAX_ITEMS = 24
_CACHE = {}  # sleutel -> uitkomst, op volgorde van toevoegen
_CACHE_SLOT = threading.Lock()
_BEZIG = {}  # sleutel -> slot, zolang die berekening loopt: een tweede verzoek wacht daarop i.p.v. dubbel te rekenen


def _hash_rijen(rijen):
    return hashlib.sha1(repr([tuple(r) for r in rijen]).encode()).hexdigest()


# De kolommen van wedstrijden voor de vingerafdruk. Geen *: een kolom die er voor iets anders bij komt (zoals het adres), hoort de
# prognose niet opnieuw te laten rekenen.
_WEDSTRIJD_KOLOMMEN = "id, team, datum, omschrijving, thuis, tijd, afgelast, afgelast_bron, handmatig"


def historie_vingerafdruk(db):
    """Verandert zodra de telgeschiedenis, de kalender (wedstrijden, verkoopdagen) of het weer verandert:
    alles waar het zware deel van de prognose van afhangt (zie _prognose_model). De voorraad hoort
    hier bewust niet bij."""
    delen = [
        tuple(db.execute("SELECT COUNT(*), COALESCE(MAX(id), 0), COALESCE(MAX(datum), '') FROM tellingen").fetchone()),
        tuple(
            db.execute(
                """SELECT COUNT(*), COALESCE(MAX(id), 0), TOTAL(verkocht), TOTAL(correctie),
                          TOTAL(CAST(verkoopprijs * 100 AS INTEGER)), TOTAL(geteld_aantal)
                   FROM telling_regels"""
            ).fetchone()
        ),
        _hash_rijen(db.execute(f"SELECT {_WEDSTRIJD_KOLOMMEN} FROM wedstrijden ORDER BY id")),
        _hash_rijen(db.execute("SELECT * FROM weer_voorspelling ORDER BY datum")),
        tuple(db.execute("SELECT COUNT(*), COALESCE(MAX(datum), ''), TOTAL(max_temp), TOTAL(neerslag_kans) FROM weer_historie").fetchone()),
    ]
    try:
        delen.append(_hash_rijen(db.execute("SELECT * FROM verkoop_uitzonderingen ORDER BY datum")))
        delen.append(tuple(db.execute("SELECT verkoopdagen, verkoopdagen_wedstrijd FROM instellingen WHERE id = 1").fetchone()))
        delen.append(_hash_rijen(db.execute("SELECT datum, naam, soort, groep, personen FROM evenementen ORDER BY id")))
    except Exception:  # oudere database zonder deze tabel/kolom
        pass
    return hashlib.sha1(repr(delen).encode()).hexdigest()


def model_vingerafdruk(db):
    """Alleen waar het model (_prognose_fit) en de verdeling (_verdeling) van afhangen: de tellingen, en de kalender en
    het weer tot en met de dag van de laatste telling (daar eindigen de perioden tussen twee tellingen). Wat daarna komt --
    de wedstrijden, evenementen en het weer van de komende dagen -- telt alleen in het voorspelvenster, en dat wordt elke
    keer vers gelezen (zie _prognose_model). Zo blijft het model geldig tot er een telling bijkomt of iets in het verleden
    verandert, ook over de dagen heen."""
    tellingen = db.execute("SELECT COUNT(*), COALESCE(MAX(id), 0), COALESCE(MAX(datum), '') FROM tellingen").fetchone()
    tot = (tellingen[2] or "")[:10]
    delen = [
        tuple(tellingen),
        tuple(
            db.execute(
                """SELECT COUNT(*), COALESCE(MAX(id), 0), TOTAL(verkocht), TOTAL(correctie),
                          TOTAL(CAST(verkoopprijs * 100 AS INTEGER)), TOTAL(geteld_aantal)
                   FROM telling_regels"""
            ).fetchone()
        ),
        _hash_rijen(db.execute(f"SELECT {_WEDSTRIJD_KOLOMMEN} FROM wedstrijden WHERE substr(datum, 1, 10) <= ? ORDER BY id", (tot,))),
        _hash_rijen(db.execute("SELECT * FROM weer_voorspelling WHERE substr(datum, 1, 10) <= ? ORDER BY datum", (tot,))),
        tuple(db.execute(
            "SELECT COUNT(*), TOTAL(max_temp), TOTAL(neerslag_kans) FROM weer_historie WHERE substr(datum, 1, 10) <= ?", (tot,)
        ).fetchone()),
    ]
    try:
        delen.append(_hash_rijen(db.execute(
            "SELECT * FROM verkoop_uitzonderingen WHERE substr(datum, 1, 10) <= ? ORDER BY datum", (tot,))))
        delen.append(tuple(db.execute("SELECT verkoopdagen, verkoopdagen_wedstrijd FROM instellingen WHERE id = 1").fetchone()))
        delen.append(_hash_rijen(db.execute(
            "SELECT datum, naam, soort, groep, personen FROM evenementen WHERE substr(datum, 1, 10) <= ? ORDER BY id", (tot,))))
    except Exception:  # oudere database zonder deze tabel/kolom
        pass
    return hashlib.sha1(repr(delen).encode()).hexdigest()


def data_vingerafdruk(db):
    """Als historie_vingerafdruk, plus alles wat de uitkomst per product beïnvloedt: de voorraad en
    de bestellingen die onderweg zijn."""
    delen = [
        historie_vingerafdruk(db),
        tuple(
            db.execute(
                """SELECT COUNT(*), COALESCE(MAX(id), 0), TOTAL(voorraad), TOTAL(min_voorraad), TOTAL(actief),
                          TOTAL(besteleenheid_factor), TOTAL(CAST(verkoopprijs * 100 AS INTEGER)),
                          TOTAL(CAST(glazen_per_fust * prijs_per_glas * 100 AS INTEGER))
                   FROM producten"""
            ).fetchone()
        ),
        tuple(
            db.execute(
                """SELECT COUNT(*), TOTAL(br.aantal_besteld) FROM bestelregels br
                   JOIN bestellingen b ON b.id = br.bestelling_id WHERE b.status = 'besteld'"""
            ).fetchone()
        ),
    ]
    return hashlib.sha1(repr(delen).encode()).hexdigest()


# Naast het geheugen van elk serverproces bewaren we de uitkomsten ook in een map naast de database. De server draait met
# meer dan een proces, en elk proces heeft zijn eigen geheugen: zonder dit rekent elk proces het (enkele seconden durende)
# model zelf uit, en na elke update van de server opnieuw. De sleutel bevat de vingerafdruk van de gegevens en de versie van
# de site, dus een bestand van oudere gegevens of oudere code wordt nooit gebruikt.
SCHIJF_AAN = True
SCHIJF_VERSIE = 9  # ophogen als de vorm van een uitkomst verandert zonder dat de siteversie meegaat
SCHIJF_MAX_LEEFTIJD_SECONDEN = 3 * 24 * 3600
SCHIJF_MAX_BESTANDEN = 60


def _gewone_typen(obj):
    """Zet sqlite-rijen om in gewone dicts (die zijn te bewaren); de rest blijft zoals het is. Een rij en een dict
    gedragen zich in de pagina's hetzelfde (p['naam'], p.naam), dus dit verandert niets aan de weergave."""
    if isinstance(obj, sqlite3.Row):
        return {sleutel: obj[sleutel] for sleutel in obj.keys()}
    if isinstance(obj, dict):
        return {sleutel: _gewone_typen(waarde) for sleutel, waarde in obj.items()}
    if isinstance(obj, list):
        return [_gewone_typen(waarde) for waarde in obj]
    if isinstance(obj, tuple):
        return tuple(_gewone_typen(waarde) for waarde in obj)
    if isinstance(obj, set):
        return {_gewone_typen(waarde) for waarde in obj}
    return obj


def _code_vingerafdruk():
    """Een vingerafdruk van de code die de uitkomsten berekent (dit pakket, het besteladvies en de helpers die het
    gebruikt). Tot 2.21.0 hoorde de siteversie in de sleutel: elke nieuwe versie gooide alles weg en liet de eerste die
    daarna bestelde of de prognose opende, op de server tot een minuut wachten, ook als er aan de prognose niets veranderd
    was. Nu alleen als deze code verandert."""
    basis = Path(__file__).resolve().parent
    bestanden = sorted(basis.glob("*.py")) + [basis.parent / "bestelvoorstel.py", basis.parent / "helpers" / "producten.py"]
    inhoud = hashlib.sha1()
    for pad in bestanden:
        try:
            inhoud.update(pad.read_bytes())
        except OSError:
            inhoud.update(pad.name.encode())
    return inhoud.hexdigest()[:16]


_CODE_VINGERAFDRUK = _code_vingerafdruk()


def _schijf_pad(sleutel):
    """Het bestand voor deze sleutel, of None (geen databasebestand, bijvoorbeeld een database in het geheugen). Sinds
    2.31.0 zonder de plek van de database in de naam: de rooktest rekent bij het live zetten met de nieuwe code op een
    kopie van de echte gegevens, en wat die uitrekent, kan de site daarna zo gebruiken (zie neem_bewaarde_over)."""
    if not sleutel[0]:
        return None
    naam = hashlib.sha1(repr((SCHIJF_VERSIE, _CODE_VINGERAFDRUK, sleutel[1:])).encode()).hexdigest() + ".pkl"
    return Path(sleutel[0]).parent / "voorspelling_cache" / naam


def _lees_van_schijf(sleutel):
    pad = _schijf_pad(sleutel) if SCHIJF_AAN else None
    if pad is None or not pad.exists():
        return None, False
    try:
        with open(pad, "rb") as f:
            uitkomst = pickle.load(f)
        os.utime(pad)  # net gebruikt: het opruimen (_ruim_schijf_op) gooit eerst wat het langst niet gebruikt is weg
        return uitkomst, True
    except Exception as fout:  # een kapot of onleesbaar bestand is gewoon een gemiste: opnieuw rekenen
        print(f"[voorspelling] bewaard bestand onleesbaar, opnieuw rekenen: {fout}")
        return None, False


def _schrijf_naar_schijf(sleutel, uitkomst):
    pad = _schijf_pad(sleutel) if SCHIJF_AAN else None
    if pad is None:
        return
    try:
        pad.parent.mkdir(exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=pad.parent, suffix=".tmp", delete=False) as f:
            pickle.dump(uitkomst, f, protocol=pickle.HIGHEST_PROTOCOL)
            tijdelijk = f.name
        os.replace(tijdelijk, pad)  # in een keer op zijn plek: een ander proces ziet nooit een half bestand
        _ruim_schijf_op(pad.parent)
    except Exception as fout:  # niet kunnen bewaren mag het rekenen nooit laten mislukken
        print(f"[voorspelling] bewaren op schijf mislukt: {fout}")


def _ruim_schijf_op(map_):
    """Oude bestanden weg (en nooit meer dan SCHIJF_MAX_BESTANDEN), zodat de map klein blijft."""
    nu = datetime.now().timestamp()

    def leeftijd(p):
        try:
            return nu - p.stat().st_mtime
        except OSError:  # net door een ander proces weggehaald
            return 0

    for p in map_.glob("*.pkl"):
        if leeftijd(p) > SCHIJF_MAX_LEEFTIJD_SECONDEN:
            p.unlink(missing_ok=True)
    bestanden = sorted(map_.glob("*.pkl"), key=leeftijd, reverse=True)
    for p in bestanden[: max(0, len(bestanden) - SCHIJF_MAX_BESTANDEN)]:
        p.unlink(missing_ok=True)
    for patroon, max_leeftijd in (("*.tmp", 3600), ("*.bezig", BEZIG_MAX_SECONDEN)):
        for p in map_.glob(patroon):  # restjes van een onderbroken schrijfactie of van een proces dat onderweg stopte
            if leeftijd(p) > max_leeftijd:
                p.unlink(missing_ok=True)
    for p in map_.glob("*.vorige"):  # wijst naar een uitkomst die net is opgeruimd (of van oude code was)
        try:
            weg = not (map_ / p.read_text().strip()).is_file()
        except OSError:
            continue
        if weg:
            p.unlink(missing_ok=True)


# Terwijl er een nieuw model (of een nieuwe verdeling of terugblik) wordt uitgerekend -- na een telling duurt dat op de
# server soms een minuut -- krijgt een ander verzoek het vorige, in plaats van te wachten of het in een tweede proces nog
# eens uit te rekenen (2.31.0). Wat daarmee wordt uitgerekend, wordt niet bewaard: zodra het nieuwe klaar is, rekent alles
# daarmee.
MAG_VOORLOPIG = {"prognose-fit", "verdeling", "terugblik"}
BEZIG_MAX_SECONDEN = 300  # een bezig-bestand dat ouder is, is van een proces dat onderweg is gestopt
_VORIGE = {}  # (database, naam, argumenten) -> de laatste uitkomst in dit proces
_VOORLOPIG = threading.local()  # .aantal: hoe vaak dit verzoek een vorige uitkomst heeft gekregen


def _vorige_pad(sleutel):
    """Het bestandje met de naam van het bestand met de laatste uitkomst (van deze code) voor deze naam en argumenten. Met
    de naam van de database erin: staan er twee in dezelfde map (zoals bij het ontwikkelen), dan krijgt de een nooit de
    vorige van de ander. De rooktest geeft zijn kopie dezelfde naam als de echte database (zie rooktest._kopieer)."""
    if not sleutel[0]:
        return None
    database = Path(sleutel[0])
    naam = hashlib.sha1(repr((SCHIJF_VERSIE, _CODE_VINGERAFDRUK, "vorige", database.name, sleutel[1:3])).encode()).hexdigest()
    return database.parent / "voorspelling_cache" / (naam + ".vorige")


def _bezig_pad(sleutel):
    pad = _schijf_pad(sleutel) if SCHIJF_AAN else None
    return pad.with_suffix(".bezig") if pad else None


def _onthoud_vorige(sleutel, uitkomst, schrijf=True):
    with _CACHE_SLOT:
        _VORIGE[sleutel[:3]] = uitkomst
    pad, bestand = (_vorige_pad(sleutel), _schijf_pad(sleutel)) if SCHIJF_AAN and schrijf else (None, None)
    if pad is None or bestand is None or not bestand.exists():
        return
    try:
        with tempfile.NamedTemporaryFile("w", dir=pad.parent, suffix=".tmp", delete=False) as f:
            f.write(bestand.name)
            tijdelijk = f.name
        os.replace(tijdelijk, pad)
    except OSError as fout:
        print(f"[voorspelling] vorige uitkomst onthouden mislukt: {fout}")


def _vorige_uitkomst(sleutel):
    """De laatste uitkomst voor deze naam en argumenten, met andere (oudere) gegevens: uit het geheugen van dit proces, of
    uit het bestand dat een ander proces het laatst heeft bewaard. None als er geen is."""
    with _CACHE_SLOT:
        if sleutel[:3] in _VORIGE:
            return _VORIGE[sleutel[:3]]
    pad = _vorige_pad(sleutel) if SCHIJF_AAN else None
    if pad is None:
        return None
    try:
        with open(pad.parent / pad.read_text().strip(), "rb") as f:
            return pickle.load(f)
    except Exception:  # (nog) geen vorige, of al opgeruimd: dan toch wachten of rekenen
        return None


def _ander_proces_rekent(sleutel):
    pad = _bezig_pad(sleutel)
    try:
        return pad is not None and datetime.now().timestamp() - pad.stat().st_mtime < BEZIG_MAX_SECONDEN
    except OSError:
        return False


def _zet_bezig(sleutel, aan):
    pad = _bezig_pad(sleutel)
    if pad is None:
        return
    try:
        if aan:
            pad.parent.mkdir(exist_ok=True)
            pad.touch()
        else:
            pad.unlink(missing_ok=True)
    except OSError:
        pass


def neem_bewaarde_over(van, naar):
    """Na een geslaagde rooktest (rooktest.py): wat die met de nieuwe code op een kopie van de echte gegevens heeft
    uitgerekend, gaat naar de map naast de echte database. Zo hoeft na het live zetten niemand te wachten tot het model
    opnieuw is uitgerekend. De terugtoets (terugtoets.toets) komt erbij, de rest alleen wat er nog niet is. Geeft hoeveel
    bestanden er zijn overgenomen."""
    van, naar = Path(van), Path(naar)
    if not van.is_dir():
        return 0
    naar.mkdir(exist_ok=True)
    aantal = 0
    for pad in sorted(van.glob("*.pkl")) + sorted(van.glob("*.vorige")):
        doel = naar / pad.name
        if pad.suffix == ".pkl" and doel.exists():
            continue
        with tempfile.NamedTemporaryFile(dir=naar, suffix=".tmp", delete=False) as f:
            f.write(pad.read_bytes())
            tijdelijk = f.name
        os.replace(tijdelijk, doel)
        aantal += 1
    try:
        with open(van / _TOETS_BESTAND, "rb") as f:
            nieuw = pickle.load(f)
    except Exception:
        nieuw = {}
    if nieuw:
        try:
            with open(naar / _TOETS_BESTAND, "rb") as f:
                samen = pickle.load(f)
        except Exception:
            samen = {}
        for sleutel, effecten in nieuw.items():  # achteraan: wat het laatst is geleerd, blijft het langst bewaard
            samen.pop(sleutel, None)
            samen[sleutel] = effecten
        while len(samen) > _TOETS_MAX:
            samen.pop(next(iter(samen)))
        with tempfile.NamedTemporaryFile(dir=naar, suffix=".tmp", delete=False) as f:
            pickle.dump(samen, f, protocol=pickle.HIGHEST_PROTOCOL)
            tijdelijk = f.name
        os.replace(tijdelijk, naar / _TOETS_BESTAND)
        aantal += 1
    _ruim_schijf_op(naar)
    return aantal


def _sleutel(db, naam, nu, argumenten, vingerafdruk, tijdvak):
    return (
        db.execute("PRAGMA database_list").fetchone()[2],
        naam,
        argumenten,
        int(nu.timestamp() // CACHE_BUCKET_SECONDEN) if tijdvak == "uur" else None,
        None if tijdvak == "altijd" else (nu - timedelta(hours=DAG_BEGIN_UUR)).date().toordinal(),
        (vingerafdruk or data_vingerafdruk)(db),
    )


def _bewaard_model(db, nu):
    """Het model (_prognose_fit) als het al gerekend en bewaard is, anders None. Rekent nooit zelf en wacht nergens op."""
    if not CACHE_AAN:
        return None
    sleutel = _sleutel(db, "prognose-fit", nu, (), model_vingerafdruk, "altijd")
    with _CACHE_SLOT:
        if sleutel in _CACHE:
            return _recent_gebruikt(sleutel)
    uitkomst, van_schijf = _lees_van_schijf(sleutel)
    if not van_schijf:
        return None
    with _CACHE_SLOT:
        while len(_CACHE) >= CACHE_MAX_ITEMS:
            _CACHE.pop(next(iter(_CACHE)))
        _CACHE[sleutel] = uitkomst
    return uitkomst


def _los(db):
    """Rekenen duurt op de server soms een minuut, en wachten op een ander verzoek dat rekent ook. Zolang mag de database
    niet bezet blijven, anders kan niemand iets opslaan (zie de bundel in database.Verbinding)."""
    return db.zonder_bundel() if hasattr(db, "zonder_bundel") else contextlib.nullcontext()


def _bewaard(db, naam, nu, argumenten, bereken, vingerafdruk=None, tijdvak="uur"):
    """Geeft de bewaarde uitkomst als de gegevens en het tijdvenster hetzelfde zijn, anders
    rekent het opnieuw (zie CACHE_AAN). vingerafdruk: de functie die bepaalt wanneer de gegevens
    veranderd zijn (standaard data_vingerafdruk). tijdvak: hoe lang een uitkomst verder geldt:
    "uur" (CACHE_BUCKET_SECONDEN, binnen de kantinedag), "dag" (de kantinedag, die om 12.00 uur
    wisselt) of "altijd" (tot de vingerafdruk verandert), voor wat niet van het tijdstip afhangt
    (zie _prognose_fit)."""
    if not CACHE_AAN:
        with _los(db):
            return bereken()
    sleutel = _sleutel(db, naam, nu, argumenten, vingerafdruk, tijdvak)
    with _CACHE_SLOT:
        if sleutel in _CACHE:
            return _recent_gebruikt(sleutel)
        slot = _BEZIG.setdefault(sleutel, threading.Lock())
    # Rekent een ander verzoek of proces al aan een nieuw model, dan het vorige (zie MAG_VOORLOPIG) in plaats van wachten.
    if naam in MAG_VOORLOPIG and (slot.locked() or _ander_proces_rekent(sleutel)):
        vorige = _vorige_uitkomst(sleutel)
        if vorige is not None:
            with _CACHE_SLOT:
                if _BEZIG.get(sleutel) is slot and not slot.locked():
                    _BEZIG.pop(sleutel)  # alleen een ander proces rekent: hier geen slot laten liggen
            _VOORLOPIG.aantal = getattr(_VOORLOPIG, "aantal", 0) + 1
            return vorige
    # Vraagt een tweede verzoek hetzelfde terwijl de eerste nog rekent (bijvoorbeeld de pagina en het voorverwarmen vanaf
    # het overzicht), dan wacht die op de eerste in plaats van het nog eens uit te rekenen.
    with _los(db), slot:
        with _CACHE_SLOT:
            if sleutel in _CACHE:
                return _recent_gebruikt(sleutel)
        try:
            uitkomst, van_schijf = _lees_van_schijf(sleutel)  # een ander proces kan het al hebben uitgerekend
            if not van_schijf:
                voorlopig_voor = getattr(_VOORLOPIG, "aantal", 0)
                if naam in MAG_VOORLOPIG:
                    _zet_bezig(sleutel, True)
                try:
                    uitkomst = _gewone_typen(bereken())
                finally:
                    if naam in MAG_VOORLOPIG:
                        _zet_bezig(sleutel, False)
                if getattr(_VOORLOPIG, "aantal", 0) > voorlopig_voor:
                    return uitkomst  # gerekend met een vorig model: klopt bijna, maar niet bewaren
                _schrijf_naar_schijf(sleutel, uitkomst)
            if naam in MAG_VOORLOPIG:
                _onthoud_vorige(sleutel, uitkomst, schrijf=not van_schijf)
            with _CACHE_SLOT:
                while len(_CACHE) >= CACHE_MAX_ITEMS:
                    _CACHE.pop(next(iter(_CACHE)))
                _CACHE[sleutel] = uitkomst
            return uitkomst
        finally:
            with _CACHE_SLOT:
                _BEZIG.pop(sleutel, None)


def _recent_gebruikt(sleutel):
    """Een uitkomst die net weer gebruikt is, achteraan zetten: als het geheugen vol is (CACHE_MAX_ITEMS), gaat de minst
    recent gebruikte eruit en niet het model dat al dagen meegaat terwijl er elk uur nieuwe uitkomsten bijkomen. Alleen
    binnen _CACHE_SLOT aanroepen."""
    uitkomst = _CACHE.pop(sleutel)
    _CACHE[sleutel] = uitkomst
    return uitkomst


def wis_bewaarde_resultaten():
    with _CACHE_SLOT:
        _CACHE.clear()
        _VORIGE.clear()
    with _TOETS_SLOT:
        _TOETS.clear()
        _TOETS_GELADEN.clear()
    _LAATSTE_KEUZE.clear()


@functools.wraps(_maak_prognose)
def maak_prognose(db, dagen=7, nu=None, serviceniveau=DEKKING_SERVICENIVEAU):
    nu = nu or datetime.now()
    uitkomst = _bewaard(
        db, "prognose", nu, (int(dagen), serviceniveau),
        lambda: _maak_prognose(db, dagen=dagen, nu=nu, serviceniveau=serviceniveau),
    )
    return dict(uitkomst)  # eigen kopie van de bovenste laag: een pagina mag er sleutels aan toevoegen


@functools.wraps(_verdeling)
def verdeling(db, nu=None):
    nu = nu or datetime.now()
    # Hangt alleen van de telgeschiedenis af (niet van de voorraad, de bestellingen of de komende dagen): een boeking of
    # een nieuwe kantinedag rekent het niet opnieuw, een nieuwe telling wel (zie model_vingerafdruk).
    uitkomst = _bewaard(db, "verdeling", nu, (), lambda: _verdeling(db, nu), model_vingerafdruk, tijdvak="altijd")
    return dict(uitkomst) if uitkomst is not None else None


def omzet_per_dag(db, nu=None):
    """({datum: omzet}, eerste telling, laatste telling), zie verdeling()."""
    data = verdeling(db, nu)
    if data is None:
        return {}, None, None
    return data["omzet"], data["eerste"], data["laatste"]


def _week_status(maandag, eerste, laatste, open_dagen=None):
    """'compleet' als de tellingen alle verkoopdagen van de week dekken, 'begin' als er vóór de eerste telling al een
    verkoopdag van die week was en 'loopt_nog' als er na de laatste telling nog een komt. Een dag loopt in de kantine
    van 12.00 uur tot middernacht: een telling na middernacht dekt de dag ervoor, een telling na 12.00 uur niet meer
    de hele dag. Een dag waarop de kantine dicht is (open_dagen: de open datums, zie lees_kalender) hoeft niet gedekt
    te zijn; zonder open_dagen telt elke dag."""
    dagen = [maandag + timedelta(days=i) for i in range(7)]
    if open_dagen is not None:
        dagen = [d for d in dagen if d in open_dagen]
    if any(eerste > datetime.combine(d, time(DAG_BEGIN_UUR, 0)) for d in dagen):
        return "begin"
    if any(laatste < datetime.combine(d + timedelta(days=1), time(0, 0)) for d in dagen):
        return "loopt_nog"
    return "compleet"


def _open_dagen(db, van, tot):
    """De datums van van t/m tot waarop de kantine open is (vaste dagen, uitzonderingen, wedstrijden, evenementen)."""
    return {dag for dag, k in lees_kalender(db, van, tot).items() if k["open"]}


def omzet_per_week(db, nu=None):
    """Omzet per kalenderweek (maandag t/m zondag), nieuwste week eerst, uit
    verdeling(). Per week staat erbij of alle dagen gedekt zijn door tellingen
    (zie _week_status). Alleen complete weken zijn bruikbaar voor een trend."""
    data = verdeling(db, nu)
    if data is None:
        return []
    eerste, laatste = data["eerste"], data["laatste"]
    weken = {}
    for dag, omzet in data["omzet"].items():
        jaar, week, _ = dag.isocalendar()
        weken[(jaar, week)] = weken.get((jaar, week), 0.0) + omzet
    # Ook de weken waarin wel geteld is maar niets verkocht (bijv. alleen de nulmeting).
    dag = eerste.date()
    while dag <= laatste.date():
        jaar, week, _ = dag.isocalendar()
        weken.setdefault((jaar, week), 0.0)
        dag += timedelta(days=7)
    resultaat = []
    maandagen = [date.fromisocalendar(jaar, week, 1) for jaar, week in weken]
    open_dagen = _open_dagen(db, min(maandagen), max(maandagen) + timedelta(days=6)) if maandagen else set()
    for (jaar, week), omzet in weken.items():
        maandag = date.fromisocalendar(jaar, week, 1)
        status = _week_status(maandag, eerste, laatste, open_dagen)
        resultaat.append(
            {
                "jaar": jaar,
                "week": week,
                "van": maandag.isoformat(),
                "tot": (maandag + timedelta(days=6)).isoformat(),
                "omzet": omzet,
                "status": status,
                # Voor bereken_trend: alleen volledig gedekte weken tellen mee.
                "afwijkende_periode": status != "compleet",
                "geteld_tot": laatste,
            }
        )
    resultaat.sort(key=lambda w: (w["jaar"], w["week"]), reverse=True)
    return resultaat


def week_samenvatting(db, maandag, nu=None, data=None):
    """Omzet en best verkopende producten van de week die begint op 'maandag'
    (een date), uit verdeling(): dus de verkoop van die week zelf, ook als er
    op andere dagen geteld is. Geeft None als er geen tellingen zijn."""
    data = data or verdeling(db, nu)
    if data is None:
        return None
    dagen = [maandag + timedelta(days=i) for i in range(7)]
    omzet = sum(data["omzet"].get(d, 0.0) for d in dagen)
    per_product = {}
    for d in dagen:
        for pid, (aantal, euro) in data["producten"].get(d, {}).items():
            regel = per_product.setdefault(pid, [0.0, 0.0])
            regel[0] += aantal
            regel[1] += euro
    top = []
    for pid, (aantal, euro) in sorted(per_product.items(), key=lambda x: -x[1][1])[:6]:
        if aantal < 0.5:
            continue
        p = db.execute(
            "SELECT naam, eenheid, categorie, subcategorie FROM producten WHERE id = ?", (pid,)
        ).fetchone()
        if p:
            top.append(
                {
                    "product_naam": p["naam"],
                    "eenheid": p["eenheid"],
                    "categorie": p["categorie"],
                    "subcategorie": p["subcategorie"],
                    "verkocht": int(round(aantal)),
                    "omzet": euro,
                }
            )
    return {
        "omzet": omzet,
        "top_verkopers": top,
        "status": _week_status(maandag, data["eerste"], data["laatste"], _open_dagen(db, maandag, maandag + timedelta(days=6))),
        "geteld_tot": data["laatste"],
    }


# ---------------------------------------------------------------------------
# Welke berekening? (2.28.0)
# ---------------------------------------------------------------------------
# De prognose kan op vier manieren rekenen (basis.BEREKENINGEN): zoals voor 2.28.0, met de woensdag apart (ruimere
# grenzen), daarbovenop met een eigen patroon per soort product, en sinds 2.29.0 met een bedrag per soort dag
# (dagbedrag.py). Welke het beste past, verschilt per kantine en kan veranderen. Daarom toetst de prognose ze alle vier
# terug op de laatste tellingen en neemt ze een nieuwere alleen als die daar duidelijk beter scoort. Sinds 2.28.3 telt daarbij de fout per product, want daar rekent het besteladvies mee: een
# uitgebreidere manier moet per product minstens PRODUCT_WINST beter zijn, en mag in de totale omzet (wat Prognose en
# verkoop laat zien) hooguit OMZET_RUIMTE slechter zijn. Per product zit elke manier er bij jullie ver naast (rond 90%),
# vooral door producten die met grote stappen gaan, zoals fusten; daarom pas bij een duidelijk verschil. Het terugtoetsen
# van een telling verandert daarna niet meer (alleen wat ervoor lag telt), dus elke getoetste telling wordt bewaard
# (_TOETS, ook op schijf): een nieuwe telling kost dan nog maar één toets per berekening.

PRODUCT_WINST = 0.05  # per product minstens 5 procentpunten beter
OMZET_RUIMTE = 0.03  # in de omzet hooguit 3 procentpunten slechter
TOETS_TELLINGEN = 12  # zoveel van de laatste tellingen tellen mee voor de keuze en de nauwkeurigheid
_LAATSTE_KEUZE = {}  # database -> de laatst gekozen berekening, voor wie het model zelf moet leren (_licht_model)
_TOETS = {}  # sleutel (zie _toets_effecten) -> de geleerde effecten
_TOETS_MAX = 800
_TOETS_SLOT = threading.Lock()
_TOETS_GELADEN = set()  # mappen waarvan het bestand al gelezen is
_TOETS_BESTAND = "terugtoets.toets"


def _db_pad(db):
    return db.execute("PRAGMA database_list").fetchone()[2]


def _toets_map(db):
    pad = _db_pad(db)
    return Path(pad).parent / "voorspelling_cache" if pad else None


def _instellingen_vingerafdruk():
    from voorspelling import basis

    return repr((basis.PRIOR, basis.ONZEKERHEID, basis.GRENZEN, basis.GRENZEN_RUIM, basis.SOORT_GRENZEN,
                 basis.SOORT_ONZEKERHEID, basis.TEAM_GRENZEN, basis.TEAM_ONZEKERHEID, basis.TEAM_GRENZEN_RUIM,
                 basis.TEAM_ONZEKERHEID_RUIM, basis.GROEP_GRENZEN,
                 basis.GROEP_ONZEKERHEID, basis.MODEL_MAX_PRODUCTEN, basis.MIN_RIJEN_PER_PRODUCT, basis.HALVERING_WEKEN))


def _rij_handtekening(r):
    b = r["b"]
    return repr((r["pid"], r["tid"], r["start"], r["einde"], r["V"], r["afgekapt"], r.get("leeg"), r["prijs"], r.get("soort"),
                 b["D"], b.get("B"), b["M"], b.get("MD"), b["T"], b["S"], b.get("E"), b.get("R"),
                 sorted((b.get("G") or {}).items()), sorted((b.get("K") or {}).items()), sorted((b.get("N") or {}).items())))


def _toets_aan():
    return CACHE_AAN and SCHIJF_AAN


def _laad_toetsen(map_):
    if map_ is None or not _toets_aan() or map_ in _TOETS_GELADEN:
        return
    _TOETS_GELADEN.add(map_)
    try:
        with open(map_ / _TOETS_BESTAND, "rb") as f:
            bewaard = pickle.load(f)
    except FileNotFoundError:
        return
    except Exception as fout:  # kapot of onleesbaar: gewoon opnieuw toetsen
        print(f"[voorspelling] bewaarde terugtoets onleesbaar: {fout}")
        return
    with _TOETS_SLOT:
        for sleutel, effecten in bewaard.items():
            _TOETS.setdefault(sleutel, effecten)


def _bewaar_toetsen(map_):
    if map_ is None or not _toets_aan():
        return
    try:
        map_.mkdir(exist_ok=True)
        try:
            with open(map_ / _TOETS_BESTAND, "rb") as f:
                samen = pickle.load(f)
        except Exception:
            samen = {}
        with _TOETS_SLOT:
            samen.update(_TOETS)
        while len(samen) > _TOETS_MAX:
            samen.pop(next(iter(samen)))
        with tempfile.NamedTemporaryFile(dir=map_, suffix=".tmp", delete=False) as f:
            pickle.dump(samen, f, protocol=pickle.HIGHEST_PROTOCOL)
            tijdelijk = f.name
        os.replace(tijdelijk, map_ / _TOETS_BESTAND)
    except Exception as fout:  # niet kunnen bewaren mag het rekenen nooit laten mislukken
        print(f"[voorspelling] terugtoets bewaren mislukt: {fout}")


class _Toetsgeheugen:
    """Het bewaren van de terugtoets per telling, voor één keer rekenen (zie _toets_effecten). De handtekening van een rij
    wordt één keer gemaakt, ook als die rij in tientallen toetsen meedoet."""

    def __init__(self, map_):
        self.map = map_
        self.handtekeningen = {}
        self.nieuw = False
        _laad_toetsen(map_)

    def handtekening(self, r):
        h = self.handtekeningen.get(id(r))
        if h is None:
            h = self.handtekeningen[id(r)] = _rij_handtekening(r)
        return h

    def leer(self, naam):
        return lambda trein, einde: _toets_effecten(trein, einde, naam, self)

    def bewaar(self):
        if self.nieuw:
            _bewaar_toetsen(self.map)
            self.nieuw = False


def _toets_effecten(trein, einde, naam, geheugen):
    """De effecten die de berekening 'naam' leert uit 'trein' (alles van voor de telling die eindigt op 'einde'), zoals
    toets_tellingen en de terugblik dat vragen. Bewaard: dezelfde gegevens, berekening en code geven dezelfde uitkomst."""
    h = hashlib.sha1(repr((naam, einde, _CODE_VINGERAFDRUK, _instellingen_vingerafdruk())).encode())
    for r in trein:
        h.update(geheugen.handtekening(r).encode())
    sleutel = h.hexdigest()
    with _TOETS_SLOT:
        if sleutel in _TOETS:
            return dict(_TOETS[sleutel])
    effecten = pas_model_aan(trein, licht=True, **BEREKENINGEN[naam])[0]
    with _TOETS_SLOT:
        _TOETS[sleutel] = effecten
        while len(_TOETS) > _TOETS_MAX:
            _TOETS.pop(next(iter(_TOETS)))
    geheugen.nieuw = True
    return dict(effecten)


def _kies_berekening(rijen, nu, map_=None):
    """Toetst de berekeningen terug op de laatste tellingen (model.toets_tellingen) en kiest de eenvoudigste die het best
    scoort, zie hierboven. Geeft {"gekozen": naam, "uitslag": {naam: samenvatting (model.vat_toets_samen) of None},
    "per_telling": {naam: {einde (iso): voorspelde omzet}}}. Zonder genoeg tellingen om terug te toetsen blijft het de
    berekening van voor 2.28.0."""
    geheugen = _Toetsgeheugen(map_)
    getoetst = {naam: toets_tellingen(rijen, nu, geheugen.leer(naam), aantal=TOETS_TELLINGEN) for naam in BEREKENINGEN}
    geheugen.bewaar()
    uitslag = {naam: vat_toets_samen(lijst) for naam, lijst in getoetst.items()}
    gekozen = "gewoon"
    for naam in ("ruim", "per_soort", "dagbedrag"):
        nieuw, nu_gekozen = uitslag[naam], uitslag[gekozen]
        if (nieuw and nu_gekozen and nieuw["fout_product"] <= nu_gekozen["fout_product"] - PRODUCT_WINST
                and nieuw["mape_model"] <= nu_gekozen["mape_model"] + OMZET_RUIMTE):
            gekozen = naam
    per_telling = {naam: {t["einde"].isoformat(): t["voorspeld"] for t in lijst} for naam, lijst in getoetst.items()}
    return {"gekozen": gekozen, "uitslag": uitslag, "per_telling": per_telling}


# Wat een dag ongeveer oplevert (2.28.0), voor op de prognosepagina: een paar herkenbare dagen in euro's.
DAGSOORTEN = (
    ("Woensdag (training)", {"wedstrijden": 0, "training": True}),
    ("Zaterdag, 1 wedstrijd", {"wedstrijden": 1, "training": False, "weekend": True}),
    ("Zaterdag, 2 wedstrijden", {"wedstrijden": 2, "training": False, "weekend": True}),
)
DAGWAARDE_SOORTEN = 6  # zoveel soorten apart, de rest bij elkaar


def _dagwaarde(effecten, snelheid, rijen_per_product, soorten):
    """{"kolommen", "rijen": [{"soort", "waarden"}], "totaal"}: per soort product wat een dag uit DAGSOORTEN ongeveer
    oplevert (zonder het weer of een bepaald team), met de prijzen van de laatste telling."""
    prijs = {pid: max(lijst, key=lambda r: r["einde"])["prijs"] for pid, lijst in rijen_per_product.items() if lijst}
    per_soort = {}
    for pid, snel in snelheid.items():
        waarde = snel * prijs.get(pid, 0.0)
        if waarde <= 0:
            continue
        soort = soorten.get(pid) or ""
        rij = per_soort.setdefault(soort or "Overig", [0.0] * len(DAGSOORTEN))
        for i, (_label, kenmerken) in enumerate(DAGSOORTEN):
            rij[i] += waarde * dag_drukte(dict(kenmerken, open=True), effecten, soort)
    geordend = sorted(per_soort.items(), key=lambda x: -sum(x[1]))
    rijen = [{"soort": soort, "waarden": waarden} for soort, waarden in geordend[:DAGWAARDE_SOORTEN]]
    if len(geordend) > DAGWAARDE_SOORTEN:
        rest = [sum(waarden[i] for _, waarden in geordend[DAGWAARDE_SOORTEN:]) for i in range(len(DAGSOORTEN))]
        rijen.append({"soort": "De rest", "waarden": rest})
    return {
        "kolommen": [label for label, _ in DAGSOORTEN],
        "rijen": rijen,
        "totaal": [sum(r["waarden"][i] for r in rijen) for i in range(len(DAGSOORTEN))],
    }


# ---------------------------------------------------------------------------
# Terugblik: wat voorspelde het model per telling, en wat werd er verkocht?
# ---------------------------------------------------------------------------

TERUGBLIK_MIN_EERDERE_TELLINGEN = 2  # met minder geschiedenis valt er nog niets te voorspellen
TERUGBLIK_PRODUCTEN = 6  # per telling de producten waar het het verst naast zat


def _team_kort(namen):
    """{team_sleutel: korte naam}: zonder het stuk dat alle teams gemeen hebben ('Blauw Geel'15 2' wordt '2')."""
    if not namen:
        return {}
    gemeen = os.path.commonprefix(list(namen.values()))
    gemeen = gemeen[: gemeen.rfind(" ") + 1] if " " in gemeen else ""
    return {sleutel: (naam[len(gemeen):] or naam) for sleutel, naam in namen.items()}


def _periode_dagen(van, tot, kalender, teams, evenementen, ook=frozenset()):
    """Wat het model van de dagen in een periode wist (2.28.0): [{"datum", "label", "open", "wat": [teksten]}] voor de
    dagen die open waren of waarop iets was, en de dagen in 'ook' (date). teams: {team_sleutel: korte naam}; evenementen:
    zie basis.lees_evenementen."""
    dagen = []
    dag = (van - timedelta(hours=DAG_BEGIN_UUR)).date()
    while _dag_venster(dag)[0] < tot:
        k = kalender.get(dag) or _LEGE_DAG
        wat = []
        if k["wedstrijden"]:
            namen = ", ".join(teams.get(t, t[len(TEAM_PREFIX):]) for t in k.get("teams", ()))
            wat.append(f"{k['wedstrijden']} thuiswedstrijd{'en' if k['wedstrijden'] > 1 else ''}" + (f" ({namen})" if namen else ""))
        if k.get("training") and k.get("open", True):
            wat.append("training")
        for naam, soort, _groep, personen in evenementen.get(dag.isoformat(), []):
            mensen = f", {personen} {'persoon' if personen == 1 else 'mensen'}" if personen else ""
            wat.append(f"{naam} ({'rustig' if soort == 'rustig' else 'evenement'}{mensen})")
        open_ = k.get("open", True)
        if open_ and k.get("weer") == 1:
            wat.append("mooi weer")
        elif open_ and k.get("weer") == -1:
            wat.append("regen")
        if open_ or wat or dag in ook:
            dagen.append({"datum": dag, "label": f"{_WEEKDAG_KORT[dag.weekday()]} {dag.day}-{dag.month}", "open": open_,
                          "wat": wat})
        dag += timedelta(days=1)
    return dagen


def dagen_sinds_laatste_telling(db, nu=None):
    """De dagen sinds de laatste telling, om vóór het tellen na te lopen (2.31.0): {"telling" (wanneer er het laatst
    geteld is), "dagen": [{"datum", "iso", "label" ('wo 17-12'), "open", "wat": [teksten], "eerste" (de dag van de
    telling zelf)}], "keuzedagen": [{"iso", "label"}] (elke dag, de nieuwste eerst)}, zoals 'Wat de prognose wist'
    (zie _periode_dagen) maar zonder het weer. Een dag die maar voor een klein deel na de telling valt (geteld om 10.00
    uur), en een dag die nog niet begonnen is (een kantinedag loopt van 12.00 tot 12.00 uur), staan er niet bij.
    None zonder telling."""
    nu = nu or datetime.now()
    rij = db.execute("SELECT datum FROM tellingen ORDER BY datum DESC, id DESC LIMIT 1").fetchone()
    if rij is None:
        return None
    try:
        telling = datetime.strptime(rij["datum"][:16], "%Y-%m-%d %H:%M")
    except ValueError:
        return None
    if telling >= nu:
        return None
    eerste = eerste_dag_na(telling)
    laatste = (nu - timedelta(hours=DAG_BEGIN_UUR)).date()
    kalender = lees_kalender(db, eerste, max(eerste, laatste))
    evenementen = lees_evenementen(db, eerste, max(eerste, laatste))
    # Een dag die met de hand dicht is gezet, blijft erbij staan (uitgevinkt), zodat je hem nog terug kunt zetten. Met
    # dezelfde woorden als op de agenda: tot 2.31.2 stond er bij een woensdag "training", ook in de winterstop.
    dicht_gezet = {date.fromisoformat(iso) for iso in lees_bevestigd_dicht(db)}
    dagen = []
    for d in _periode_dagen(max(telling, _dag_venster(eerste)[0]), nu, kalender, _team_kort(_team_namen(db)), evenementen,
                            dicht_gezet):
        d["wat"] = [w for w in d["wat"] if w not in ("mooi weer", "regen")]
        if d["datum"] in dicht_gezet:
            d["wat"].append("er is niets verkocht")
        if d["open"] or d["wat"]:
            dagen.append({**d, "iso": d["datum"].isoformat(), "eerste": d["datum"] == telling.date()})
    keuzedagen = [
        {"iso": dag.isoformat(), "label": f"{_WEEKDAG[dag.weekday()]} {dag.day}-{dag.month}"}
        for dag in (laatste - timedelta(days=i) for i in range((laatste - eerste).days + 1))
    ]
    return {"telling": telling, "dagen": dagen, "keuzedagen": keuzedagen}


def _toets_perioden(db, rijen, kalender, nu, berekening, alleen_laatste=False):
    """Per telling (oudste eerst) wat de berekening voor die periode voorspelde met alleen de tellingen van daarvoor,
    en wat er werkelijk verkocht is (zie terugblik). alleen_laatste: alleen de nieuwste telling (het overzicht)."""
    namen = {r["id"]: (r["naam"], r["eenheid"]) for r in db.execute("SELECT id, naam, eenheid FROM producten").fetchall()}
    teams = _team_kort(_team_namen(db))
    geheugen = _Toetsgeheugen(_toets_map(db))
    leer = geheugen.leer(berekening)
    tellingen = sorted({(r["einde"], r["tid"]) for r in rijen})
    uitkomst = []
    try:
        for nummer, (einde, tid) in enumerate(tellingen):
            if nummer < TERUGBLIK_MIN_EERDERE_TELLINGEN or (alleen_laatste and nummer != len(tellingen) - 1):
                continue
            trein = [r for r in rijen if r["einde"] < einde]
            for r in trein:
                r["w"] = _gewicht(r["einde"], einde)
            toets = [r for r in rijen if r["tid"] == tid and not r.get("leeg")]  # zie model.toets_tellingen
            effecten = leer(trein, einde)
            snelheid = _snelheden(trein, effecten)
            producten = []
            for r in toets:
                if r["pid"] not in snelheid:
                    continue
                naam, eenheid = namen.get(r["pid"], ("?", ""))
                producten.append(
                    {"naam": naam, "eenheid": eenheid, "prijs": r["prijs"], "verkocht": r["V"],
                     "verwacht": snelheid[r["pid"]] * drukte(r["b"], effecten, r.get("soort")), "uitverkocht": r["afgekapt"]}
                )
            voorspeld = sum(p["verwacht"] * p["prijs"] for p in producten)
            werkelijk = sum(p["verkocht"] * p["prijs"] for p in producten)
            if voorspeld <= 0 and werkelijk <= 0:
                continue
            starts = [r["start"] for r in toets]
            van = max(set(starts), key=starts.count)  # meestal de telling ervoor
            producten.sort(key=lambda p: -abs(p["verkocht"] - p["verwacht"]) * max(p["prijs"], 0.01))
            uitkomst.append(
                {
                    "van": van,
                    "tot": einde,
                    "voorspeld": voorspeld,
                    "werkelijk": werkelijk,
                    "verschil": werkelijk - voorspeld,
                    "pct": (werkelijk - voorspeld) / voorspeld * 100 if voorspeld > 0 else None,
                    "zonder_geschiedenis": sum(r["V"] * r["prijs"] for r in toets if r["pid"] not in snelheid),
                    "producten": producten[:TERUGBLIK_PRODUCTEN],
                    "dagen": _periode_dagen(van, einde, kalender, teams, evenementen := lees_evenementen(db, van.date(), einde.date())),
                    "heeft_evenement": bool(evenementen),  # dan vraagt 'Was er iets bijzonders?' het niet nog eens
                    "keuzedagen": [
                        {"iso": d.isoformat(), "label": f"{_WEEKDAG[d.weekday()]} {d.day}-{d.month}"}
                        for d in (van.date() + timedelta(days=i) for i in range((einde.date() - van.date()).days + 1))
                    ],
                }
            )
    finally:
        for r in rijen:
            r["w"] = _gewicht(r["einde"], nu)  # gewichten terugzetten
        geheugen.bewaar()
    return uitkomst


def _terugblik_basis(db, nu):
    """(rijen, kalender, het bewaarde model) voor de terugblik, of None zonder tellingen of model."""
    rijen, _tellingen = lees_rijen(db, nu)
    if not rijen:
        return None
    kalender = lees_kalender(
        db, min(r["start"] for r in rijen).date() - timedelta(days=2), nu.date() + timedelta(days=1)
    )
    _voeg_blootstelling_toe(rijen, kalender, nu)
    fit = _bewaard(db, "prognose-fit", nu, (), lambda: _prognose_fit(db, nu), model_vingerafdruk, tijdvak="altijd")
    if not fit.get("beschikbaar"):
        return None
    return rijen, kalender, fit


def _terugblik(db, nu):
    basis = _terugblik_basis(db, nu)
    if basis is None:
        return []
    rijen, kalender, fit = basis
    return list(reversed(_toets_perioden(db, rijen, kalender, nu, fit["model"].get("berekening", "gewoon"))))


def terugblik(db, nu=None):
    """Per telling (nieuwste eerst): welke omzet het model voor die periode voorspelde met alleen de tellingen van
    daarvoor, en wat er werkelijk verkocht is, met de producten waar het het verst naast zat en wat het model van de
    dagen wist (wedstrijden, training, evenementen, het weer). Zo zie je hoe goed de prognose is. Rekent met de
    berekening die de prognose gekozen heeft (zie _kies_berekening). Wordt bewaard tot de telgeschiedenis verandert (zie
    historie_vingerafdruk); de toets per telling blijft ook daarna bewaard (_TOETS)."""
    nu = nu or datetime.now()
    return _bewaard(db, "terugblik", nu, (), lambda: _terugblik(db, nu), historie_vingerafdruk, tijdvak="dag")


def _laatste_periode(db, nu):
    basis = _terugblik_basis(db, nu)
    if basis is None:
        return None
    rijen, kalender, fit = basis
    perioden = _toets_perioden(db, rijen, kalender, nu, fit["model"].get("berekening", "gewoon"), alleen_laatste=True)
    return perioden[0] if perioden else None


def laatste_periode(db, nu=None):
    """Hoe de periode tot de laatste telling ging, voor het overzicht (2.28.0): zoals één telling van terugblik(), of None
    (te weinig tellingen). Alleen de nieuwste telling toetsen kost na de eerste keer bijna niets (_TOETS)."""
    nu = nu or datetime.now()
    return _bewaard(db, "laatste-periode", nu, (), lambda: _laatste_periode(db, nu), historie_vingerafdruk, tijdvak="dag")


def berekening_uitleg(db, nu=None):
    """Welke berekening de prognose gebruikt en hoe ze het allemaal in de terugtoets deden (voor de terugblik), of None.
    Rekent het model zo nodig uit, dus alleen voor iets dat na het laden komt."""
    nu = nu or datetime.now()
    fit = _bewaard(db, "prognose-fit", nu, (), lambda: _prognose_fit(db, nu), model_vingerafdruk, tijdvak="altijd")
    if not fit.get("beschikbaar"):
        return None
    m = fit["model"]
    return {"berekening": m.get("berekening"), "naam": m.get("berekening_naam"), "vergelijking": m.get("vergelijking", {})}


def vat_terugblik_samen(perioden):
    """De middelste afwijking (in %, zonder plus of min), en hoe vaak het binnen 15% zat, te laag of te hoog was."""
    met_pct = [p for p in perioden if p["pct"] is not None]
    if not met_pct:
        return None
    afwijkingen = sorted(abs(p["pct"]) for p in met_pct)
    return {
        "aantal": len(met_pct),
        "mediaan": afwijkingen[len(afwijkingen) // 2],
        "binnen": sum(1 for p in met_pct if abs(p["pct"]) <= 15),
        "meer_verkocht": sum(1 for p in met_pct if p["pct"] > 15),
        "minder_verkocht": sum(1 for p in met_pct if p["pct"] < -15),
    }
