"""De looproute (2.33.0, zie looproute.py): de looplijst volgt per plek de volgorde waarin je loopt, slaat over wat
ergens niet staat, en laat nooit stilletjes een product buiten de telling. Op de site, in de app en in de oudere app."""

import pytest
from conftest import stel_csrf_token_in as _csrf
from test_app_api import _post, app_client  # noqa: F401 (fixture)
from test_pda_uitbreiding import _alleen_eigen_producten, _product_rij
from test_secties_rechten import _login, _maak_vrijwilliger

import looproute


@pytest.fixture
def vier(db):
    """Vier producten; op naam (en zonder route) is de volgorde Appel, Banaan, Citroen, Druif."""
    _alleen_eigen_producten(db)
    return {naam.lower(): _product_rij(db, naam, 10, 1, categorie="Fris") for naam in ("Appel", "Banaan", "Citroen", "Druif")}


def _namen(db):
    return {plek: [p["naam"][0] for p in lijst] for plek, lijst in looproute.lijsten(looproute.indeling(db)).items()}


def _bewaar(db, plek, *ids):
    aantal = looproute.bewaar(db, plek, ids)
    db.commit()
    return aantal


# ---------- De regels ----------


def test_zonder_route_gaat_alles_langs_op_naam(db, vier):
    assert _namen(db) == {"bar": list("ABCD"), "hok": list("ABCD")}
    assert not any(d["vastgelegd"] or d["nieuw"] or d["niet"] for d in looproute.indeling(db).values())


def test_een_route_geldt_voor_een_plek_en_slaat_de_rest_daar_over(db, vier):
    assert _bewaar(db, "bar", vier["druif"], vier["banaan"]) == 2
    assert _namen(db) == {"bar": list("DB"), "hok": list("ABCD")}
    assert [p["naam"] for p in looproute.indeling(db)["bar"]["niet"]] == ["Appel", "Citroen"]
    looproute.wis(db, "bar")
    assert _namen(db)["bar"] == list("ABCD")


def test_wat_nergens_staat_wordt_bij_het_voorraadhok_toch_geteld(db, vier):
    _bewaar(db, "bar", vier["druif"], vier["banaan"])
    _bewaar(db, "hok", vier["citroen"], vier["druif"])
    assert _namen(db) == {"bar": list("DB"), "hok": list("CDA")}  # Appel staat in geen van beide routes


def test_een_nieuw_product_komt_achteraan_tot_het_een_plek_krijgt(db, vier):
    _bewaar(db, "bar", vier["druif"], vier["banaan"])
    aardbei = _product_rij(db, "Zuurstok", 5, 1, categorie="Aaa")
    assert _namen(db) == {"bar": list("DBZ"), "hok": list("ZABCD")}
    assert [p["id"] for p in looproute.indeling(db)["bar"]["nieuw"]] == [aardbei]
    _bewaar(db, "bar", aardbei, vier["druif"], vier["banaan"])
    assert _namen(db)["bar"] == list("ZDB") and not looproute.indeling(db)["bar"]["nieuw"]


def test_een_product_dat_uit_staat_houdt_zijn_plek(db, vier):
    """Een winterproduct staat in de zomer uit. Schuift iemand dan met de route, dan is zijn plek daarna niet weg."""
    _bewaar(db, "bar", *(vier[n] for n in ("druif", "banaan", "appel", "citroen")))
    db.execute("UPDATE producten SET actief = 0 WHERE id = ?", (vier["banaan"],))
    assert _namen(db)["bar"] == list("DAC")
    _bewaar(db, "bar", vier["citroen"], vier["druif"], vier["appel"])
    db.execute("UPDATE producten SET actief = 1 WHERE id = ?", (vier["banaan"],))
    assert _namen(db)["bar"] == list("CDBA")
    # Stond het daar juist niet, dan blijft dat ook zo.
    _bewaar(db, "bar", vier["citroen"])
    db.execute("UPDATE producten SET actief = 0 WHERE id = ?", (vier["banaan"],))
    _bewaar(db, "bar", vier["citroen"], vier["appel"])
    db.execute("UPDATE producten SET actief = 1 WHERE id = ?", (vier["banaan"],))
    assert _namen(db)["bar"] == list("CA")


