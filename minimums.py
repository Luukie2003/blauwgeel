"""Kloppen de minimums nog? (2.30.0) Per product het minimum naast wat er in een gewone en in een drukke week verkocht wordt,
met een voorstel dat je overneemt (Producten > Minimumvoorraad).

Het minimum bepaalt wanneer een product op de bestellijst komt en hoeveel er dan minstens bij moet. Er wordt elke week
geleverd, dus genoeg voor een drukke week is genoeg: dat is het voorstel (zie voorspelling.per_week), naar boven afgerond op
een getal dat je onthoudt. Te laag betekent uitverkocht raken, te hoog dat er weken aan voorraad ligt en dat het product na
een winterstop op de bestellijst komt terwijl er genoeg is.

Wie er bewust van afwijkt, houdt gewoon zijn eigen getal: er verandert niets zolang je niets overneemt."""

from helpers.producten import inkoop_per_stuk
from productkaart import NIET_GEARCHIVEERD, TELLEN_VOORWAARDE

WEKEN = 13  # over zoveel weken dat de kantine open was
TELLINGEN = 15  # over zoveel tellingen gaat 'hoe vaak was het op'
MIN_WAARNEMINGEN = 3  # eerder zeggen de tellingen te weinig over één product
NOOIT_TELLINGEN = 8  # zo vaak geteld en altijd 0: het ligt er nooit
MAX_MINIMUM = 9999


def afgerond(aantal):
    """Tot 20 precies, daarboven naar boven op een vijftal: 33 wordt 35, 91 wordt 95."""
    return aantal if aantal < 20 else -(-aantal // 5) * 5


def _status(nu, voorstel, prijs):
    """'laag', 'hoog' of 'klopt'. Te laag telt al bij een klein verschil (dan is het op), te hoog pas als het er echt toe
    doet: de helft meer dan nodig, en minstens 3 stuks of 25 euro."""
    if voorstel - nu >= max(1, 0.15 * voorstel):
        return "laag"
    if nu >= 1.5 * voorstel and (nu - voorstel >= 3 or (nu - voorstel) * prijs >= 25):
        return "hoog"
    return "klopt"


def _geteld(db):
    """{product_id: (hoe vaak geteld, hoe vaak 0, of er ooit iets lag of verkocht werd)} over de laatste TELLINGEN tellingen."""
    return {
        r["product_id"]: (r["keer"], r["leeg"], bool(r["iets"]))
        for r in db.execute(
            """SELECT product_id, COUNT(*) AS keer, SUM(geteld_aantal <= 0) AS leeg,
                      MAX(geteld_aantal > 0 OR verkocht > 0 OR voorraad_voor > 0) AS iets
               FROM telling_regels
               WHERE telling_id IN (SELECT id FROM tellingen ORDER BY datum DESC, id DESC LIMIT ?)
               GROUP BY product_id""",
            (TELLINGEN,),
        ).fetchall()
    }


def overzicht(db, nu=None, alleen_bewaard=False):
    """{"weken", "laag", "hoog", "geen", "nooit", "weinig", "klopt", "waarde_erbij", "waarde_eraf"}: per groep de producten uit
    de gewone telling, met "nu" (het minimum), "gewoon" en "druk" (verkoop per week), "voorstel", "op" (hoe vaak het bij een
    telling op was) en "geteld". None zonder voorspelling. De waardes: wat de voorstellen bij te laag en te hoog tegen
    inkoopprijs schelen. alleen_bewaard: zie voorspelling.per_week."""
    from voorspelling import per_week

    week = per_week(db, WEKEN, nu, alleen_bewaard)
    if week is None:
        return None
    geteld = _geteld(db)
    uit = {"weken": week["weken"], **{s: [] for s in ("laag", "hoog", "geen", "nooit", "weinig", "klopt")}}
    for p in db.execute(
        f"SELECT * FROM producten WHERE {TELLEN_VOORWAARDE} AND {NIET_GEARCHIVEERD} ORDER BY categorie, naam COLLATE NOCASE"
    ).fetchall():
        keer, leeg, iets = geteld.get(p["id"], (0, 0, False))
        verkoop = week["producten"].get(p["id"])
        minimum, prijs = p["min_voorraad"] or 0, inkoop_per_stuk(p)
        voorstel = max(1, afgerond(verkoop["druk"])) if verkoop else 0  # ook van wat zelden gaat één op voorraad
        regel = {
            "id": p["id"], "naam": p["naam"], "categorie": p["categorie"], "eenheid": (p["eenheid"] or "stuks").lower(),
            "nu": minimum, "voorstel": voorstel, "gewoon": verkoop["gewoon"] if verkoop else 0.0,
            "druk": verkoop["druk"] if verkoop else 0, "op": leeg, "geteld": keer, "voorraad": p["voorraad"],
            "waarde": (voorstel - minimum) * prijs,
        }
        if keer >= NOOIT_TELLINGEN and not iets and p["voorraad"] <= 0:
            uit["nooit"].append(regel)
        elif verkoop is None or verkoop["waarnemingen"] < MIN_WAARNEMINGEN:
            uit["weinig"].append(regel)
        elif minimum <= 0:
            uit["geen"].append(regel)
        else:
            uit[_status(minimum, voorstel, prijs)].append(regel)
    uit["laag"].sort(key=lambda r: (-r["op"], -(r["voorstel"] / r["nu"])))
    uit["hoog"].sort(key=lambda r: (r["waarde"], r["naam"].lower()))
    uit["waarde_erbij"] = sum(r["waarde"] for r in uit["laag"])
    uit["waarde_eraf"] = -sum(r["waarde"] for r in uit["hoog"])
    return uit


def bewaar(db, nieuw):
    """nieuw: {product_id: minimum}. Geeft [(naam, oud, nieuw)] van wat er echt veranderde."""
    veranderd = []
    for pid, minimum in nieuw.items():
        p = db.execute("SELECT naam, min_voorraad FROM producten WHERE id = ?", (pid,)).fetchone()
        if p is None or not isinstance(minimum, int) or not 0 <= minimum <= MAX_MINIMUM or minimum == (p["min_voorraad"] or 0):
            continue
        db.execute("UPDATE producten SET min_voorraad = ? WHERE id = ?", (minimum, pid))
        veranderd.append((p["naam"], p["min_voorraad"] or 0, minimum))
    db.commit()
    return veranderd


def zet_inactief(db, ids):
    """Producten die er nooit liggen uit de telling en van de bestellijst. Alleen zonder voorraad. Geeft de namen."""
    namen = []
    for pid in ids:
        p = db.execute("SELECT naam FROM producten WHERE id = ? AND actief = 1 AND voorraad <= 0", (pid,)).fetchone()
        if p is not None:
            db.execute("UPDATE producten SET actief = 0 WHERE id = ?", (pid,))
            namen.append(p["naam"])
    db.commit()
    return namen
