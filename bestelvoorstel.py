"""Het bestelvoorstel per product: tot wanneer je moet bestellen, wat er tot de levering daarna verwacht wordt, het
advies, en hoeveel je zelf wilt bestellen (in hele colli), zoals op de handterminal van de supermarkt.

Bestelperiode (bestelperiode): bestel je bij een leverancier op vaste dagen vóór een tijd (Leveranciers), dan is het
uiterste bestelmoment de eerstvolgende besteldag vóór die tijd. Wat je dan bestelt, komt levertijd_dagen later; de
voorraad moet het daarna uithouden tot de levering van de bestelling erna. De prognose loopt dus tot die tweede levering.
Zonder leverancier of besteldagen: de komende 7 dagen, zoals voorheen.

Zelf gekozen aantal (zet_bestelaantal, 1.69.0): bij het product zie je het advies (bijvoorbeeld 1 tray) en zet je met
min en plus hoeveel colli je wilt bestellen (bijvoorbeeld 3 tray, of 0: niet bestellen). Dat aantal staat dan zo bij
"Voorgesteld om te bestellen", ook als het product boven het minimum zit of de prognose 0 is. Het geldt tot het product
besteld is (wis_bij_bestelling), net als manco.

Controleren (1.73.0): op de bestellijst in de app loop je het voorstel na. Per product kies je het aantal colli en
bevestig je het; dat wordt zo'n zelf gekozen aantal met "gecontroleerd" erbij, zodat het na uitloggen of op een ander
toestel nog staat. Klaarzetten neemt in de app alleen wat gecontroleerd is. Daarna is de ronde voorbij: wat
gecontroleerd maar niet besteld is (bijvoorbeeld "niet bestellen"), vervalt (wis_controle). Een aantal dat je ergens
anders kiest (bij het product), is weer niet gecontroleerd.

De bijstelling in stuks van 1.68.0 (de prognose zelf plus of min) is sinds 1.72.0 weg: dat gaf een krom aantal dat
naar colli werd afgerond, en sinds 1.69.0 kies je gewoon het aantal colli.

Advies (advies): genoeg voor de periode (het 90%-punt van de verwachting, en minstens het minimum),
min wat er nu waarschijnlijk ligt (sinds 2.21.0: de voorraad van de laatste telling min wat er sindsdien naar verwachting
verkocht is, zie voorspelling.maak_prognose) en wat al onderweg is, naar boven afgerond op hele besteleenheden; moet er besteld worden en heeft het
product een vaste bestelhoeveelheid, dan minstens die. Dit is het enige besteladvies (sinds 1.71.0): de bestellijst, het
product, de Prognose, de tekorten op het overzicht, de uitdraai en de app halen het hier (adviezen, voor_product), zodat
er overal hetzelfde aantal staat. Het voorspelmodel zelf geeft alleen de verwachting en de kansen.

Rond een winterstop (2.29.0, zie sluitperiode.bestelfasen) schuift dat mee: de laatste keer vóór de stop telt het minimum
niet, tijdens de stop is het advies 0, en voor de herstart is het genoeg voor de eerste twee weken open."""

import math
from datetime import datetime, time, timedelta

from helpers.producten import besteleenheid_factor, besteleenheid_naam, bestel_suggesties
from helpers.tijd import now_str
from leveranciers import besteldagen
from productkaart import KEUKEN_CATEGORIE

STANDAARD_DAGEN = 7
MAX_DAGEN = 21
# De herinnering om te bestellen (bestelmomenten): zo lang van tevoren, maar niet 's nachts (dan de avond ervoor).
HERINNER_UREN = 3
NACHT_VAN, NACHT_TOT, AVOND = 22, 8, 20
HERINNER_DAGEN = 8  # zo ver vooruit plant de app de herinneringen
_DAG_KORT = ("ma", "di", "wo", "do", "vr", "za", "zo")


def dag_tekst(moment, met_tijd=False):
    """'vr 24-10' of 'vr 24-10 16:00'."""
    tekst = f"{_DAG_KORT[moment.weekday()]} {moment.strftime('%d-%m')}"
    return tekst + (f" {moment.strftime('%H:%M')}" if met_tijd else "")


def _bestellen_voor(lev):
    try:
        uur, minuut = (lev["bestellen_voor"] or "23:59").split(":")[:2]
        return time(int(uur), int(minuut))
    except (ValueError, TypeError):
        return time(23, 59)