def test_een_route_zonder_bruikbare_producten_verandert_niets(db, vier):
    _bewaar(db, "bar", vier["druif"])
    assert _bewaar(db, "bar") == 0 and _bewaar(db, "bar", 999999, None) == 0
    assert _namen(db)["bar"] == ["D"]
    # Dubbel gescand telt één keer, en een onbekend product valt eruit.
    assert _bewaar(db, "bar", vier["druif"], 999999, vier["appel"], vier["druif"]) == 2


def test_staat_alles_van_de_route_uit_dan_gaat_de_looplijst_alles_langs(db, vier):
    _bewaar(db, "bar", vier["druif"])
    db.execute("UPDATE producten SET actief = 0 WHERE id = ?", (vier["druif"],))
    assert _namen(db)["bar"] == list("ABC")


def test_een_verwijderd_product_verdwijnt_uit_de_route(db, vier):
    _bewaar(db, "bar", vier["druif"], vier["appel"])
    db.execute("DELETE FROM producten WHERE id = ?", (vier["druif"],))
    assert _namen(db)["bar"] == ["A"]


# ---------- Tellen op de site ----------


def _stap(site, geteld, actie="volgende", **velden):
    return site.post("/tellen/lopen", data={"csrf_token": _csrf(site), "geteld": geteld, "actie": actie, **velden},
                     follow_redirects=True).data.decode()


def test_de_looplijst_op_de_site_volgt_de_route(ingelogde_client, db, vier):
    _bewaar(db, "bar", vier["druif"], vier["banaan"])
    _bewaar(db, "hok", vier["citroen"], vier["druif"], vier["appel"])
    pagina = ingelogde_client.get("/tellen/lopen").data.decode()
    assert "Product 1 van 2" in pagina and ">Druif</h1>" in pagina
    assert ">Banaan</h1>" in _stap(ingelogde_client, "4")
    hok = _stap(ingelogde_client, "1")  # Banaan, het laatste aan de bar
    assert "Voorraadhok tellen" in hok and "Product 1 van 3" in hok and ">Citroen</h1>" in hok
    assert ">Banaan</h1>" in _stap(ingelogde_client, "7", "vorige")  # terug naar het laatste van de bar
    _stap(ingelogde_client, "1")
    druif = _stap(ingelogde_client, "7")
    assert ">Druif</h1>" in druif and "Bar geteld: 4" in druif
    _stap(ingelogde_client, "6")
    controle = _stap(ingelogde_client, "2")  # Appel
    assert "Telling controleren" in controle
    totalen = {naam: f'name="totaal_{pid}"' in controle for naam, pid in vier.items()}
    assert all(totalen.values())
    ingelogde_client.post("/tellen/lopen/controleren", data={"csrf_token": _csrf(ingelogde_client), **{
        f"totaal_{vier[n]}": a for n, a in (("appel", 2), ("banaan", 1), ("citroen", 7), ("druif", 10))}})
    assert {r["naam"]: r["voorraad"] for r in db.execute("SELECT naam, voorraad FROM producten WHERE actief = 1")} == {
        "Appel": 2, "Banaan": 1, "Citroen": 7, "Druif": 10}


