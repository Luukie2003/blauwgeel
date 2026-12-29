"""Foto's uit de camera (2.33.0): een productfoto met de handterminal, en een foto bij een mededeling op het prikbord."""

import base64
import io
from pathlib import Path

import pytest
from conftest import stel_csrf_token_in as _csrf
from PIL import Image
from test_app_api import _post, app_client  # noqa: F401 (fixture)
from test_secties_rechten import _login, _maak_vrijwilliger

from helpers import afbeeldingen
from helpers.afbeeldingen import foto_uit_bytes


def _foto(breed=400, hoog=300, soort="JPEG", exif=None, modus="RGB"):
    """Links rood, rechts blauw: zo is te zien of hij gedraaid is."""
    beeld = Image.new(modus, (breed, hoog), "red")
    beeld.paste("blue", (breed // 2, 0, breed, hoog))
    buffer = io.BytesIO()
    beeld.save(buffer, soort, **({"exif": exif} if exif else {}))
    return buffer.getvalue()


def _b64(inhoud):
    return base64.b64encode(inhoud).decode()


def _open(inhoud):
    return Image.open(io.BytesIO(inhoud))


@pytest.fixture
def fotomap(tmp_path, monkeypatch):
    """Productfoto's niet in de echte map van het project."""
    map_ = tmp_path / "productfotos"
    monkeypatch.setattr(afbeeldingen, "PRODUCT_AFBEELDINGEN_MAP", map_)
    monkeypatch.setattr("routes.app_api.PRODUCT_AFBEELDINGEN_MAP", map_)
    return map_


def _prikbordmap(app):
    return Path(app.config["DATABASE"]).parent / "prikbord_fotos"


# ---------- De foto zelf ----------


def test_een_foto_wordt_rechtop_gezet_en_verliest_zijn_locatie():
    exif = Image.Exif()
    exif[0x0112] = 6  # de camera lag op zijn kant
    exif[0x010F] = "Zebra"
    exif.get_ifd(0x8825)[1] = "N"
    exif.get_ifd(0x8825)[2] = (53.0, 0.0, 0.0)
    ruw = _foto(exif=exif)
    assert dict(_open(ruw).getexif().get_ifd(0x8825))  # de locatie zat er echt in
    netjes = _open(foto_uit_bytes(ruw))
    assert netjes.format == "JPEG" and netjes.size == (300, 400)
    assert not dict(netjes.getexif())
    boven, onder = netjes.getpixel((150, 50)), netjes.getpixel((150, 350))
    assert boven[0] > 200 and onder[2] > 200  # links werd boven


def test_een_foto_wordt_verkleind_en_doorzichtig_wordt_wit():
    assert _open(foto_uit_bytes(_foto(4000, 3000))).size == (1600, 1200)
    assert _open(foto_uit_bytes(_foto(4000, 3000), grens=1280)).size == (1280, 960)
    leeg = io.BytesIO()
    Image.new("RGBA", (20, 20), (0, 0, 0, 0)).save(leeg, "PNG")
    assert _open(foto_uit_bytes(leeg.getvalue())).getpixel((5, 5)) == (255, 255, 255)


@pytest.mark.parametrize("inhoud", [b"", b"<svg onload=alert(1)>", b"GIF89a" + b"0" * 50, _foto()[:200], _foto(soort="GIF")])
def test_iets_anders_dan_een_foto_wordt_geweigerd(inhoud):
    assert foto_uit_bytes(inhoud) is None


# ---------- Productfoto ----------


def _product_id(db):
    return db.execute("SELECT id FROM producten WHERE actief = 1 ORDER BY id LIMIT 1").fetchone()[0]


def test_een_productfoto_met_de_handterminal(app_client, db, fotomap):  # noqa: F811
    pid = _product_id(db)
    for _ in range(2):  # de verbinding viel weg, de app stuurt hem nog een keer
        antwoord = _post(app_client, f"/api/app/producten/{pid}/foto", foto=_b64(_foto(2000, 1500)), verzoek_id="f1").get_json()
    naam, afbeelding = db.execute("SELECT naam, afbeelding FROM producten WHERE id = ?", (pid,)).fetchone()
    assert antwoord["melding"] == f"De foto van {naam} is opgeslagen."
    assert [p.name for p in fotomap.glob("*.jpg")] == [afbeelding]
    assert Image.open(fotomap / afbeelding).size == (1600, 1200)
    # De app krijgt meteen de verkleinde foto's voor zijn lijsten.
    stam = afbeelding.removesuffix(".jpg")
    assert antwoord["product"]["foto"].endswith(f"/klein/{stam}.webp") and antwoord["product"]["foto_groot"].endswith(f"/middel/{stam}.webp")
    regels = db.execute("SELECT actie, omschrijving FROM logboek WHERE endpoint = 'api_app_product_foto'").fetchall()
    assert len(regels) == 1 and regels[0]["actie"] == "Product bewerkt" and naam in regels[0]["omschrijving"]


def test_een_kapotte_productfoto_verandert_niets(app_client, db, fotomap):  # noqa: F811
    pid = _product_id(db)
    db.execute("UPDATE producten SET afbeelding = 'oud.jpg' WHERE id = ?", (pid,))
    db.commit()
    for foto in (None, "", "geen base64!", _b64(b"rommel")):
        antwoord = _post(app_client, f"/api/app/producten/{pid}/foto", foto=foto)
        assert antwoord.status_code == 400 and "niet te lezen" in antwoord.get_json()["melding"]
    assert _post(app_client, "/api/app/producten/999999/foto", foto=_b64(_foto())).status_code == 404
    assert db.execute("SELECT afbeelding FROM producten WHERE id = ?", (pid,)).fetchone()[0] == "oud.jpg"
    assert not fotomap.exists()


def test_alleen_een_beheerder_verandert_een_productfoto(client, db, fotomap):
    _maak_vrijwilliger(db, "teller", "voorraad")
    _login(client, "teller")
    pid = _product_id(db)
    antwoord = client.post(f"/api/app/producten/{pid}/foto", json={"foto": _b64(_foto())}, headers={"X-CSRF-Token": _csrf(client)})
    assert antwoord.status_code == 403
    assert not fotomap.exists()


# ---------- Prikbord ----------


def test_een_foto_op_het_prikbord_met_de_app(app, app_client, ingelogde_client, client, db):  # noqa: F811
    bord = _post(app_client, "/api/app/prikbord", tekst="De kraan lekt", urgent=True, foto=_b64(_foto(2000, 1500)), verzoek_id="p1").get_json()
    bericht = next(m for m in bord["mededelingen"] if m["tekst"] == "De kraan lekt")
    naam = bericht["foto"].rsplit("/", 1)[1]
    assert (_prikbordmap(app) / naam).is_file()
    foto = app_client.get(bericht["foto"])
    assert foto.mimetype == "image/jpeg" and _open(foto.data).size == (1280, 960)
    assert "private" in foto.headers["Cache-Control"] and "public" not in foto.headers["Cache-Control"]
    pagina = ingelogde_client.get("/bijzonderheden").data.decode()
    assert f'<img src="{bericht["foto"]}"' in pagina

    # Zonder inloggen is hij er niet, en in static staat hij ook niet.
    buiten = app.test_client()
    assert buiten.get(bericht["foto"]).status_code == 302
    assert buiten.get(f"/static/prikbord_fotos/{naam}").status_code == 404
    for vreemd in ("../voorraad.db", "x.jpg", "0" * 32 + ".jpg", naam + ".bak"):
        assert ingelogde_client.get(f"/bijzonderheden/foto/{vreemd}").status_code == 404

    # Met de mededeling gaat ook de foto weg.
    ingelogde_client.post(f"/bijzonderheden/{bericht['id']}/verwijderen", data={"csrf_token": _csrf(ingelogde_client)})
    assert not list(_prikbordmap(app).iterdir())
    assert ingelogde_client.get(bericht["foto"]).status_code == 404


def test_een_foto_die_er_niet_meer_is(app, app_client, ingelogde_client, db):  # noqa: F811
    """Na het terugzetten van een back-up staat de mededeling er nog, maar de foto niet."""
    bord = _post(app_client, "/api/app/prikbord", tekst="Lamp stuk", foto=_b64(_foto())).get_json()
    for bestand in _prikbordmap(app).iterdir():
        bestand.unlink()
    assert bord["mededelingen"][0]["foto"]
    assert app_client.get("/api/app/prikbord").get_json()["mededelingen"][0]["foto"] is None
    pagina = ingelogde_client.get("/bijzonderheden").data.decode()
    assert "Lamp stuk" in pagina and "prikbriefje-foto" not in pagina


def test_de_app_houdt_een_bericht_vast_als_de_foto_kapot_is(app_client, db):  # noqa: F811
    antwoord = _post(app_client, "/api/app/prikbord", tekst="Koelkast piept", foto=_b64(b"rommel"))
    assert antwoord.status_code == 400
    assert not db.execute("SELECT 1 FROM mededelingen WHERE tekst = 'Koelkast piept'").fetchone()
    zonder = _post(app_client, "/api/app/prikbord", tekst="Koelkast piept").get_json()
    assert zonder["mededelingen"][0]["foto"] is None


def test_een_foto_op_het_prikbord_vanaf_de_site(app, ingelogde_client, db):
    site = ingelogde_client

    def plaats(tekst, inhoud, naam):
        return site.post("/bijzonderheden", data={"csrf_token": _csrf(site), "tekst": tekst, "foto": (io.BytesIO(inhoud), naam)},
                         content_type="multipart/form-data", follow_redirects=True).data.decode()

    assert "prikbriefje-foto" in plaats("Ruit gebarsten", _foto(soort="PNG"), "ruit.png")
    zonder = plaats("Deur klemt", b"%PDF-1.4", "deur.pdf")
    assert "zonder de foto" in zonder and "Deur klemt" in zonder
    rijen = {r["tekst"]: r["afbeelding"] for r in db.execute("SELECT tekst, afbeelding FROM mededelingen")}
    assert rijen["Ruit gebarsten"] and rijen["Deur klemt"] is None
    assert len(list(_prikbordmap(app).iterdir())) == 1
