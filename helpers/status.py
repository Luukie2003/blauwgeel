"""Statuskaarten voor het dashboard en de handterminal."""

from datetime import date, timedelta

import kiosk_tvs
from helpers.kas import bereken_kassa_telling_status
from helpers.producten import bereken_bestellijst_meldingen, bestel_suggesties, onder_minimum
from helpers.tijd import dagen_geleden, datum_lang, vandaag_amsterdam
from helpers.toegang import heeft_sectie_toegang
from helpers.wedstrijden import bereken_komende_thuiswedstrijden

_WEEKDAGEN = ["maandag", "dinsdag", "woensdag", "donderdag", "vrijdag", "zaterdag", "zondag"]


# De producten die in een open bestelling staan (besteld, nog niet binnen).
BESTELD_SQL = """SELECT br.product_id FROM bestelregels br JOIN bestellingen b ON b.id = br.bestelling_id
                 WHERE b.status = 'besteld'"""


def _onder_minimum(db):
    """Hoeveel producten onder hun minimum zitten, ook als ze al besteld zijn, voor het startscherm van de handterminal:
    zonder de keuken (die zet het op de boodschappenlijst, zie keukenbeheer). Rond een winterstop (2.29.0) alleen waar dan
    ook echt iets voor besteld moet worden, zoals op de bestellijst."""
    import sluitperiode

    fasen = sluitperiode.bestelfasen(db)
    return sum(1 for p in onder_minimum(db, zonder_besteld=False)
               if sluitperiode.fase_van(fasen, p) in (None, sluitperiode.HERSTART))


def in_stop(db):
    """De sluitperiode (sluitperiode.bestelfasen) als de kantine nu dicht is en er nog niets hoeft te gebeuren, anders
    None. Dan zijn de vaste klussen niet 'te laat': zodra er voor de herstart besteld kan worden, gelden ze weer."""
    import sluitperiode

    fasen = sluitperiode.bestelfasen(db)
    return fasen if fasen and fasen["dicht"] and fasen["stil"] else None


def dicht_geweest_sinds(db, datum):
    """Is de kantine na deze telling (datum met tijd) niet meer open geweest? Dan is opnieuw tellen niet nodig."""
    import sluitperiode

    return sluitperiode.dicht_sinds(db, datum)


def bereken_laatste_telling_status(db):
    """Status van de laatste voorraadtelling voor het statusblokje op het
    dashboard: groen binnen 7 dagen, rood daarboven (of als er nog nooit
    geteld is). Is de kantine sinds de telling niet open geweest (een
    winterstop), dan is er niets verkocht en blijft hij groen (2.29.0)."""
    laatste = db.execute("SELECT * FROM tellingen ORDER BY datum DESC, id DESC LIMIT 1").fetchone()
    if laatste is None:
        return {"laatste": None, "dagen_geleden": None, "ok": False}
    dagen = dagen_geleden(laatste["datum"])
    return {"laatste": laatste, "dagen_geleden": dagen, "ok": dagen <= 7 or dicht_geweest_sinds(db, laatste["datum"])}


def bereken_bestelling_status(db):
    """Status van het statusblokje 'Bestelling inboeken'. Oranje zolang er
    nog een openstaande bestelling is (besteld, nog niet ontvangen) --
    gaat voor de andere regels. Anders: groen als de laatst ontvangen
    bestelling binnen 7 dagen was, rood daarboven (of als er nog nooit een
    bestelling ontvangen is). In de winterstop "rust": dan hoeft er niets
    besteld te worden (2.29.0)."""
    open_bestelling = db.execute(
        "SELECT * FROM bestellingen WHERE status = 'besteld' ORDER BY aangemaakt_op DESC LIMIT 1"
    ).fetchone()
    if open_bestelling is not None:
        return {"status": "oranje", "tekst": "Nog niet ingeboekt", "laatste_bestelling": open_bestelling}

    laatste_ontvangen = db.execute(
        "SELECT * FROM bestellingen WHERE status = 'ontvangen' ORDER BY ontvangen_op DESC LIMIT 1"
    ).fetchone()
    stop = in_stop(db)
    if stop is not None:
        return {"status": "rust", "tekst": f"{stop['naam']}: nu niets te bestellen", "laatste_bestelling": laatste_ontvangen}
    if laatste_ontvangen is None:
        return {"status": "rood", "tekst": "Nog nooit ontvangen", "laatste_bestelling": None}

    dagen = dagen_geleden(laatste_ontvangen["ontvangen_op"])
    if dagen <= 7:
        status = "groen"
        tekst = f"{dagen} dag{'' if dagen == 1 else 'en'} geleden"
    else:
        status = "rood"
        tekst = "Meer dan 7 dagen niet ontvangen"

    return {"status": status, "tekst": tekst, "laatste_bestelling": laatste_ontvangen}


