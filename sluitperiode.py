"""Het plan voor een sluitperiode (Bestellen > Prognose > Winterstop): wat er vóór de stop nog besteld moet worden, wat er
blijft liggen en dus beter eerst op kan, en wat er nodig is om weer open te gaan.

Een sluitperiode is een reeks van minstens MIN_DAGEN dagen waarop de kantine dicht is (zie voorspelling.lees_kalender: de
verkoopdagen, de thuiswedstrijden, de evenementen en de uitzonderingen). Het rekent met wat er nu waarschijnlijk ligt, met
wat onderweg is en met de verwachte verkoop uit het voorspelmodel. Een minimum telt vóór de stop niet mee: daarvoor bestel
je niet nog even bij.

De rest van de site weet het ook (2.29.0): bestelfasen() zegt per leverancier of er rond de stop iets te bestellen valt.
De bestellijst (helpers.bestel_suggesties), het besteladvies (bestelvoorstel), de herinneringen in de handterminal-app en
de taken op het overzicht (helpers.status) houden zich daaraan."""

import math
from datetime import date, datetime, time, timedelta

from flask import g, has_request_context, request

import bestelvoorstel
from helpers.producten import besteleenheid_factor, besteleenheid_naam, inkoop_per_stuk
from helpers.tijd import datum_lang
from productkaart import KEUKEN_CATEGORIE
from voorspelling import lees_kalender, verwacht_tussen, verwachte_verkoop_sinds_telling, verwachte_voorraad
from voorspelling.basis import DAG_BEGIN_UUR

MIN_DAGEN = 14
WEKEN_VOORUIT = 26
HERSTART_DAGEN = 14  # wat er nodig is voor de eerste twee weken na de stop
HERSTART_VOORAF_DAGEN = 10  # zo lang van tevoren staat op zijn laatst op de bestellijst wat er voor de herstart nodig is
TERUG_DAGEN = 120  # zo ver terug zoekt perioden() het begin van een stop waar we al in zitten
VOORUIT_DAGEN = 35  # een stop die verder weg is, speelt bij het bestellen nog geen rol
MAX_HORIZON_DAGEN = 28  # verder kijkt de prognose niet vooruit

VOOR, STIL, HERSTART = "voor", "stil", "herstart"  # zie bestelfasen


def perioden(db, vandaag, met_feesten=True):
    """De sluitperioden van het komende half jaar: [{"van", "tot" (eerste en laatste dichte dag), "dagen", "laatste_open"
    (None: de kantine is nu al dicht), "eerste_open"}]. Waar nog geen dag bekend is waarop hij weer opengaat, valt niets te
    plannen: die staat er niet bij. Zijn we er al in, dan telt de hele stop en niet alleen wat er nog van over is: anders
    verdween hij in de laatste twee weken, juist als er voor de herstart besteld moet worden.
    met_feesten=False: een dag die alleen open is omdat er een evenement is, telt als dicht (zie herstarts)."""
    eind = vandaag + timedelta(weeks=WEKEN_VOORUIT)
    kalender = lees_kalender(db, vandaag - timedelta(days=TERUG_DAGEN), eind)
    open_dagen = sorted(d for d, k in kalender.items() if k["open"] and (met_feesten or not k["alleen_evenement"]))
    vorige = max((d for d in open_dagen if d < vandaag), default=vandaag - timedelta(days=1))
    uit = []
    for dag in (d for d in open_dagen if d >= vandaag):
        dicht = (dag - vorige).days - 1
        if dicht >= MIN_DAGEN and dag > vandaag:  # vandaag weer open: dan is hij voorbij
            uit.append({"van": vorige + timedelta(days=1), "tot": dag - timedelta(days=1), "dagen": dicht,
                        "laatste_open": vorige if vorige >= vandaag else None, "eerste_open": dag})
        vorige = dag
    return uit


def laatste_bestelmoment(lev, voor, nu):
    """Het laatste bestelmoment bij deze leverancier waarvan de levering er uiterlijk op 'voor' (date) is, of None."""
    # Er is elke week een bestelmoment, dus het laatste ligt nooit verder terug dan een week plus de levertijd.
    uit, vanaf = None, max(nu, datetime.combine(voor - timedelta(days=max(0, lev["levertijd_dagen"] or 0) + 8), time(0)))
    while (p := bestelvoorstel.bestelperiode(lev, vanaf)) is not None and p["levering"] <= voor:
        uit, vanaf = p["uiterst"], p["uiterst"] + timedelta(minutes=1)
    return uit


