"""Het voorspelmodel, deel 3 (2.29.0): een bedrag per soort dag.

De andere manieren van rekenen (model.py) leren per product een snelheid en daarbovenop tientallen effecten. Daar zijn bij
een kantine die één of twee keer per week telt te weinig tellingen voor. Deze manier is eenvoudiger: elke soort dag (een
trainingsavond, een wedstrijddag in het weekend, een evenement) heeft een bedrag. Na elke telling schuiven de bedragen van
de dagen die erin zaten mee met wat er echt verkocht is. Hoe ver, hangt af van hoe zeker een bedrag is: waar nog weinig van
bekend is schuift ver mee, wat al vaak klopte maar een beetje (een Kalman-filter op de logaritme van de bedragen). Een
verkeerde start is daardoor na een paar tellingen vergeten, en er valt niets in te stellen.

Het bedrag van een dag wordt over de producten verdeeld naar hun aandeel in de verkoop, met per soort product (bier, fris,
mix) een eigen aandeel per soort dag: op een trainingsavond gaat er bier en fris, op een wedstrijddag ook de mix.

Gemeten op de laatste 12 tellingen van 2026 (steeds alleen met wat toen bekend was) zat de omzet er meestal 41% naast, tegen
62% met de gewone berekening, en per product 68% tegen 95%. Of deze manier ook echt gebruikt wordt, beslist de terugtoets
(voorspelling._kies_berekening), net als bij de andere.

De uitkomst heeft de vorm waar de rest van de prognose mee rekent: een snelheid per product maal de drukte van een dag. Een
drukte van 1 is hier een gemiddelde open dag."""

import math
from datetime import timedelta

# De soorten dagen (zie basis.dagsoorten), met hoe ze beginnen ten opzichte van een wedstrijddag in het weekend. Dat telt
# alleen tot er een paar tellingen zijn, en voor een soort dag die nog nooit voorkwam.
START_VERHOUDING = {
    "weekendwedstrijd": 1.0, "extra": 0.25, "avondwedstrijd": 0.4, "trainingsavond": 0.4, "feest": 1.0, "activiteit": 0.3,
    "gewone_dag": 0.5,
}
DAG_NAMEN = {
    "trainingsavond": "Trainingsavond",
    "weekendwedstrijd": "Thuiswedstrijd in het weekend",
    "extra": "Elke volgende thuiswedstrijd op die dag",
    "avondwedstrijd": "Thuiswedstrijd door de week",
    "feest": "Evenement (toernooi, feest, verhuur)",
    "activiteit": "Rustige activiteit (lunch, vergadering)",
    "gewone_dag": "Open dag zonder wedstrijd of training",
}

# Alles op de logaritme, dus 0,4 is ongeveer 40% (van 80 willekeurige waarden hieronder waren er 4 slechter dan de gewone
# berekening: het komt niet op de precieze getallen aan).
TOEVAL = 0.4  # zoveel schommelt de omzet van een periode door toeval
ONZEKER_NIVEAU = 0.8  # hoe onzeker de hoogte van alle bedragen samen in het begin is
ONZEKER_SOORT = 0.8  # en hoe onzeker de verhouding tussen de soorten dagen
VERLOOP_PER_WEEK = 0.15  # zoveel mag een bedrag per week verlopen
# Eén uitzonderlijke telling (een feest dat niemand heeft opgeschreven) telt niet zwaarder dan zoveel keer wat er normaal
# naast kan zitten. In het begin is alles nog onzeker, en dan mag een bedrag juist wel ver opschuiven.
MAX_SCHOK = 3.0
MIN_PERIODES = 3
PATROON_VOORKENNIS = 0.5  # gemiddelde dagen met het gewone aandeel waar het patroon van een soort product mee begint
# Een product begint met één gemiddelde dag zonder verkoop: anders geeft één fles in een stille week meteen een verwachting
# van tien flessen. Bij een product met een paar weken geschiedenis maakt het niets meer uit.
VOORZICHTIG = 1.0
# Was een product op, dan zegt 'niets verkocht' niets over de vraag. Blijft het langer weg dan dit, dan wordt het blijkbaar
# niet meer gehaald en zakt de verwachting vanzelf.
GEDULD = timedelta(days=21)
_PATROON_RONDES = 8
_SOORTEN = tuple(START_VERHOUDING)


