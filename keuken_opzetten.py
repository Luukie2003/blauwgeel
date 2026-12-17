"""De keuken opzetten, en er opnieuw mee beginnen (2.30.0).

Zolang er geen keukentelling is, werkt de keuken nog niet met de voorraad (keukenbeheer.keuken_in_gebruik): de producten
staan er wel, met hun verkoopprijs op de tv, maar over hun voorraad, inkoop en minimum valt nog niets te zeggen. De
gegevenscontrole slaat ze dan over en de keukenpagina zegt alleen dat de keuken nog opgezet moet worden.

Opzetten (opzet, bewaar_opzet) is per product invullen waarin je het koopt, wat dat kost en hoeveel er minstens moet liggen;
daarna een begintelling, en dan telt de keuken mee.

Opnieuw beginnen (wat_gaat_weg, begin_opnieuw) haalt de geschiedenis van de keuken weg: de keukentellingen, de boekingen, de
boodschappen en de voorraad, en de regels van keukenproducten in oude tellingen van de kantine (uit de tijd dat de keuken
daar nog in stond) waar niets van verkocht is. Is er daar wel iets van verkocht, dan blijft die regel staan: anders klopt
de omzet van toen niet meer. De producten zelf blijven, met hun prijzen (en de geschiedenis daarvan), foto's, barcodes en
plek op de tv. De facturen en het frituurvet horen niet bij de voorraad van de keuken en blijven ook."""

from helpers.producten import besteleenheid_factor
from helpers.tijd import now_str
from keukenbeheer import MAX_STUKS, MIN_PER_VERPAKKING, keuken_producten, keuken_verpakkingen, zet_product_verpakking
from productkaart import KEUKEN_CATEGORIE

_VAN_DE_KEUKEN = "product_id IN (SELECT id FROM producten WHERE categorie = ?)"
_BOODSCHAP_VAN_DE_KEUKEN = "tekst IN (SELECT naam || ' (keuken)' FROM producten WHERE categorie = ?)"  # zie boodschap_tekst


def opzet(db):
    """Per actief keukenproduct wat er voor de voorraad nodig is. "merken": de zakken en dozen met een barcode, met wat
    erin zit; zijn die er, dan is de verpakking bekend. "klaar": er is een verpakking en een inkoopprijs (het minimum mag
    leeg blijven)."""
    alle = keuken_verpakkingen(db)
    uit = []
    for p in keuken_producten(db):
        verpakkingen = alle.get(p["id"], [])
        merken = [v for v in verpakkingen if v["sleutel"] != "product"]
        factor = besteleenheid_factor(p)
        uit.append({
            "id": p["id"],
            "naam": p["naam"],
            "eenheid": (p["eenheid"] or "stuks").lower(),
            "merken": merken,
            "verpakking": p["besteleenheid"] or "",
            "aantal": factor if factor >= MIN_PER_VERPAKKING else None,
            "inkoopprijs": p["inkoopprijs"] or None,
            "prijs_per_merk": any(v["per_stuk"] for v in merken),
            "minimum": p["min_voorraad"] or None,
            "klaar": bool(verpakkingen) and (p["inkoopprijs"] or 0) > 0,
        })
    return uit