def bereken_pda_start(db, rol, secties, gebruiker_id=None):
    """Wat het handterminal-startscherm bovenaan laat zien: een paar korte
    regels met wat er nu aandacht nodig heeft. Alleen wat bij de rechten
    van de gebruiker past (voorraad, kassa, keuken), zodat een vrijwilliger
    met alleen keuken-rechten niet ineens voorraadcijfers krijgt."""
    heeft = lambda sectie: heeft_sectie_toegang(rol, secties, sectie)
    uitkomst = {
        "laag": None,
        "open_bestellingen": None,
        "open_facturen": None,
        "telling_status": None,
        "kassa_status": None,
        "bestelling_status": None,
        "frituurvet_status": None,
        "volgende_wedstrijd": None,
        "eigen_taken": _eigen_taken(db, gebruiker_id) if gebruiker_id else [],  # door een beheerder voor jou klaargezet
    }
    if heeft("voorraad"):
        uitkomst["laag"] = _onder_minimum(db)
        uitkomst["open_bestellingen"] = db.execute(
            "SELECT COUNT(*) AS n FROM bestellingen WHERE status = 'besteld'"
        ).fetchone()["n"]
        uitkomst["open_facturen"] = db.execute(
            "SELECT COUNT(*) AS n FROM inboekrondes WHERE status = 'open'"
        ).fetchone()["n"]
        uitkomst["telling_status"] = bereken_laatste_telling_status(db)
        uitkomst["bestelling_status"] = bereken_bestelling_status(db)
        komend = bereken_komende_thuiswedstrijden(db, dagen=7)
        uitkomst["volgende_wedstrijd"] = komend[0] if komend else None
    if heeft("kassa"):
        uitkomst["kassa_status"] = bereken_kassa_telling_status(db)
    if heeft("keuken"):
        uitkomst["frituurvet_status"] = bereken_frituurvet_status(db)
    mededelingen = db.execute(
        """SELECT COUNT(*) AS n, COALESCE(SUM(urgent), 0) AS urgent
           FROM mededelingen WHERE afgehandeld = 0"""
    ).fetchone()
    uitkomst["mededelingen_open"] = mededelingen["n"]
    uitkomst["mededelingen_urgent"] = mededelingen["urgent"]
    return uitkomst


def bereken_frituurvet_status(db):
    """Status van het statusblokje 'Frituurvet': groen zolang de laatste
    vervanging binnen het ingestelde aantal dagen (instellingen tabel,
    standaard 14) valt, rood daarboven of als er nog nooit een vervanging
    is gelogd. In de winterstop wordt er niet gefrituurd: dan blijft het
    groen ("stop"), tot er voor de herstart besteld kan worden (2.29.0)."""
    interval = db.execute(
        "SELECT frituurvet_interval_dagen FROM instellingen WHERE id = 1"
    ).fetchone()["frituurvet_interval_dagen"]
    laatste = db.execute(
        "SELECT * FROM frituurvet_vervangingen ORDER BY datum DESC, id DESC LIMIT 1"
    ).fetchone()
    stop = in_stop(db)
    if laatste is None:
        return {"laatste": None, "dagen_geleden": None, "interval": interval, "ok": stop is not None, "stop": stop is not None}
    dagen = dagen_geleden(laatste["datum"])
    return {
        "laatste": laatste,
        "dagen_geleden": dagen,
        "interval": interval,
        "ok": dagen <= interval or stop is not None,
        "stop": dagen > interval and stop is not None,
    }


