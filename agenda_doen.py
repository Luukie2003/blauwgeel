"""Wat je wanneer moet doen, voor de kalender op Start > Agenda (2.35.0). De rest van de kalender (activiteiten.py) zegt wat er in de
kantine gebeurt; dit wat er voor die dag geregeld moet zijn:

- het laatste moment waarop je kunt bestellen voor een feest dat komt, zolang dat op de pagina van dat feest nog open staat;
- hetzelfde om na een sluitperiode (de winterstop) weer open te gaan;
- de open taken met een einddatum: je eigen taken, en voor een beheerder ook die van anderen.

De gewone besteldagen staan er niet op: die zijn elke week, en de handterminal herinnert daar al aan."""

from datetime import date, datetime

import eigen_taken
import feesten
import sluitperiode
from helpers.tijd import datum_lang

VOORUIT_DAGEN = 26 * 7  # zo ver vooruit: een half jaar, net als de sluitperioden
SOORT_BESTELLEN = eigen_taken.SOORT_PRESET + "bestelling_plaatsen"


def _en(delen):
    return " en ".join(filter(None, [", ".join(delen[:-1]), delen[-1]])) if delen else ""


def _bij(momenten):
    """'bij Groothandel (voor 12:00) en Bierhuis': bij wie je op die dag bestelt, met de tijd als de leverancier die heeft."""
    return "bij " + _en([lev["naam"] + (f" (voor {moment:%H:%M})" if lev["bestellen_voor"] else "") for moment, lev in momenten])


def _per_dag(momenten):
    uit = {}
    for moment, lev in momenten:
        uit.setdefault(moment.date(), []).append((moment, lev))
    return uit


def _bestellen(db, nu, beheerder, met_taak):
    """[(dag, item)] voor de feesten en de herstart. met_taak: {(feest, dag)} waar al een taak voor staat, die telt dan."""
    vandaag, leveranciers, uit = nu.date(), sluitperiode.leveranciers_in_gebruik(db), []
    for feest in feesten.komend(db, vandaag, VOORUIT_DAGEN):
        if feest["besteld_op"] or "bestellen" in feesten.niet_nodig(feest):
            continue
        naar = {"endpoint": "feest_detail", "kwargs": {"evenement_id": feest["id"]}, "anker": "bestellen"} if beheerder else {"endpoint": "bestellijst"}
        for dag, momenten in _per_dag(sluitperiode.laatste_bestelmomenten(leveranciers, feesten.datum_van(feest), nu)).items():
            if (feest["id"], dag) not in met_taak:
                uit.append((dag, {"soort": "bestel", "kort": feest["naam"], "tekst": f"Uiterlijk bestellen voor {feest['naam']}",
                                  "bij": _bij(momenten), **naar}))
    for stop in sluitperiode.herstarts(db, nu, leveranciers):
        naam = stop["naam"].lower()
        for dag, momenten in _per_dag(stop["momenten"]).items():
            uit.append((dag, {"soort": "bestel", "kort": f"na {naam}", "tekst": f"Uiterlijk bestellen om na de {naam} weer open te gaan",
                              "bij": f"{_bij(momenten)}, open vanaf {datum_lang(stop['weer_open'])}", "endpoint": "bestellijst"}))
    return uit


def _taken(db, gebruiker_id, beheerder):
    """[(dag, item, taak)]: de open taken met een einddatum. Is de dag voorbij, dan is hij te laat."""
    uit = []
    for t in eigen_taken.open_taken(db):
        open_voor = [m for m in t["mensen"] if m["afgerond_op"] is None]
        eigen = any(m["id"] == gebruiker_id for m in open_voor)
        if not t["deadline"] or not (eigen or beheerder):
            continue
        anderen = _en([m["naam"] for m in open_voor if m["id"] != gebruiker_id])
        wie = anderen and (f"samen met {anderen}" if eigen else f"voor {anderen}")
        # Een terugkerende taak die nog niet aan de beurt is, kun je nog niet openen (eigen_taken.taken_voor_gebruiker).
        if eigen and not t["gepland"]:
            naar = {"endpoint": "eigen_taak_openen", "kwargs": {"taak_id": t["id"]}, "afronden": None if t["stappen_lijst"] else t["id"]}
        else:
            naar = {"endpoint": "eigen_taken_pagina", "anker": f"taak-{t['id']}"} if beheerder else {}
        uit.append((date.fromisoformat(t["deadline"]), {
            "soort": "bestel" if t["soort"] == SOORT_BESTELLEN else "taak", "kort": t["titel"], "tekst": t["titel"],
            "bij": ", ".join(filter(None, [t["omschrijving"], wie])), "te_laat": t["te_laat"], **naar,
        }, t))
    return uit


def te_doen(db, gebruiker_id=None, beheerder=False, voorraad=False, nu=None):
    """{datum (iso): [wat je dan uiterlijk moet doen]}, voor activiteiten.bouw_dagen: "soort" ('bestel' of 'taak'), "kort" (in een
    vakje van de kalender), "tekst", "bij" (bij wie, voor wie), "te_laat", "endpoint" met "kwargs" en "anker" (waar je het doet,
    None: nergens) en "afronden" (het nummer van een taak die je meteen kunt afvinken). Bestellen is er voor wie de voorraad doet."""
    nu = nu or datetime.now()
    taken = _taken(db, gebruiker_id, beheerder)
    met_taak = {(t["evenement_id"], dag) for dag, item, t in taken if item["soort"] == "bestel"}
    alles = (_bestellen(db, nu, beheerder, met_taak) if voorraad else []) + [(dag, item) for dag, item, _ in taken]
    uit = {}
    for dag, item in alles:
        uit.setdefault(dag.isoformat(), []).append({"te_laat": False, "endpoint": None, "kwargs": {}, "anker": None, "afronden": None, **item})
    return uit