def _periodes(rijen):
    """De tellingen van (bijna) alles, oudste eerst: [(einde, {soort dag: aantal}, [(rij, deel)], gewicht, open dagen, {soort
    dag: hoe vaak hij voorkwam})]. Een product dat een telling oversloeg, heeft een langere periode: daarvan telt het deel dat
    bij deze telling hoort. Een feest met veel mensen telt in het aantal voor meer dan één (zie basis.grootte_gewicht)."""
    per_telling, bekend, uit = {}, set(), []
    for r in rijen:
        per_telling.setdefault((r["einde"], r["tid"]), []).append(r)
    for (einde, _tid), lijst in sorted(per_telling.items(), key=lambda x: x[0]):
        bekend |= {r["pid"] for r in lijst}
        if len(lijst) < 0.5 * len(bekend):
            continue  # een losse telling van een paar producten zegt niets over de omzet van een dag
        starts = [r["start"] for r in lijst]
        hoofd = next(r for r in lijst if r["start"] == max(set(starts), key=starts.count))
        dagen = hoofd["b"]["D"]
        if dagen <= 1e-9 or not hoofd["b"].get("K"):
            continue
        uit.append((einde, hoofd["b"]["K"], [(r, min(1.0, dagen / r["b"]["D"])) for r in lijst], hoofd["w"], dagen,
                    hoofd["b"].get("N") or hoofd["b"]["K"]))
    return uit


def leer_bedragen(periodes):
    """{soort dag: bedrag} uit [(einde, {soort dag: aantal}, omzet)], oudste eerst. Elke periode geeft één vergelijking: de
    som van de bedragen van de dagen die erin zaten is de omzet. Wat het scheelt, wordt over die bedragen verdeeld naar hoe
    onzeker ze zijn en hoe groot hun deel in de som is. None zonder bruikbare periode."""
    n = range(len(_SOORTEN))
    log_bedrag = onzeker = vorige = None
    for einde, dagen, omzet in periodes:
        x = [dagen.get(soort, 0.0) for soort in _SOORTEN]
        omzet = max(omzet, 1.0)
        if log_bedrag is None:
            samen = sum(START_VERHOUDING[soort] * aantal for soort, aantal in zip(_SOORTEN, x))
            if samen <= 1e-9:
                continue
            log_bedrag = [math.log(START_VERHOUDING[soort] * omzet / samen) for soort in _SOORTEN]
            onzeker = [[ONZEKER_NIVEAU ** 2 + (ONZEKER_SOORT ** 2 if i == j else 0.0) for j in n] for i in n]
        else:
            weken = max(0.1, (einde - vorige).total_seconds() / (7 * 86400))
            for i in n:
                onzeker[i][i] += VERLOOP_PER_WEEK ** 2 * weken
        vorige = einde
        voor, gewicht = list(log_bedrag), None
        for _ in range(3):  # de som van machten is niet recht: een paar rondes rond het nieuwe punt
            bedrag = [math.exp(w) for w in log_bedrag]
            verwacht = sum(b * a for b, a in zip(bedrag, x))
            if verwacht <= 1e-9:
                gewicht = None
                break
            deel = [b * a / verwacht for b, a in zip(bedrag, x)]
            spreiding = [sum(onzeker[i][j] * deel[j] for j in n) for i in n]
            variantie = sum(deel[j] * spreiding[j] for j in n) + TOEVAL ** 2
            gewicht = [s / variantie for s in spreiding]
            grens = MAX_SCHOK * math.sqrt(variantie)
            schok = math.log(omzet / verwacht) - sum(deel[i] * (voor[i] - log_bedrag[i]) for i in n)
            schok = max(-grens, min(grens, schok))
            log_bedrag = [voor[i] + gewicht[i] * schok for i in n]
        if gewicht:
            onzeker = [[onzeker[i][j] - gewicht[i] * spreiding[j] for j in n] for i in n]
    if log_bedrag is None:
        return None
    return {soort: math.exp(w) for soort, w in zip(_SOORTEN, log_bedrag)}