def _taak(titel, detail, endpoint, urgent=False, **kwargs):
    return {"titel": titel, "detail": detail, "endpoint": endpoint, "kwargs": kwargs, "urgent": urgent}


def _eigen_taken(db, gebruiker_id):
    """De taken die een beheerder voor deze persoon heeft toegevoegd (zie eigen_taken.py)."""
    from eigen_taken import taken_voor_gebruiker

    uitkomst = []
    for t in taken_voor_gebruiker(db, gebruiker_id):
        anderen = [m["naam"] for m in t["mensen"] if m["id"] != gebruiker_id]
        delen = [t["omschrijving"]] if t["omschrijving"] else []
        if t["stappen_lijst"]:
            delen.append(f"{len(t['mijn_afgevinkt'])} van {len(t['stappen_lijst'])} stappen")
        if anderen:
            delen.append(f"Samen met {', '.join(anderen)}")
        if t["deadline"]:
            delen.append(f"Uiterlijk {t['deadline'][8:10]}-{t['deadline'][5:7]}" + (" (te laat)" if t["te_laat"] else ""))
        uitkomst.append(
            {
                **_taak(t["titel"], " · ".join(delen) or f"Toegevoegd door {t['aangemaakt_door'] or 'een beheerder'}",
                        "eigen_taak_openen", urgent=t["te_laat"], taak_id=t["id"]),
                "taak_id": t["id"],
                "doel": t["doel"]["endpoint"] if t["doel"] else None,
                "stappen": len(t["stappen_lijst"]),
            }
        )
    return uitkomst