def leveranciers_in_gebruik(db):
    """De leveranciers waar ook echt iets vandaan komt (zonder de keuken, die doet boodschappen)."""
    return db.execute(
        """SELECT * FROM leveranciers WHERE actief = 1 AND id IN
           (SELECT leverancier_id FROM producten WHERE actief = 1 AND categorie != ?) ORDER BY naam COLLATE NOCASE""", (KEUKEN_CATEGORIE,)
    ).fetchall()


def laatste_bestelmomenten(leveranciers, voor, nu):
    """[(moment, leverancier)], het eerste bovenaan: per leverancier het laatste bestelmoment waarvan de levering er uiterlijk op
    'voor' is. Wie geen vaste besteldagen heeft, of bij wie het niet meer op tijd kan, staat er niet bij."""
    momenten = [(laatste_bestelmoment(lev, voor, nu), lev) for lev in leveranciers]
    return sorted(((m, lev) for m, lev in momenten if m), key=lambda x: x[0])


def herstarts(db, nu, leveranciers):
    """Wanneer je uiterlijk bestelt om na een sluitperiode weer open te gaan, voor de kalender: [{"naam", "weer_open" (date),
    "momenten" (zie laatste_bestelmomenten)}]. Een feest midden in de stop telt hier niet als opengaan: daar bestel je apart
    voor. Heb je bij een leverancier al besteld nadat het vorige bestelmoment voorbij was, dan is dat voor de herstart."""
    if not db.execute("SELECT 1 FROM verkoop_uitzonderingen WHERE open = 0 AND datum >= ? LIMIT 1", (nu.date().isoformat(),)).fetchone():
        return []
    uit = []
    for periode in perioden(db, nu.date(), met_feesten=False):
        momenten = [
            (moment, lev) for moment, lev in laatste_bestelmomenten(leveranciers, periode["eerste_open"], nu)
            if not db.execute("SELECT 1 FROM bestellingen WHERE leverancier_id = ? AND aangemaakt_op >= ? LIMIT 1",
                              (lev["id"], _herstart_vanaf(lev, periode, nu)[0].strftime("%Y-%m-%d %H:%M"))).fetchone()
        ]
        uit.append({"naam": naam(periode), "weer_open": periode["eerste_open"], "momenten": momenten})
    return uit


def naam(periode):
    """'Winterstop', 'Zomerstop' of 'Sluitperiode', naar de maand waarin hij begint."""
    maand = periode["van"].month
    return "Winterstop" if maand in (11, 12, 1, 2) else "Zomerstop" if maand in (5, 6, 7, 8) else "Sluitperiode"


# ---------------------------------------------------------------------------
# Wat betekent de stop voor het bestellen van nu?
# ---------------------------------------------------------------------------


def _herstart_vanaf(lev, periode, nu):
    """(vanaf, laatste): vanaf wanneer (datetime) je bij deze leverancier voor de herstart bestelt, en het laatste
    bestelmoment waarvan de levering nog op tijd is (None zonder besteldagen). Dat is zodra het vorige bestelmoment voorbij
    is: eerder bestellen hoeft niet, want daarna kan het nog een keer. Op zijn laatst HERSTART_VOORAF_DAGEN van tevoren."""
    uiterlijk = datetime.combine(periode["eerste_open"] - timedelta(days=HERSTART_VOORAF_DAGEN), time(0))
    laatste = laatste_bestelmoment(lev, periode["eerste_open"], nu) if lev is not None else None
    if laatste is None:
        return uiterlijk, None
    return min(uiterlijk, bestelvoorstel.vorig_bestelmoment(lev, laatste)), laatste


def _fase(lev, periode, nu):
    """De fase van één leverancier (of None: een product zonder leverancier) rond deze periode, zie bestelfasen."""
    levering = bestelvoorstel.bestelperiode(lev, nu)
    if levering is None:  # geen vaste besteldagen: je bestelt wanneer je wilt, met een week vooruit
        voor_de_stop = periode["laatste_open"] is not None
        laatste_keer = (periode["van"] - nu.date()).days <= bestelvoorstel.STANDAARD_DAGEN
    else:
        voor_de_stop = levering["levering"] < periode["van"]
        laatste_keer = levering["volgende_levering"] >= periode["van"]
    if voor_de_stop:
        return VOOR if laatste_keer else None
    return HERSTART if nu >= _herstart_vanaf(lev, periode, nu)[0] else STIL


