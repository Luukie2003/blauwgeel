"""Tests voor fusten: geen eigen pagina meer, maar een sectie op
Voorraadoverzicht (zie bereken_voorraadoverzicht in routes/producten.py en
bereken_fust_verkopen in helpers.py) -- waarschijnlijke verkoop per fust,
afgeleid uit de gewone voorraadtellingen op basis van de velden
glazen_per_fust en prijs_per_glas. /fusten blijft bestaan als omleiding."""

from conftest import stel_csrf_token_in as _csrf

from helpers import bereken_fust_verkopen


def _bewerk_product(client, product, **overrides):
    data = {
        "csrf_token": _csrf(client),
        "artikelcode": product["artikelcode"] or "",
        "naam": product["naam"],
        "categorie": product["categorie"],
        "eenheid": product["eenheid"],
        "voorraad": product["voorraad"],
        "min_voorraad": product["min_voorraad"],
        "bestel_hoeveelheid": product["bestel_hoeveelheid"],
        "verkoopprijs": product["verkoopprijs"],
        "inkoopprijs": product["inkoopprijs"],
        "besteleenheid_factor": product["besteleenheid_factor"] or 1,
        "actief": "on" if product["actief"] else "",
    }
    data.update(overrides)
    return client.post(
        f"/producten/{product['id']}/bewerken", data=data, content_type="multipart/form-data"
    )


def test_fusten_url_verwijst_door_naar_voorraadoverzicht(ingelogde_client, db):
    resp = ingelogde_client.get("/fusten")
    assert resp.status_code == 302
    assert resp.headers["Location"].endswith("/voorraadoverzicht")


def test_voorraadoverzicht_toont_geen_fusten_sectie_zonder_ingestelde_fusten(ingelogde_client, db):
    resp = ingelogde_client.get("/voorraadoverzicht")
    assert resp.status_code == 200
    assert "Fusten" not in resp.data.decode()


def test_bewerken_slaat_glazen_per_fust_en_prijs_per_glas_op(ingelogde_client, db):
    product = db.execute("SELECT * FROM producten WHERE actief = 1 LIMIT 1").fetchone()
    resp = _bewerk_product(
        ingelogde_client, product, glazen_per_fust="80", prijs_per_glas="2.50"
    )
    assert resp.status_code == 302

    bijgewerkt = db.execute(
        "SELECT glazen_per_fust, prijs_per_glas FROM producten WHERE id = ?", (product["id"],)
    ).fetchone()
    assert bijgewerkt["glazen_per_fust"] == 80
    assert bijgewerkt["prijs_per_glas"] == 2.5


def test_ingesteld_fust_product_verschijnt_op_voorraadoverzicht(ingelogde_client, db):
    product = db.execute("SELECT * FROM producten WHERE actief = 1 LIMIT 1").fetchone()
    _bewerk_product(ingelogde_client, product, glazen_per_fust="80", prijs_per_glas="2.50")

    resp = ingelogde_client.get("/voorraadoverzicht")
    assert resp.status_code == 200
    body = resp.data.decode()
    assert "Fusten" in body
    assert product["naam"] in body
    assert "Nog geen fust leeg geteld" in body


def test_lege_fust_via_telling_geeft_waarschijnlijke_verkoop(ingelogde_client, db):
    product = db.execute("SELECT * FROM producten WHERE actief = 1 LIMIT 1").fetchone()
    _bewerk_product(ingelogde_client, product, glazen_per_fust="80", prijs_per_glas="2.50")
    db.execute("UPDATE producten SET voorraad = 2 WHERE id = ?", (product["id"],))
    db.commit()

    # 1 fust leeg: van 2 naar 1 geteld.
    ingelogde_client.post(
        "/tellen",
        data={"csrf_token": _csrf(ingelogde_client), f"geteld_{product['id']}": "1"},
    )

    resp = ingelogde_client.get("/voorraadoverzicht")
    body = resp.data.decode()
    assert resp.status_code == 200
    assert "1</td>" in body  # 1 fust leeg
    assert "80</td>" in body  # 80 glazen geschat
    assert "€ 200,00" in body  # 80 x 2.50


def test_normaal_product_zonder_fust_instelling_telt_niet_mee(ingelogde_client, db):
    product = db.execute("SELECT * FROM producten WHERE actief = 1 LIMIT 1").fetchone()
    db.execute("UPDATE producten SET voorraad = 20 WHERE id = ?", (product["id"],))
    db.commit()
    ingelogde_client.post(
        "/tellen",
        data={"csrf_token": _csrf(ingelogde_client), f"geteld_{product['id']}": "5"},
    )

    resp = ingelogde_client.get("/voorraadoverzicht")
    assert resp.status_code == 200
    assert "Fusten" not in resp.data.decode()