def test_de_route_verandert_onder_het_tellen(ingelogde_client, db, vier):
    """Het aantal hoort bij het product dat op het scherm stond, en er wordt niets overgeslagen."""
    _bewaar(db, "bar", *(vier[n] for n in ("druif", "citroen", "banaan", "appel")))
    assert ">Citroen</h1>" in _stap(ingelogde_client, "1")
    _bewaar(db, "bar", *(vier[n] for n in ("druif", "banaan", "appel")))  # Citroen staat toch niet aan de bar
    assert ">Banaan</h1>" in _stap(ingelogde_client, "3", product_id=vier["citroen"], fase="bar")
    bar = db.execute("SELECT bar, product_id FROM loop_voortgang").fetchone()
    assert f'"{vier["citroen"]}": "3"' in bar["bar"] and bar["product_id"] == vier["banaan"]
    # Een andere volgorde: je blijft bij het product waar je was.
    _bewaar(db, "bar", *(vier[n] for n in ("appel", "druif", "banaan")))
    assert "Product 3 van 3" in ingelogde_client.get("/tellen/lopen").data.decode()
    assert "product 3 van 3" in ingelogde_client.get("/tellen").data.decode()
    # Een product dat intussen uit het assortiment is: het aantal komt niet bij een ander product terecht.
    db.execute("UPDATE producten SET actief = 0 WHERE id = ?", (vier["banaan"],))
    db.commit()
    _stap(ingelogde_client, "99", product_id=vier["banaan"], fase="bar")
    assert "99" not in db.execute("SELECT bar FROM loop_voortgang").fetchone()["bar"]


# ---------- De app ----------


def test_de_app_krijgt_de_route_en_de_plek_waar_je_was(app_client, ingelogde_client, db, vier):  # noqa: F811
    _bewaar(db, "bar", vier["druif"], vier["banaan"])
    antwoord = app_client.get("/api/app/tellen").get_json()
    assert antwoord["route"] == {"bar": [vier["druif"], vier["banaan"]], "hok": [vier[n] for n in ("appel", "banaan", "citroen", "druif")]}
    assert antwoord["route_vastgelegd"] == {"bar": True, "hok": False} and len(antwoord["producten"]) == 4

    _post(app_client, "/api/app/tellen/stand", fase="bar", product_id=vier["banaan"], plaats=1, bar={}, hok={}, loop_id="L1", nieuw=True)
    stand = app_client.get("/api/app/tellen").get_json()["stand"]
    assert stand["product_id"] == vier["banaan"] and stand["plaats"] == 1
    assert app_client.get("/api/app/start").get_json()["looplijst"].items() >= {"fase": "bar", "nummer": 2, "totaal": 2}.items()
    assert ">Banaan</h1>" in ingelogde_client.get("/tellen/lopen").data.decode()

    # Een product dat niet in de route van de bar staat, maar daar wel gescand werd: na het product waar je was.
    _post(app_client, "/api/app/tellen/stand", fase="bar", product_id=vier["appel"], plaats=0, bar={str(vier["appel"]): "2"},
          hok={}, loop_id="L1")
    stand = app_client.get("/api/app/tellen").get_json()["stand"]
    assert stand["product_id"] == vier["appel"] and stand["plaats"] == 0
    assert ">Druif</h1>" in ingelogde_client.get("/tellen/lopen").data.decode()
    regels = _post(app_client, "/api/app/tellen/controleren", bar={str(vier["appel"]): "2"}, hok={}, loop_id="L1").get_json()["regels"]
    assert [(r["product_id"], r["totaal"]) for r in regels] == [(vier["appel"], 2)]


def test_de_app_van_voor_de_looproute_blijft_werken(app_client, ingelogde_client, db, vier):  # noqa: F811
    """Tot en met 3.4.1 gaat de app alle producten langs op naam en geeft hij alleen een nummer in die lijst door."""
    _bewaar(db, "bar", *(vier[n] for n in ("druif", "citroen", "banaan")))
    _post(app_client, "/api/app/tellen/stand", fase="bar", index=1, bar={}, hok={}, loop_id="L1", nieuw=True)  # Banaan
    assert ">Banaan</h1>" in ingelogde_client.get("/tellen/lopen").data.decode()
    assert app_client.get("/api/app/tellen").get_json()["stand"]["index"] == 1
    _stap(ingelogde_client, "5", "vorige")  # op de site terug naar Citroen: voor de oude app nummer 3 in de lijst
    assert app_client.get("/api/app/tellen").get_json()["stand"]["index"] == 2