def _aandelen(periodes, omzet, bedragen, gemiddelde_dag):
    """(snelheid per product op een gemiddelde open dag, {soort product: {soort dag: factor}}): hoe de verkoop over de
    producten verdeeld is. De factor zegt hoeveel keer zijn gewone aandeel een soort product op zo'n dag heeft."""
    per_product, laatst_er = {}, {}
    for (einde, dagen, lijst, gewicht, _open, _keer), bedrag in zip(periodes, omzet):
        delen = {soort: bedragen[soort] * aantal for soort, aantal in dagen.items()}
        samen = sum(delen.values()) or 1.0
        delen = {soort: bedrag * deel / samen for soort, deel in delen.items()}  # de echte omzet, verdeeld over de dagen
        for r, f in lijst:
            pid = r["pid"]
            if not r.get("leeg"):
                laatst_er[pid] = einde
            elif pid in laatst_er and einde - laatst_er[pid] <= GEDULD:
                continue  # pas op: zie GEDULD
            per_product.setdefault(pid, []).append((gewicht, r["V"] * f, r["prijs"], delen, bedrag, r))
    snelheid, regels = {}, []
    for pid, lijst in per_product.items():
        goed = [x for x in lijst if not x[5]["afgekapt"]] or lijst  # uitverkocht: de vraag was hoger dan de verkoop
        noemer = VOORZICHTIG + sum(w * bedrag / gemiddelde_dag for w, _v, _p, _d, bedrag, _r in goed)
        snelheid[pid] = sum(w * v for w, v, _p, _d, _b, _r in goed) / noemer
        soort = goed[-1][5].get("soort") or ""
        for w, v, prijs, delen, _bedrag, _r in goed:
            if snelheid[pid] > 0 and prijs > 0:
                regels.append((soort, w, v * prijs, {k: d * snelheid[pid] * prijs / gemiddelde_dag for k, d in delen.items()}))
    # Het patroon per soort product: wat er verkocht is, verdeeld over de dagen naar wat er op zo'n dag verwacht werd, en
    # dat een paar keer. Het begint bij 1 (geen verschil) en blijft daar in de buurt zolang er weinig van bekend is.
    gewoon_aandeel = {}
    for pid, lijst in per_product.items():
        soort = lijst[-1][5].get("soort") or ""
        gewoon_aandeel[soort] = gewoon_aandeel.get(soort, 0.0) + snelheid[pid] * lijst[-1][2]
    patroon = {soort: dict.fromkeys(_SOORTEN, 1.0) for soort in gewoon_aandeel}
    for _ in range(_PATROON_RONDES):
        teller = {soort: dict.fromkeys(_SOORTEN, 0.0) for soort in patroon}
        noemer = {soort: dict.fromkeys(_SOORTEN, 0.0) for soort in patroon}
        for soort, w, verkocht, verwacht in regels:
            nu = {k: e * patroon[soort][k] for k, e in verwacht.items()}
            samen = sum(nu.values())
            for k, e in verwacht.items():
                teller[soort][k] += w * verkocht * nu[k] / samen if samen > 1e-12 else 0.0
                noemer[soort][k] += w * e
        for soort in patroon:
            begin = PATROON_VOORKENNIS * gewoon_aandeel[soort]
            if begin > 0:
                patroon[soort] = {k: (teller[soort][k] + begin) / (noemer[soort][k] + begin) for k in _SOORTEN}
    return snelheid, patroon


def leer(rijen):
    """Leert de bedragen uit de rijen van model.lees_rijen (met de blootstelling erbij). Geeft de 'effecten' van deze
    manier, of None met te weinig tellingen:
      "dagen": {soort product: {soort dag: drukte}} (None = alles samen; 1 = een gemiddelde open dag), zie basis.drukte
      "snelheid": {product: verkoop op een gemiddelde open dag}, zie model._snelheden
      "bedragen": {soort dag: euro} en "gezien": {soort dag: hoeveel dagen in de tellingen}, voor de uitleg."""
    periodes = _periodes(rijen)
    if len(periodes) < MIN_PERIODES:
        return None
    omzet = [sum(r["V"] * r["prijs"] * f for r, f in lijst) for _e, _d, lijst, _w, _o, _k in periodes]
    bedragen = leer_bedragen([(p[0], p[1], bedrag) for p, bedrag in zip(periodes, omzet)])
    gemiddelde_dag = (sum(p[3] * bedrag for p, bedrag in zip(periodes, omzet)) / sum(p[3] * p[4] for p in periodes))
    if bedragen is None or gemiddelde_dag <= 0:
        return None
    snelheid, patroon = _aandelen(periodes, omzet, bedragen, gemiddelde_dag)
    # Samen moeten de producten van de laatste telling precies het bedrag van de dag geven: een product dat er niet meer is
    # (of er net bij kwam) verschuift anders het totaal.
    prijzen = {r["pid"]: (r["prijs"], r.get("soort") or "") for r, _f in periodes[-1][2]}
    dagen = {None: {k: bedragen[k] / gemiddelde_dag for k in _SOORTEN}}
    samen = {k: sum(snelheid.get(pid, 0.0) * prijs * patroon[soort][k] for pid, (prijs, soort) in prijzen.items() if soort in patroon)
             / gemiddelde_dag for k in _SOORTEN}
    for soort, factor in patroon.items():
        dagen[soort] = {k: dagen[None][k] * factor[k] / (samen[k] if samen[k] > 1e-9 else 1.0) for k in _SOORTEN}
    gezien = {k: sum(p[5].get(k, 0.0) for p in periodes) for k in _SOORTEN}
    return {"dagen": dagen, "snelheid": snelheid, "bedragen": bedragen, "gezien": gezien}


def uitleg(effecten):
    """[{"sleutel", "naam", "bedrag", "gezien"}] voor op de prognosepagina: de soorten dagen die voorkwamen eerst."""
    regels = [
        {"sleutel": k, "naam": DAG_NAMEN[k], "bedrag": effecten["bedragen"][k], "gezien": round(effecten["gezien"][k])}
        for k in DAG_NAMEN
    ]
    return [r for r in regels if r["gezien"]] + [r for r in regels if not r["gezien"]]