def _fase_en_stop(lev, stops, nu):
    """(fase, de sluitperiode waar die bij hoort) bij deze leverancier, of (None, None). Gaat de kantine maar even open
    tussen twee stops (een nieuwjaarsreceptie), dan gaat de volgende stop voor: voor die ene dag hoeft niet alles tot het
    minimum aangevuld te worden, en wat pas daarna binnenkomt, is weer voor niets."""
    for i, periode in enumerate(stops[:2]):
        fase = _fase(lev, periode, nu)
        if fase == HERSTART and i + 1 < len(stops):
            later = _fase(lev, stops[i + 1], nu)
            if later is not None:
                return later, stops[i + 1]
        if fase is not None:
            return fase, periode
    return None, None


def fase_voor(lev, stops, nu):
    """De fase bij deze leverancier (None: gewoon), met de sluitperioden van perioden()."""
    return _fase_en_stop(lev, stops, nu)[0]


def _speelt_er_een(db, vandaag):
    """Staat er de komende tijd een dichte dag in de uitzonderingen? Zonder die is er geen sluitperiode (er is altijd
    minstens één vaste verkoopdag per week), en dan hoeft de kalender niet gelezen te worden."""
    rij = db.execute(
        "SELECT MIN(datum) FROM verkoop_uitzonderingen WHERE open = 0 AND datum >= ?", (vandaag.isoformat(),)
    ).fetchone()
    return bool(rij[0]) and date.fromisoformat(rij[0]) <= vandaag + timedelta(days=VOORUIT_DAGEN)


def bestelfasen(db, nu=None):
    """Hoe het bestellen ervoor staat rond een sluitperiode; None als er geen speelt. Per leverancier, want elk heeft zijn
    eigen besteldagen:

    - "voor": de eerstvolgende bestelling is de laatste die vóór de stop binnenkomt. Het minimum telt niet mee, alleen wat
      er tot de stop verwacht wordt.
    - "stil": wat je nu bestelt, komt binnen terwijl de kantine dicht is, en voor de herstart kan het later ook nog.
    - "herstart": bestellen om weer open te gaan: genoeg voor de eerste twee weken (HERSTART_DAGEN), en het minimum.
    - None: gewoon.

    {"periode", "naam", "dicht" (de kantine is nu dicht), "weer_open" (date: de eerstvolgende dag open), "fasen"
    ({leverancier_id: fase}, None: zonder leverancier), "stil" (nergens iets te bestellen), "vanaf" (date: vanaf dan staat
    op de bestellijst wat er voor de herstart nodig is), "uiterlijk" ([(leverancier, 'di 19-01 23:00')] voor de herstart),
    "horizon" (dagen vooruit voor de herstart)}. "periode" is de stop waar het bestellen van nu over gaat.
    Binnen een verzoek wordt het één keer uitgerekend."""
    if nu is None and has_request_context():
        verzoek = request._get_current_object()
        if g.get("bestelfasen", (None,))[0] is not verzoek:
            g.bestelfasen = (verzoek, _bestelfasen(db, datetime.now()))
        return g.bestelfasen[1]
    return _bestelfasen(db, nu or datetime.now())


def _bestelfasen(db, nu):
    vandaag = nu.date()
    if not _speelt_er_een(db, vandaag):
        return None
    stops = perioden(db, vandaag)
    if not stops:
        return None
    leveranciers = db.execute("SELECT * FROM leveranciers WHERE actief = 1 ORDER BY naam COLLATE NOCASE").fetchall()
    per_lev = {lev["id"]: _fase_en_stop(lev, stops, nu) for lev in leveranciers}
    per_lev[None] = _fase_en_stop(None, stops, nu)
    fasen = {i: fase for i, (fase, _) in per_lev.items()}
    if not any(fasen.values()):
        return None
    # De datum voor de melding: van de leveranciers waar ook echt iets vandaan komt, de eerste die aan de beurt is.
    in_gebruik = {r[0] for r in db.execute(
        "SELECT DISTINCT leverancier_id FROM producten WHERE actief = 1 AND leverancier_id IS NOT NULL AND categorie != ?",
        (KEUKEN_CATEGORIE,)).fetchall()}
    tellen_mee = [i for i in in_gebruik if i in fasen] or [None]
    periode = min((per_lev[i][1] for i in tellen_mee if per_lev[i][1]), key=lambda p: p["van"], default=stops[0])
    vanaf, uiterlijk = [], []
    for lev in leveranciers:
        if lev["id"] not in in_gebruik:
            continue
        begin, laatste = _herstart_vanaf(lev, periode, nu)
        vanaf.append(begin)
        if laatste is not None:
            uiterlijk.append((lev["naam"], bestelvoorstel.dag_tekst(laatste, met_tijd=True)))
    eerste = min(vanaf) if vanaf else _herstart_vanaf(None, periode, nu)[0]
    relevant = {fasen[i] for i in tellen_mee}
    return {
        "periode": periode,
        "naam": naam(periode),
        "dicht": stops[0]["laatste_open"] is None,
        "weer_open": stops[0]["eerste_open"],
        "fasen": fasen,
        "stil": relevant == {STIL},
        "herstart": HERSTART in relevant,
        # Een bestelmoment om 23.00 uur: de dag erna begint het. Om middernacht (zonder besteldagen) die dag zelf.
        "vanaf": eerste.date() + timedelta(days=1 if eerste.time() > time(0) else 0),
        "uiterlijk": uiterlijk,
        "horizon": min(MAX_HORIZON_DAGEN, max(1, (periode["eerste_open"] - vandaag).days + HERSTART_DAGEN)),
    }