def _volgend_bestelmoment(dagen, voor, na):
    """Het eerste bestelmoment (besteldag om 'voor') dat later is dan 'na'."""
    for i in range(15):
        dag = na.date() + timedelta(days=i)
        moment = datetime.combine(dag, voor)
        if dag.weekday() in dagen and moment > na:
            return moment
    return None


def bestelperiode(lev, nu=None):
    """{"uiterst": datetime, "levering": date, "volgende_levering": date, "dagen", "leverancier"} van een leverancier
    met besteldagen, of None (dan geldt STANDAARD_DAGEN)."""
    if lev is None:
        return None
    dagen = besteldagen(lev)
    if not dagen:
        return None
    nu = nu or datetime.now()
    voor = _bestellen_voor(lev)
    uiterst = _volgend_bestelmoment(dagen, voor, nu)
    if uiterst is None:
        return None
    daarna = _volgend_bestelmoment(dagen, voor, uiterst + timedelta(minutes=1))
    levertijd = max(0, lev["levertijd_dagen"] or 0)
    levering = uiterst.date() + timedelta(days=levertijd)
    volgende = (daarna.date() if daarna else uiterst.date() + timedelta(days=7)) + timedelta(days=levertijd)
    return {
        "uiterst": uiterst,
        "levering": levering,
        "volgende_levering": volgende,
        "dagen": min(MAX_DAGEN, max(1, (volgende - nu.date()).days)),
        "leverancier": lev["naam"],
    }


def periode_voor(db, product, nu=None):
    lev = None
    if product["leverancier_id"]:
        lev = db.execute("SELECT * FROM leveranciers WHERE id = ? AND actief = 1", (product["leverancier_id"],)).fetchone()
    return bestelperiode(lev, nu)


def bijstellingen(db):
    """{product_id: {"eenheden", "door", "op", "gecontroleerd", ...}} van wat nog geldt: "eenheden" is het zelf gekozen
    aantal colli, "door" wie het koos en "gecontroleerd" of dat op de bestellijst in de app bevestigd is. (De tabel heet
    nog naar de bijstelling in stuks van 1.68.0; die kolom is altijd 0.)"""
    return {r["product_id"]: dict(r) for r in db.execute("SELECT * FROM bestel_bijstellingen").fetchall()}


def gekozen(bij):
    """Het zelf gekozen aantal colli uit een regel van bijstellingen(), of None."""
    return bij.get("eenheden") if bij else None


MAX_EENHEDEN = 999


def zet_bestelaantal(db, product_id, eenheden, door=None, gebruiker_id=None, gecontroleerd=False):
    """Zelf kiezen hoeveel colli je van dit product bestelt (0 = niet bestellen); None = weer het advies volgen.
    'gecontroleerd': bevestigd op de bestellijst in de app; een aantal dat ergens anders gekozen wordt, is dat niet."""
    if eenheden is None:
        db.execute("DELETE FROM bestel_bijstellingen WHERE product_id = ?", (product_id,))
    else:
        db.execute(
            """INSERT OR REPLACE INTO bestel_bijstellingen (product_id, stuks, eenheden, door, gebruiker_id, op, gecontroleerd)
               VALUES (?, 0, ?, ?, ?, ?, ?)""",
            (product_id, max(0, min(MAX_EENHEDEN, int(eenheden))), door, gebruiker_id, now_str(), 1 if gecontroleerd else 0),
        )
    db.commit()


def wis_controle(db):
    """Klaargezet: de controle-ronde op de bestellijst is voorbij. Wat gecontroleerd maar niet besteld is (zoals "niet
    bestellen"), vervalt; een aantal dat iemand bij het product koos en niet controleerde, blijft. Commit niet."""
    db.execute("DELETE FROM bestel_bijstellingen WHERE gecontroleerd = 1")


def wis_bij_bestelling(db, product_ids):
    """Besteld: het gekozen aantal van deze producten is gebruikt. Commit niet."""
    ids = list(product_ids)
    if ids:
        db.execute(f"DELETE FROM bestel_bijstellingen WHERE product_id IN ({','.join('?' * len(ids))})", ids)