def test_de_route_vastleggen_met_de_app(app_client, db, vier):  # noqa: F811
    leeg = app_client.get("/api/app/looproute").get_json()
    assert not leeg["plekken"]["bar"]["vastgelegd"] and [p["naam"] for p in leeg["producten"]] == ["Appel", "Banaan", "Citroen", "Druif"]
    for _ in range(2):  # de verbinding viel weg, de app stuurt hem nog een keer
        antwoord = _post(app_client, "/api/app/looproute", plek="bar", producten=[vier["druif"], vier["appel"]], verzoek_id="r1").get_json()
    assert antwoord["melding"] == "De looproute van de bar is opgeslagen: 2 producten op volgorde."
    assert antwoord["plekken"]["bar"] == {"vastgelegd": True, "route": [vier["druif"], vier["appel"]], "nieuw": [],
                                          "niet": [vier["banaan"], vier["citroen"]]}
    logboek = db.execute("SELECT actie, omschrijving FROM logboek WHERE endpoint = 'api_app_looproute'").fetchall()
    assert len(logboek) == 1 and logboek[0]["actie"] == "Looproute voor het tellen gewijzigd"
    assert "2 producten op volgorde" in logboek[0]["omschrijving"]

    assert _post(app_client, "/api/app/looproute", plek="zolder", producten=[1]).status_code == 400
    assert _post(app_client, "/api/app/looproute", plek="bar", producten=[]).status_code == 400
    assert _post(app_client, "/api/app/looproute", plek="bar", producten="rommel").status_code == 400
    assert _namen(db)["bar"] == list("DA")


# ---------- De pagina ----------


def test_de_route_schuiven_op_de_site(ingelogde_client, db, vier):
    pagina = ingelogde_client.get("/tellen/looproute").data.decode()
    assert pagina.count("Nog geen route") == 2 and "Route wissen</button>" not in pagina
    site = ingelogde_client

    def opslaan(**velden):
        return site.post("/tellen/looproute", data={"csrf_token": _csrf(site), **velden}, follow_redirects=True).data.decode()

    # Alleen de plek waar iets aan veranderde wordt een route; de andere houdt gewoon alles op naam.
    alles = [vier[n] for n in ("appel", "banaan", "citroen", "druif")]
    na = opslaan(gewijzigd_bar="1", bar=[vier["citroen"], vier["appel"]], gewijzigd_hok="", hok=alles)
    assert "De looproute van de bar is opgeslagen: 2 producten op volgorde." in na and na.count("Nog geen route") == 1
    assert _namen(db) == {"bar": list("CA"), "hok": list("ABCD")}
    assert "Er is niets veranderd" in opslaan(gewijzigd_bar="", bar=alles, gewijzigd_hok="", hok=alles)
    assert "Een route zonder producten kan niet" in opslaan(gewijzigd_bar="1")
    assert _namen(db)["bar"] == list("CA")

    assert "in geen van beide routes" not in na
    met_melding = opslaan(gewijzigd_hok="1", hok=[vier["druif"], vier["appel"]])
    assert "1 product in geen van beide routes" in met_melding and "Banaan. Dat komt achteraan bij het voorraadhok" in met_melding

    site.post("/tellen/looproute/bar/wissen", data={"csrf_token": _csrf(site)})
    assert _namen(db)["bar"] == list("ABCD")
    assert site.post("/tellen/looproute/zolder/wissen", data={"csrf_token": _csrf(site)}).status_code == 404
    acties = [r["actie"] for r in db.execute("SELECT actie FROM logboek WHERE endpoint LIKE 'looproute%' ORDER BY id")]
    assert acties == ["Looproute voor het tellen gewijzigd"] * 2 + ["Looproute voor het tellen gewist"]


def test_de_looproute_hoort_bij_de_voorraad_sectie(client, db):
    _maak_vrijwilliger(db, "kassahulp", "kassa")
    _login(client, "kassahulp")
    assert client.get("/tellen/looproute").status_code == 302
    _maak_vrijwilliger(db, "teller", "voorraad")
    client.get("/logout")
    _login(client, "teller")
    assert client.get("/tellen/looproute").status_code == 200
