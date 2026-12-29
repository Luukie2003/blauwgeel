"""De looproute (2.33.0): in welke volgorde je bij het tellen langs de producten loopt, apart voor de bar en het
voorraadhok. Eén route voor iedereen, want de schappen staan voor iedereen hetzelfde. Je scant hem één keer met de Zebra
(routes/app_api_meer.py, api_app_looproute) of zet hem op de site op volgorde (routes/tellen/route.py).

Per plek:
- nog geen route: alle producten, per categorie op naam, zoals het altijd was;
- wel een route: de producten in die volgorde. Wat volgens de route niet op die plek staat, slaat de looplijst daar over.

Er valt nooit stilletjes iets buiten de telling. Een product dat er later bij kwam (nog geen regel in de tabel) komt
achteraan, tot iemand het een plek geeft; en wat volgens de route nergens staat, komt achteraan bij het voorraadhok."""

from productkaart import TELLEN_VOORWAARDE

PLEKKEN = {"bar": "Bar", "hok": "Voorraadhok"}


def tel_producten(db):
    """Alle producten van de gewone telling, per categorie op naam."""
    return db.execute(f"SELECT * FROM producten WHERE {TELLEN_VOORWAARDE} ORDER BY categorie, naam").fetchall()


def _regels(db):
    """{plek: {product_id: volgorde}}, zoals bewaard; volgorde None: dit product staat daar niet."""
    regels = {plek: {} for plek in PLEKKEN}
    for r in db.execute("SELECT plek, product_id, volgorde FROM looproute"):
        if r["plek"] in regels:
            regels[r["plek"]][r["product_id"]] = r["volgorde"]
    return regels


def indeling(db, producten=None):
    """Per plek {"vastgelegd", "route", "nieuw", "niet"}: de producten in de volgorde van de route, wat er nog geen plek
    in heeft (later toegevoegd) en wat daar niet staat. Zonder route staan alle producten gewoon bij "route"."""
    producten = tel_producten(db) if producten is None else producten
    uit = {}
    for plek, volgorde in _regels(db).items():
        route = sorted((p for p in producten if volgorde.get(p["id"]) is not None), key=lambda p: volgorde[p["id"]])
        uit[plek] = {
            "vastgelegd": bool(route),
            "route": route or list(producten),
            "nieuw": [p for p in producten if p["id"] not in volgorde] if route else [],
            "niet": [p for p in producten if p["id"] in volgorde and volgorde[p["id"]] is None] if route else [],
        }
    return uit


def lijsten(ingedeeld):
    """{"bar": [...], "hok": [...]}: de producten van de looplijst per plek, op volgorde, uit een indeling (hierboven)."""
    uit = {plek: d["route"] + d["nieuw"] for plek, d in ingedeeld.items()}
    aan_de_beurt = {p["id"] for lijst in uit.values() for p in lijst}
    uit["hok"] += [p for p in ingedeeld["hok"]["niet"] if p["id"] not in aan_de_beurt]  # staat nergens: toch tellen
    return uit


def plaats(lijst, product_id, anders=0):
    """Op welke plaats (vanaf 0) een product in deze lijst staat. Staat het er niet in, dan 'anders', binnen de lijst."""
    for i, p in enumerate(lijst):
        if p["id"] == product_id:
            return i
    return min(max(anders or 0, 0), max(len(lijst) - 1, 0))


def bewaar(db, plek, product_ids):
    """Legt de route van een plek vast: deze producten, in deze volgorde. De andere producten van de telling staan daar
    dan niet. Geeft het aantal producten in de route; 0 betekent dat er niets bruikbaars in stond, en dan verandert er
    niets. Committen doet de aanroeper.

    Wat nu niet geteld wordt (bijvoorbeeld een winterproduct dat uit staat) houdt zijn plek, achter het product waar het
    eerst achter stond. Zet iemand het weer aan, dan klopt de route nog."""
    telbaar = {p["id"] for p in tel_producten(db)}
    route = list(dict.fromkeys(i for i in product_ids if i in telbaar))
    if not route:
        return 0
    aantal = len(route)
    eerder = _regels(db)[plek]
    vorige = None
    for product_id in sorted((i for i, v in eerder.items() if v is not None), key=eerder.get):
        if product_id not in telbaar:
            route.insert(route.index(vorige) + 1 if vorige is not None else 0, product_id)
        if product_id in route:
            vorige = product_id
    niet = (telbaar | {i for i, v in eerder.items() if v is None}) - set(route)
    wis(db, plek)
    db.executemany(
        "INSERT INTO looproute (plek, product_id, volgorde) VALUES (?, ?, ?)",
        [(plek, i, nummer) for nummer, i in enumerate(route, start=1)] + [(plek, i, None) for i in sorted(niet)],
    )
    return aantal


def wis(db, plek):
    """De route van een plek weg: de looplijst gaat daar weer alle producten langs, per categorie op naam."""
    db.execute("DELETE FROM looproute WHERE plek = ?", (plek,))