def bouw_taken(db, rol, secties, gebruiker_id=None, systeembeheerder=False):
    """De lijst "Wat moet er nu?" bovenaan het dashboard: alleen dingen die nu echt aandacht nodig
    hebben, en alleen wat bij de rechten van het account past -- een vrijwilliger met alleen keuken
    ziet dus alleen het frituurvet en het prikbord. Dringende dingen staan bovenaan. Technische
    meldingen (serverfouten, een volle opslag) krijgt alleen de systeembeheerder: het account dat
    eigenaar is (zie noodstop.py), niet elke beheerder.

    Elke taak is {"titel", "detail", "endpoint", "kwargs", "urgent"}; de pagina maakt er een link van."""
    heeft = lambda sectie: heeft_sectie_toegang(rol, secties, sectie)
    taken = _eigen_taken(db, gebruiker_id) if gebruiker_id else []

    if heeft("voorraad"):
        telling = bereken_laatste_telling_status(db)
        if telling["laatste"] is None:
            taken.append(_taak("Voorraad tellen", "Er is nog nooit geteld", "tellen", urgent=True))
        elif not telling["ok"]:
            taken.append(
                _taak("Voorraad tellen", f"De laatste telling is {telling['dagen_geleden']} dagen geleden", "tellen", urgent=True)
            )
        bestelling = bereken_bestelling_status(db)
        if bestelling["status"] == "oranje":
            taken.append(_taak("Bestelling inboeken", "Er staat een bestelling open: boek 'm in zodra de levering binnen is", "bestellijst"))
        # Alleen wat nog niet besteld is (2.28.0), en rond een winterstop alleen wat dan nodig is (2.29.0).
        laag = len(bestel_suggesties(db))
        if laag:
            taken.append(
                _taak(
                    f"{laag} {'product' if laag == 1 else 'producten'} onder het minimum",
                    "Nog niet besteld: kijk of er besteld moet worden",
                    "bestellijst",
                    urgent=laag >= 5,
                )
            )
        # Vaste besteldag van een leverancier (zie leveranciers.py) en er is iets onder het minimum.
        import sluitperiode
        from leveranciers import vandaag_bestellen

        fasen = sluitperiode.bestelfasen(db)
        for lev, aantal, fase in vandaag_bestellen(db, vandaag_amsterdam(), fasen):
            detail = f"Vóór {lev['bestellen_voor']} · " if lev["bestellen_voor"] else ""
            if fase == sluitperiode.VOOR:
                # De laatste keer voor de stop: het plan rekent uit wat er nog bij moet, zonder het minimum.
                detail += f"de laatste levering vóór de {fasen['naam'].lower()}: kijk wat er nog bij moet"
            else:
                detail += f"{aantal} {'product' if aantal == 1 else 'producten'} onder het minimum"
                if fase == sluitperiode.HERSTART:
                    detail += f", voor de herstart op {datum_lang(fasen['periode']['eerste_open'])}"
            taken.append(_taak(f"Vandaag bestellen bij {lev['naam']}", detail,
                               "prognose_stop" if fase == sluitperiode.VOOR else "bestellijst", urgent=True))
        # Evenementen in de komende 7 dagen (zie Start > Agenda), en voor een beheerder twee weken vooruit wat er
        # nog moet gebeuren voor een feest dat bij Start > Feesten is klaargezet (2.30.0).
        import feesten
        from evenementen import voor_tekst

        vandaag = vandaag_amsterdam()
        for e in db.execute(
            "SELECT * FROM evenementen WHERE datum >= ? AND datum <= ? ORDER BY datum, id LIMIT 5",
            (vandaag.isoformat(), (vandaag + timedelta(days=feesten.BESTEL_DAGEN)).isoformat()),
        ).fetchall():
            dag = date.fromisoformat(e["datum"])
            wanneer = "vandaag" if dag == vandaag else "morgen" if dag == vandaag + timedelta(days=1) else (
                f"{_WEEKDAGEN[dag.weekday()]} {dag.day}-{dag.month}"
            )
            if rol == "beheerder" and e["soort"] != "rustig":
                klaargezet = feesten.is_klaargezet(db, e)
                open_ = feesten.nog_te_doen(db, e) if klaargezet else None
                if open_ or (dag - vandaag).days <= 7:
                    taken.append(_taak(
                        f"{e['naam']} {wanneer}",
                        f"Nog te doen: {open_}" if open_ else "Alles staat klaar" if klaargezet
                        else "Zet de dia's, de bardienst en de bestelling klaar",
                        "feest_detail", urgent=bool(open_) and (dag - vandaag).days <= 2, evenement_id=e["id"],
                    ))
                continue
            if (dag - vandaag).days > 7:
                continue
            taken.append(
                _taak(
                    f"{e['naam']} {wanneer}",
                    ("Rustige activiteit" if e["soort"] == "rustig" else "Evenement")
                    + (f" {voor_tekst(e['groep'])}" if e["groep"] and e["groep"].lower() not in e["naam"].lower() else "")
                    + ": telt mee in de prognose",
                    "agenda",
                )
            )
        meldingen = bereken_bestellijst_meldingen(db)
        aantal_meldingen = len(meldingen["producten"]) + len(meldingen["teksten"])
        if aantal_meldingen:
            taken.append(
                _taak(
                    f"{aantal_meldingen} {'melding' if aantal_meldingen == 1 else 'meldingen'} voor de bestellijst",
                    "Via een QR-code of verbruiksvoorwerp gemeld",
                    "bestellijst",
                )
            )

    if heeft("kassa"):
        kassa = bereken_kassa_telling_status(db)
        if kassa["status"] == "oranje":
            taken.append(
                _taak(
                    "Kassatelling afronden",
                    "Er staat een telling open die nog niet is goedgekeurd",
                    "kassa_telling_detail",
                    telling_id=kassa["laatste_kassatelling"]["id"],
                )
            )
        elif kassa["status"] == "rood":
            taken.append(_taak("Kassa tellen", kassa["tekst"], "kassa_tellen", urgent=True))

    if heeft("keuken"):
        vet = bereken_frituurvet_status(db)
        if not vet["ok"]:
            detail = (
                "Het is nog nooit vervangen"
                if vet["laatste"] is None
                else f"Laatst vervangen {vet['dagen_geleden']} dagen geleden (elke {vet['interval']} dagen)"
            )
            taken.append(_taak("Frituurvet vervangen", detail, "keuken_voorraad"))

    if heeft("club_van_20"):
        aanmeldingen = db.execute(
            "SELECT COUNT(*) AS n FROM club_van_20_aanmeldingen WHERE status = 'nieuw'"
        ).fetchone()["n"]
        if aanmeldingen:
            taken.append(
                _taak(
                    f"{aanmeldingen} {'aanmelding' if aanmeldingen == 1 else 'aanmeldingen'} Club van 20",
                    "Wachten op goedkeuring",
                    "club_van_20_aanmeldingen",
                )
            )

    if heeft("kantine_tv"):
        # Een gekoppelde tv die uit staat terwijl er bardienst is (zie kiosk_tvs.py).
        uit = kiosk_tvs.uit_tijdens_bardienst(db)
        if uit:
            namen = ", ".join(f"'{tv['naam']}'" for tv in uit)
            taken.append(
                _taak(
                    f"Tv {namen} {'staat' if len(uit) == 1 else 'staan'} uit",
                    "Er is nu bardienst. Kijk of de tv aan staat en verbinding heeft",
                    "kiosk_hub",
                    urgent=True,
                    _anchor="tvs",
                )
            )

    if systeembeheerder:
        import taakstatus
        from foutenlog import recente_open_fouten
        from opslag import groottetekst, laatst_gemeten

        # Een geplande taak (agenda, weer, ...) die twee keer is mislukt of niet meer draait: één kleine tabel lezen.
        stil = taakstatus.problemen(db)
        if len(stil) == 1:
            detail = stil[0]["melding"] or "Kijk bij Systeemstatus wat er misgaat"
            taken.append(
                _taak(
                    f"{stil[0]['naam']}: {stil[0]['tekst'].lower()}",
                    detail if len(detail) <= 140 else detail[:139] + "…",
                    "systeemstatus",
                )
            )
        elif stil:
            taken.append(
                _taak(
                    f"{len(stil)} geplande taken met een probleem",
                    ", ".join(t["naam"] for t in stil),
                    "systeemstatus",
                )
            )

        fouten = recente_open_fouten(db)
        if fouten:
            taken.append(
                _taak(
                    f"{fouten} {'foutmelding' if fouten == 1 else 'foutmeldingen'} deze week",
                    "Iemand kreeg een foutpagina: kijk wat er misging",
                    "fouten_lijst",
                )
            )

        opslag = laatst_gemeten(db)  # de bewaarde meting: het dashboard loopt zelf nooit alle bestanden langs
        if opslag and opslag["niveau"] != "ok":
            taken.append(
                _taak(
                    f"Opslag voor {opslag['percentage']:.0f}% vol",
                    f"{groottetekst(opslag['totaal'])} in gebruik (gemeten {opslag['gemeten_op'][8:10]}-{opslag['gemeten_op'][5:7]}): "
                    "kijk wat de meeste ruimte inneemt",
                    "opslag_pagina",
                    urgent=opslag["niveau"] == "kritiek",
                )
            )

    prikbord = db.execute(
        "SELECT COUNT(*) AS n, COALESCE(SUM(urgent), 0) AS urgent FROM mededelingen WHERE afgehandeld = 0"
    ).fetchone()
    if prikbord["urgent"]:
        taken.append(
            _taak(
                f"Prikbord: {prikbord['urgent']} urgent{'e mededeling' if prikbord['urgent'] == 1 else 'e mededelingen'}",
                "Lees ze en handel ze af",
                "bijzonderheden",
                urgent=True,
            )
        )
    elif prikbord["n"]:
        taken.append(
            _taak(f"Prikbord: {prikbord['n']} open {'mededeling' if prikbord['n'] == 1 else 'mededelingen'}", "Niets urgents", "bijzonderheden")
        )

    taken.sort(key=lambda t: not t["urgent"])  # dringend eerst, verder de volgorde van hierboven
    return taken