def fase_van(fasen, product):
    """De fase van een product (van zijn leverancier) uit bestelfasen(); None: gewoon."""
    if fasen is None:
        return None
    return fasen["fasen"].get(product["leverancier_id"], fasen["fasen"][None])


def uitleg_bij_product(fasen, fase):
    """Eén zin bij het bestelblok van een product (op de productpagina), of None buiten een stop."""
    if fasen is None or fase is None:
        return None
    open_op = datum_lang(fasen["periode"]["eerste_open"])
    if fase == STIL:
        return f"{fasen['naam']}: nu niets bestellen. De kantine gaat {open_op} weer open."
    if fase == HERSTART:
        return f"Voor de herstart op {open_op}: genoeg voor de eerste twee weken, en minstens het minimum."
    return f"De laatste bestelling vóór de {fasen['naam'].lower()}: het minimum telt even niet mee."


def stille_momenten(db, nu=None):
    """Een functie (leverancier, bestelmoment) -> bool: hoeft er op dat moment door een stop niets besteld te worden? Voor
    de herinneringen in de app (bestelvoorstel.bestelmomenten)."""
    nu = nu or datetime.now()
    stops = perioden(db, nu.date()) if _speelt_er_een(db, nu.date()) else []
    return lambda lev, moment: bool(stops) and fase_voor(lev, stops, max(nu, moment - timedelta(minutes=1))) == STIL


def melding(fasen, waar="hier"):
    """De uitleg bij de bestellijst, de prognose en het overzicht: (kop, tekst), of None als er niets te melden is. waar:
    waar straks staat wat er nodig is ('hier' op de bestellijst zelf, elders 'op de bestellijst')."""
    if fasen is None:
        return None
    periode = fasen["periode"]
    open_op = datum_lang(periode["eerste_open"])
    bij = " en ".join(f"{naam_} ({moment})" for naam_, moment in fasen["uiterlijk"])
    if fasen["stil"]:
        dicht = (f"De kantine is dicht tot {open_op}." if periode["laatste_open"] is None else
                 f"De laatste dag open is {datum_lang(periode['laatste_open'])}; wat je nu bestelt, komt daarna pas binnen.")
        return (f"{fasen['naam']}: je hoeft nu niets te bestellen",
                f"{dicht} Vanaf {datum_lang(fasen['vanaf'])} staat {waar} wat er nodig is om weer open te gaan"
                + (f". Uiterlijk bestellen: {bij}." if bij else "."))
    if fasen["herstart"]:
        return (f"Bestellen voor de herstart op {open_op}",
                "De aantallen zijn voor de eerste twee weken open, en vullen aan tot het minimum."
                + (f" Uiterlijk bestellen: {bij}." if bij else ""))
    if periode["laatste_open"] is not None:
        return (f"{fasen['naam']} na {datum_lang(periode['laatste_open'])}",
                f"Het minimum telt even niet mee: {waar} staat alleen wat er tot de stop nog nodig is.")
    return None


# ---------------------------------------------------------------------------
# Is er nog verkocht? Voor de seintjes op het overzicht ('Voorraad tellen', 'Kassa tellen')
# ---------------------------------------------------------------------------


def dicht_sinds(db, datum, vandaag=None):
    """Is de kantine na deze dag (een tekst met datum en tijd, bijvoorbeeld van de laatste telling) niet meer open geweest?
    Dan is er sindsdien niets verkocht, en is opnieuw tellen niet nodig. Vandaag telt pas mee als de dag voorbij is."""
    vandaag = vandaag or datetime.now().date()
    eerste = date.fromisoformat(str(datum)[:10]) + timedelta(days=1)
    gisteren = vandaag - timedelta(days=1)
    if eerste > gisteren:
        return True
    return not any(k["open"] for k in lees_kalender(db, eerste, gisteren).values())