def bewaar_opzet(db, waarden, door=None, gebruiker_id=None):
    """waarden: {product_id: {"verpakking": naam, "aantal": hoeveel erin zit, "inkoopprijs": per verpakking, "minimum"}},
    met None voor wat niet is ingevuld. Geeft (hoeveel producten er zijn aangepast, [wat niet kon])."""
    aangepast, fouten = set(), []
    for p in opzet(db):
        nieuw = waarden.get(p["id"])
        if not nieuw:
            continue
        aantal, naam = nieuw.get("aantal"), " ".join((nieuw.get("verpakking") or "").split())
        if not p["merken"] and aantal is not None and (aantal != p["aantal"] or naam.lower() != p["verpakking"].lower()):
            fout = zet_product_verpakking(db, p["id"], naam, aantal)
            if fout:
                fouten.append(f"{p['naam']}: {fout[0].lower()}{fout[1:]}")
            else:
                aangepast.add(p["id"])
        prijs = nieuw.get("inkoopprijs")
        if not p["prijs_per_merk"] and prijs is not None and prijs >= 0 and abs(prijs - (p["inkoopprijs"] or 0)) >= 0.001:
            db.execute("UPDATE producten SET inkoopprijs = ? WHERE id = ?", (round(prijs, 4), p["id"]))
            db.execute(
                """INSERT INTO prijs_geschiedenis (product_id, veld, oude_prijs, nieuwe_prijs, datum, naam, gebruiker_id)
                   VALUES (?, 'inkoopprijs', ?, ?, ?, ?, ?)""",
                (p["id"], p["inkoopprijs"] or 0, round(prijs, 4), now_str(), door, gebruiker_id),
            )
            aangepast.add(p["id"])
        minimum = nieuw.get("minimum")
        if minimum is not None and 0 <= minimum <= MAX_STUKS and minimum != (p["minimum"] or 0):
            db.execute("UPDATE producten SET min_voorraad = ? WHERE id = ?", (minimum, p["id"]))
            aangepast.add(p["id"])
    db.commit()
    return len(aangepast), fouten


def wat_gaat_weg(db):
    """Wat opnieuw beginnen weghaalt, geteld, zodat je vooraf ziet waar het om gaat. "iets": of er iets te doen is."""
    def tel(sql):
        return db.execute(sql, (KEUKEN_CATEGORIE,)).fetchone()[0]

    oude = db.execute(
        f"""SELECT COUNT(*) AS regels, COUNT(DISTINCT telling_id) AS tellingen FROM telling_regels
            WHERE verkocht = 0 AND {_VAN_DE_KEUKEN}""",
        (KEUKEN_CATEGORIE,),
    ).fetchone()
    weg = {
        "tellingen": db.execute("SELECT COUNT(*) FROM keuken_tellingen").fetchone()[0],
        "boekingen": tel(f"SELECT COUNT(*) FROM mutaties WHERE {_VAN_DE_KEUKEN}"),
        "voorraad": [
            dict(p) for p in db.execute(
                "SELECT naam, voorraad, eenheid FROM producten WHERE categorie = ? AND voorraad != 0 ORDER BY naam COLLATE NOCASE",
                (KEUKEN_CATEGORIE,),
            ).fetchall()
        ],
        "boodschappen": tel(f"SELECT COUNT(*) FROM boodschappen WHERE {_BOODSCHAP_VAN_DE_KEUKEN}"),
        "oude_regels": oude["regels"],
        "oude_tellingen": oude["tellingen"],
    }
    weg["iets"] = any(weg.values())
    # Met verkoop: die blijven staan, anders klopt de omzet van de kantine van toen niet meer.
    weg["blijft_regels"] = tel(f"SELECT COUNT(*) FROM telling_regels WHERE verkocht != 0 AND {_VAN_DE_KEUKEN}")
    weg["producten"] = tel("SELECT COUNT(*) FROM producten WHERE categorie = ?")
    return weg


def begin_opnieuw(db):
    """Haalt de geschiedenis van de keuken weg (zie wat_gaat_weg, dat hij ook teruggeeft). Alles of niets. De plek op de
    tv verandert niet, ook niet van een product waarvan de voorraad op 0 komt."""
    weg = wat_gaat_weg(db)
    try:
        db.execute("DELETE FROM keuken_telling_regels")
        db.execute("DELETE FROM keuken_tellingen")
        db.execute("DELETE FROM keuken_loop")
        db.execute(f"DELETE FROM mutaties WHERE {_VAN_DE_KEUKEN}", (KEUKEN_CATEGORIE,))
        db.execute(f"DELETE FROM boodschappen WHERE {_BOODSCHAP_VAN_DE_KEUKEN}", (KEUKEN_CATEGORIE,))
        db.execute(f"DELETE FROM telling_regels WHERE verkocht = 0 AND {_VAN_DE_KEUKEN}", (KEUKEN_CATEGORIE,))
        db.execute("UPDATE producten SET voorraad = 0 WHERE categorie = ?", (KEUKEN_CATEGORIE,))
        db.commit()
    except Exception:
        db.rollback()
        raise
    return weg