def onderweg(db):
    """{product_id: aantal} van wat al besteld is maar nog niet binnen."""
    return {
        r["product_id"]: r["aantal"]
        for r in db.execute(
            """SELECT br.product_id, SUM(br.aantal_besteld) AS aantal FROM bestelregels br
               JOIN bestellingen b ON b.id = br.bestelling_id WHERE b.status = 'besteld' GROUP BY br.product_id"""
        ).fetchall()
    }


def advies(product, regel, al_onderweg=0, fase=None):
    """Het advies voor een product. regel: de regel van het product uit voorspelling.maak_prognose (of None als er nog
    niets van verkocht is: dan is de prognose 0). fase: waar het bestellen staat rond een winterstop (zie
    sluitperiode.bestelfasen), of None. {"verwacht", "hoog", "nodig", "advies_stuks", "advies_eenheden", "besteleenheid",
    "factor", "onderweg"}."""
    factor = besteleenheid_factor(product)
    verwacht = regel["verwacht"] if regel else 0.0
    hoog = regel["hoog"] if regel else 0.0
    onderweg = al_onderweg
    # Wat er nu waarschijnlijk ligt (2.21.0): de prognose trekt er af wat er sinds de laatste telling verkocht is.
    voorraad = max(0, regel["voorraad"] if regel and "voorraad" in regel else product["voorraad"])
    minimum = 0 if fase == "voor" else product["min_voorraad"] or 0
    nodig = max(minimum, hoog) - voorraad - onderweg
    stuks = 0 if fase == "stil" else max(0, math.ceil(nodig - 1e-9))
    vast = product["bestel_hoeveelheid"] if "bestel_hoeveelheid" in product.keys() else 0
    if stuks and vast and vast > 0:
        stuks = max(stuks, vast)  # een vaste bestelhoeveelheid: als er besteld moet worden, minstens die
    eenheden = -(-stuks // factor) if stuks else 0
    return {
        "verwacht": round(verwacht, 1),
        "hoog": round(hoog, 1),
        "nodig": stuks,
        "advies_stuks": eenheden * factor,
        "advies_eenheden": eenheden,
        "besteleenheid": besteleenheid_naam(product) if factor > 1 else product["eenheid"],
        "factor": factor,
        "onderweg": onderweg,
    }


def adviezen(db, nu=None):
    """Het besteladvies (advies) van alle actieve producten (niet die van de keuken: die koopt zelf in, zie
    keukenbeheer), elk met de bestelperiode van zijn leverancier (zonder besteldagen: STANDAARD_DAGEN). {"beschikbaar": of er een prognose is, "producten":
    {product_id: {**advies(...), "product", "regel" (de prognose van het product, of None), "dagen", "kans_tekort",
    "status"}}}. De kans en de status gaan over dezelfde periode, met de voorraad en wat onderweg is. Voor de herstart na
    een winterstop loopt die periode tot twee weken nadat de kantine weer open is."""
    import sluitperiode

    fasen = sluitperiode.bestelfasen(db, nu)
    nu = nu or datetime.now()
    producten = {
        p["id"]: p
        for p in db.execute("SELECT * FROM producten WHERE actief = 1 AND categorie != ?", (KEUKEN_CATEGORIE,)).fetchall()
    }
    periodes = {
        lev["id"]: bestelperiode(lev, nu)
        for lev in db.execute("SELECT * FROM leveranciers WHERE actief = 1").fetchall()
    }

    def dagen_van(p):
        if sluitperiode.fase_van(fasen, p) == sluitperiode.HERSTART:
            return fasen["horizon"]
        periode = periodes.get(p["leverancier_id"])
        return periode["dagen"] if periode else STANDAARD_DAGEN

    al_onderweg = onderweg(db)
    per_dagen = prognoses(db, {dagen_van(p) for p in producten.values()} or {STANDAARD_DAGEN}, nu)
    uitkomst = {}
    for pid, p in producten.items():
        dagen = dagen_van(p)
        regel = (per_dagen.get(dagen) or {}).get(pid)
        uitkomst[pid] = {
            **advies(p, regel, al_onderweg.get(pid, 0), sluitperiode.fase_van(fasen, p)),
            "product": p,
            "regel": regel,
            "dagen": dagen,
            "kans_tekort": round(regel["kans_tekort"], 3) if regel else 0.0,
            "status": regel["status"] if regel else "ok",
        }
    return {"beschikbaar": any(v is not None for v in per_dagen.values()), "producten": uitkomst}


def prognoses(db, dagen_set, nu=None):
    """{dagen: {product_id: regel}} voor elke gevraagde periode (het voorspelmodel bewaart elke uitkomst een dag)."""
    from voorspelling import maak_prognose

    uit = {}
    for dagen in sorted(set(dagen_set)):
        try:
            p = maak_prognose(db, dagen=dagen, nu=nu)
        except Exception as fout:  # het bestellen mag nooit stuk gaan door de voorspelling
            print(f"[voorspelling] mislukt ({dagen} dagen): {fout}")
            p = {"beschikbaar": False}
        uit[dagen] = {r["product"]["id"]: r for r in p.get("producten", [])} if p.get("beschikbaar") else None
    return uit


def voor_product(db, product, nu=None):
    """Alles voor het bestelblok van één product (productscherm in de app en op de site)."""
    import sluitperiode

    fasen = sluitperiode.bestelfasen(db, nu)
    fase = sluitperiode.fase_van(fasen, product)
    periode = periode_voor(db, product, nu)
    dagen = periode["dagen"] if periode else STANDAARD_DAGEN
    if fase == sluitperiode.HERSTART:
        dagen = fasen["horizon"]
    per_id = prognoses(db, [dagen], nu)[dagen]
    bij = bijstellingen(db).get(product["id"])
    uit = advies(product, per_id.get(product["id"]) if per_id else None, onderweg(db).get(product["id"], 0), fase)
    keuze = gekozen(bij)
    uit.update({
        "dagen": dagen,
        # Rond een winterstop (2.29.0): waar het bestellen staat, en de uitleg erbij.
        "fase": fase,
        "stop_uitleg": sluitperiode.uitleg_bij_product(fasen, fase),
        "prognose_beschikbaar": per_id is not None,
        "uiterst": periode["uiterst"].strftime("%Y-%m-%d %H:%M") if periode else None,
        "levering": periode["levering"].isoformat() if periode else None,
        "volgende_levering": periode["volgende_levering"].isoformat() if periode else None,
        "leverancier": periode["leverancier"] if periode else None,
        "uiterst_tekst": dag_tekst(periode["uiterst"], met_tijd=True) if periode else None,
        "levering_tekst": dag_tekst(periode["levering"]) if periode else None,
        "volgende_levering_tekst": dag_tekst(periode["volgende_levering"]) if periode else None,
        "bijgesteld_door": bij["door"] if bij else None,  # wie het aantal koos
        # Voor de app tot en met 2.15.1, die de prognose als "met_bijstelling" leest.
        "bijstelling": 0,
        "met_bijstelling": uit["verwacht"],
        # Hoeveel colli je bestelt: wat je zelf koos, anders het advies.
        "gekozen": keuze,
        "bestellen_eenheden": keuze if keuze is not None else uit["advies_eenheden"],
        "voorraad": product["voorraad"],
        "min_voorraad": product["min_voorraad"] or 0,
        "eenheid": product["eenheid"],
    })
    return uit


def zet_op_bestellijst(db, product, door=None, gebruiker_id=None, nu=None):
    """"Op de bestellijst" (de knop op de productpagina en in de app): het product bij "Voorgesteld om te bestellen"
    zetten, met het advies en minstens 1 colli, als iemand nog geen aantal koos. Zit het onder het minimum, of koos
    iemand al een aantal, dan staat het er al. Geeft (het nieuwe bestelblok, melding)."""
    blok = voor_product(db, product, nu)
    keuze, colli = blok["gekozen"], blok["besteleenheid"]
    if keuze:
        return blok, f"{product['naam']} staat al bij Voorgesteld om te bestellen: {keuze} {colli}."
    if keuze is None and any(p["id"] == product["id"] for p in bestel_suggesties(db, nu)):
        return blok, (f"{product['naam']} zit onder het minimum en staat al bij Voorgesteld om te bestellen "
                      f"(advies {blok['advies_eenheden']} {colli}).")
    aantal = max(1, blok["advies_eenheden"])
    zet_bestelaantal(db, product["id"], aantal, door, gebruiker_id)
    blok = voor_product(db, product, nu)
    al = f" Er is al {blok['onderweg']} {product['eenheid']} onderweg." if blok["onderweg"] else ""
    return blok, f"{product['naam']} staat bij Voorgesteld om te bestellen: {aantal} {colli}.{al}"


def herinner_moment(uiterst):
    """Wanneer de app eraan herinnert dat je moet bestellen: HERINNER_UREN voor het uiterste moment, maar valt dat 's
    nachts (22.00-8.00 uur), dan om 20.00 uur de avond ervoor."""
    moment = uiterst - timedelta(hours=HERINNER_UREN)
    if moment.hour >= NACHT_VAN:
        return datetime.combine(moment.date(), time(AVOND))
    if moment.hour < NACHT_TOT:
        return datetime.combine(moment.date() - timedelta(days=1), time(AVOND))
    return moment


def vorig_bestelmoment(lev, uiterst):
    """Het bestelmoment van deze leverancier vóór 'uiterst' (zonder vaste besteldagen: een week eerder)."""
    dagen, voor = besteldagen(lev), _bestellen_voor(lev)
    for i in range(1, 8):
        dag = uiterst.date() - timedelta(days=i)
        if dag.weekday() in dagen:
            return datetime.combine(dag, voor)
    return uiterst - timedelta(days=7)


def _voorgesteld_per_leverancier(db, nu=None):
    """{leverancier_id: aantal producten} van wat nu bij "Voorgesteld om te bestellen" staat zonder de prognose: onder
    het minimum (en nog niet besteld) of zelf gekozen (zie zet_bestelaantal)."""
    ids = {p["id"] for p in bestel_suggesties(db, nu)}
    ids |= {pid for pid, b in bijstellingen(db).items() if (gekozen(b) or 0) > 0}
    if not ids:
        return {}
    uitkomst = {}
    for r in db.execute(
        f"SELECT leverancier_id FROM producten WHERE id IN ({','.join('?' * len(ids))}) AND leverancier_id IS NOT NULL",
        tuple(ids),
    ).fetchall():
        uitkomst[r["leverancier_id"]] = uitkomst.get(r["leverancier_id"], 0) + 1
    return uitkomst


def bestelmomenten(db, nu=None, dagen=HERINNER_DAGEN):
    """De uiterste bestelmomenten van de komende 'dagen' dagen, van elke actieve leverancier met besteldagen: voor de
    herinnering in de handterminal-app (een melding op het startscherm en een notificatie, ook als de app dicht is).
    Per moment: wanneer de app herinnert, hoeveel producten er nu voor die leverancier klaarstaan (zonder de prognose,
    zie _voorgesteld_per_leverancier) en of er sinds het vorige bestelmoment al een bestelling is klaargezet. Op tijd.
    Een moment waarop door een winterstop niets besteld hoeft te worden, staat er niet bij."""
    import sluitperiode

    stil = sluitperiode.stille_momenten(db, nu)
    aantallen = _voorgesteld_per_leverancier(db, nu)
    nu = nu or datetime.now()
    uitkomst = []
    for lev in db.execute("SELECT * FROM leveranciers WHERE actief = 1 ORDER BY naam COLLATE NOCASE").fetchall():
        vanaf = nu
        while (periode := bestelperiode(lev, vanaf)) is not None and periode["uiterst"] <= nu + timedelta(days=dagen):
            uiterst = periode["uiterst"]
            if stil(lev, uiterst):
                vanaf = uiterst + timedelta(minutes=1)
                continue
            al_besteld = db.execute(
                "SELECT 1 FROM bestellingen WHERE leverancier_id = ? AND aangemaakt_op > ? AND aangemaakt_op <= ? LIMIT 1",
                (lev["id"], vorig_bestelmoment(lev, uiterst).strftime("%Y-%m-%d %H:%M"), uiterst.strftime("%Y-%m-%d %H:%M")),
            ).fetchone() is not None
            uitkomst.append({
                "leverancier_id": lev["id"],
                "leverancier": lev["naam"],
                "uiterst": uiterst.strftime("%Y-%m-%d %H:%M"),
                "uiterst_tekst": dag_tekst(uiterst, met_tijd=True),
                "tijd": uiterst.strftime("%H:%M"),
                "levering_tekst": dag_tekst(periode["levering"]),
                "herinnering": herinner_moment(uiterst).strftime("%Y-%m-%d %H:%M"),
                "aantal": aantallen.get(lev["id"], 0),
                "al_besteld": al_besteld,
            })
            vanaf = uiterst + timedelta(minutes=1)
    return sorted(uitkomst, key=lambda m: m["uiterst"])