# ---------- Het lijstje met lege fusten rekent met de prijs van toen (2.29.1) ----------


def _product_nu(db, pid):
    return db.execute("SELECT * FROM producten WHERE id = ?", (pid,)).fetchone()


def _telregel(db, datum, regels):
    """regels: {product_id: (fusten leeg, bewaarde prijs per fust)}."""
    telling = db.execute("INSERT INTO tellingen (datum, naam) VALUES (?, 'test')", (datum,)).lastrowid
    for pid, (leeg, prijs) in regels.items():
        db.execute(
            """INSERT INTO telling_regels (telling_id, product_id, voorraad_voor, geteld_aantal, verkocht, verkoopprijs)
               VALUES (?, ?, ?, 1, ?, ?)""", (telling, pid, 1 + leeg, leeg, prijs))
    db.commit()


def test_een_andere_glasprijs_verandert_oude_fusten_niet(ingelogde_client, db):
    """Was: na een prijswijziging kregen ook de fusten van eerdere tellingen het nieuwe bedrag, terwijl de telling zelf het
    oude hield."""
    pid = db.execute("SELECT id FROM producten WHERE actief = 1 LIMIT 1").fetchone()["id"]
    _bewerk_product(ingelogde_client, _product_nu(db, pid), glazen_per_fust="60", prijs_per_glas="2.00", voorraad="3")

    def tel(aantal):
        ingelogde_client.post("/tellen", data={"csrf_token": _csrf(ingelogde_client), f"geteld_{pid}": str(aantal)})

    tel(2)  # een fust leeg, toen een glas nog € 2,00 kostte
    _bewerk_product(ingelogde_client, _product_nu(db, pid), glazen_per_fust="60", prijs_per_glas="2.50")
    assert [g["bedrag"] for g in bereken_fust_verkopen(db)["gebeurtenissen"]] == [120.0]
    tel(1)  # en een voor € 2,50
    uit = bereken_fust_verkopen(db)
    assert [g["bedrag"] for g in uit["gebeurtenissen"]] == [150.0, 120.0]
    assert (uit["totaal_fusten"], uit["totaal_glazen"], uit["totaal_bedrag"]) == (2, 120, 270.0)
    # Precies wat er in de tellingen zelf staat.
    assert db.execute("SELECT SUM(verkocht * verkoopprijs) FROM telling_regels WHERE product_id = ?", (pid,)).fetchone()[0] == 270.0

    tekst = ingelogde_client.get("/voorraadoverzicht").get_data(as_text=True)
    assert "€ 150,00" in tekst and "€ 120,00" in tekst and "€ 270,00" in tekst


def test_een_telling_zonder_bewaarde_prijs_rekent_met_de_prijs_van_nu(db):
    pid = db.execute("SELECT id FROM producten WHERE actief = 1 LIMIT 1").fetchone()["id"]
    db.execute("UPDATE producten SET eenheid = 'Fust', glazen_per_fust = 60, prijs_per_glas = 2.5 WHERE id = ?", (pid,))
    _telregel(db, "2026-09-01 12:00", {pid: (2, 0)})
    assert [g["bedrag"] for g in bereken_fust_verkopen(db)["gebeurtenissen"]] == [300.0]


def test_de_kop_noemt_sinds_wanneer_en_niet_het_aantal_regels(ingelogde_client, db):
    """Twee soorten fust leeg in één telling zijn twee regels, maar geen twee tellingen."""
    een, twee = [r["id"] for r in db.execute("SELECT id FROM producten WHERE actief = 1 ORDER BY id LIMIT 2").fetchall()]
    db.execute("UPDATE producten SET eenheid = 'Fust', glazen_per_fust = 60, prijs_per_glas = 2 WHERE id IN (?, ?)", (een, twee))
    _telregel(db, "2026-11-03 12:00", {een: (4, 120), twee: (1, 120)})
    _telregel(db, "2026-11-24 12:00", {een: (3, 120)})
    tekst = " ".join(ingelogde_client.get("/voorraadoverzicht").get_data(as_text=True).split())
    assert "<strong>8</strong><span>fusten leeg sinds 3 nov 2026</span>" in tekst