def _begin(dag):
    return datetime.combine(dag, time(DAG_BEGIN_UUR))


def plan(db, periode, nu=None):
    """{"beschikbaar" (is er een voorspelling), "producten", "bestellen", "opmaken", "wachten", "herstart", "waarde_over",
    "bestel_voor", "bestel_herstart"} voor één periode. De lijsten zijn delen van "producten"."""
    nu = nu or datetime.now()
    voor = verwacht_tussen(db, nu, _begin(periode["van"]), nu) if periode["laatste_open"] else {}
    na = verwacht_tussen(db, _begin(periode["eerste_open"]), _begin(periode["eerste_open"] + timedelta(days=HERSTART_DAGEN)), nu)
    sinds = verwachte_verkoop_sinds_telling(db, nu)
    onderweg = bestelvoorstel.onderweg(db)
    leveranciers = {r["id"]: r for r in db.execute("SELECT * FROM leveranciers WHERE actief = 1").fetchall()}
    producten = []
    for p in db.execute(
        """SELECT * FROM producten WHERE actief = 1 AND categorie != ? AND COALESCE(niet_tellen, 0) = 0
           ORDER BY categorie COLLATE NOCASE, naam COLLATE NOCASE""",
        (KEUKEN_CATEGORIE,),
    ).fetchall():
        pid, factor = p["id"], besteleenheid_factor(p)
        stand = verwachte_voorraad(sinds.get(pid), p["voorraad"])
        ligt = stand["verwacht"] if stand else max(0, p["voorraad"])
        komt = onderweg.get(pid, 0)
        v, n = voor.get(pid), na.get(pid)
        if not (ligt or komt or v or n):
            continue
        verwacht, hoog = (v["verwacht"], v["hoog"]) if v else (0.0, 0.0)
        na_hoog = n["hoog"] if n else 0.0
        minimum = p["min_voorraad"] or 0
        eenheden = -(-math.ceil(max(0.0, hoog - ligt - komt) - 1e-9) // factor)
        over = max(0, round(ligt + komt + eenheden * factor - verwacht))
        stuks = math.ceil(max(0.0, max(minimum, na_hoog) - over) - 1e-9)
        if stuks and (p["bestel_hoeveelheid"] or 0) > 0:
            stuks = max(stuks, p["bestel_hoeveelheid"])  # dezelfde regel als bestelvoorstel.advies
        herstart = -(-stuks // factor)
        producten.append({
            "id": pid, "naam": p["naam"], "categorie": p["categorie"], "eenheid": p["eenheid"], "ligt": ligt, "onderweg": komt,
            "verwacht": round(verwacht), "hoog": round(hoog), "bestellen": eenheden, "over": over,
            "waarde": over * inkoop_per_stuk(p), "na": round(n["verwacht"]) if n else 0, "herstart": herstart,
            "colli": besteleenheid_naam(p) if factor > 1 else p["eenheid"], "factor": factor, "minimum": minimum,
            "leverancier_id": p["leverancier_id"],
            # Opmaken: ook na de eerste twee weken open ligt er nog van, en het is meer dan het minimum. Zonder voorspelling
            # (te weinig geteld of nooit verkocht) valt daar niets over te zeggen; dat zijn de niet-lopers.
            "opmaken": bool(v or n) and over > max(minimum, na_hoog) and eenheden == 0,
            "wachten": eenheden == 0 and ligt + komt < minimum and periode["laatste_open"] is not None,
        })

    def momenten(welke, tot):
        uit = []
        for lev_id in {p["leverancier_id"] for p in welke if p["leverancier_id"] in leveranciers}:
            moment = laatste_bestelmoment(leveranciers[lev_id], tot, nu) if tot else None
            if moment:
                uit.append((leveranciers[lev_id]["naam"], bestelvoorstel.dag_tekst(moment, met_tijd=True)))
        return sorted(uit, key=lambda m: m[0].lower())

    bestellen = [p for p in producten if p["bestellen"] > 0]
    herstart = [p for p in producten if p["herstart"] > 0]
    return {
        "beschikbaar": bool(voor or na),
        "producten": producten,
        "bestellen": bestellen,
        "opmaken": sorted((p for p in producten if p["opmaken"]), key=lambda p: (-p["waarde"], p["naam"].lower())),
        "wachten": [p for p in producten if p["wachten"]],
        "herstart": herstart,
        "waarde_over": sum(p["waarde"] for p in producten),
        "bestel_voor": momenten(bestellen, periode["laatste_open"]),
        "bestel_herstart": momenten(herstart, periode["eerste_open"]),
    }
