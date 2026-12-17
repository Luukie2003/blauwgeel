"""2.29.0: een product op 0 komt vanzelf als uitverkocht op de tv, en is weer te koop zodra er weer voorraad is. Met de hand
(op de Zebra, de tablet of de site) blijft het gewoon kunnen, en wat iemand zelf kiest blijft staan."""

import re
from pathlib import Path

import pytest

import facturen
from conftest import stel_csrf_token_in as _csrf
from database.migraties import _m8_wat_op_is_staat_op_de_tv_als_uitverkocht
from helpers import tv_melding, werk_uitverkocht_bij
from test_app_api import _post, app_client  # noqa: F401 (fixture)
from test_productkaart_en_controle import _formulier, _product

PROJECT = Path(__file__).resolve().parent.parent


def _op_de_tv(db, naam="Twix", voorraad=5, **velden):
    return _product(db, naam, voorraad=voorraad, toon_op_kiosk=1, **velden)


def _uit(db, pid):
    return bool(db.execute("SELECT kiosk_uitverkocht FROM producten WHERE id = ?", (pid,)).fetchone()[0])


def _zet(db, pid, uitverkocht=1, **velden):
    for kolom, waarde in {"kiosk_uitverkocht": uitverkocht, **velden}.items():
        db.execute(f"UPDATE producten SET {kolom} = ? WHERE id = ?", (waarde, pid))
    db.commit()


def _boek(client, pid, mtype, aantal):
    return client.post("/boeken", data={"csrf_token": _csrf(client), "product_id": pid, "type": mtype, "aantal": str(aantal)},
                       follow_redirects=True).data.decode()


def _tel(client, waarden):
    return client.post("/tellen", data={"csrf_token": _csrf(client), **{f"geteld_{pid}": str(n) for pid, n in waarden.items()}},
                       follow_redirects=True).data.decode()


# ---------- De regel ----------


@pytest.mark.parametrize("oud, nieuw, geteld, was, wordt", [
    (5, 0, False, False, True),  # de laatste eruit geboekt
    (2, -1, False, False, True),  # meer eruit dan de site wist
    (5, 0, True, False, True),  # op 0 geteld
    (0, 0, True, False, True),  # weer op 0 geteld: er ligt echt niets
    (0, 24, False, True, False),  # een levering
    (-3, 4, False, True, False),
    (0, 3, True, True, False),  # bij het tellen lag er toch nog iets
    (0, -2, False, False, False),  # stond al op 0 en iemand boekt er toch iets uit: dan was het er dus nog
    (5, 3, False, False, False),
    (24, 5, True, False, False),
    # Met de hand op uitverkocht terwijl de site nog voorraad kent: dat blijft staan tot iemand het terugzet.
    (5, 3, False, True, True),
    (5, 3, True, True, True),
    (5, 29, False, True, True),
    (5, 0, True, True, True),
])
def test_wanneer_de_site_iets_verandert(db, oud, nieuw, geteld, was, wordt):
    pid = _op_de_tv(db, voorraad=nieuw, kiosk_uitverkocht=int(was))
    uitkomst = werk_uitverkocht_bij(db, pid, oud, nieuw, geteld=geteld)
    assert _uit(db, pid) is wordt
    assert uitkomst == (None if was == wordt else ("op" if wordt else "terug", "Twix"))


@pytest.mark.parametrize("velden", [
    {"niet_tellen": 1},  # een kassaknop
    {"eenheid": "Fust", "glazen_per_fust": 60, "prijs_per_glas": 2.0},  # er kan er nog een op de tap zitten
    {"eenheid": "Fles", "glazen_per_fust": 14, "prijs_per_glas": 2.5},  # een open fles
    {"actief": 0},
])
def test_wat_je_zelf_op_uitverkocht_zet(db, velden):
    pid = _op_de_tv(db, voorraad=0, **velden)
    assert werk_uitverkocht_bij(db, pid, 3, 0, geteld=True) is None and not _uit(db, pid)
    # Weer te koop zodra er iets is: dat mag de site wel.
    _zet(db, pid)
    werk_uitverkocht_bij(db, pid, 0, 4)
    assert not _uit(db, pid)


def test_de_keuken_blijft_helemaal_handwerk(db):
    pid = _op_de_tv(db, "Patat", voorraad=0, categorie="Keuken")
    assert werk_uitverkocht_bij(db, pid, 3, 0, geteld=True) is None and not _uit(db, pid)
    _zet(db, pid)
    assert werk_uitverkocht_bij(db, pid, 0, 40) is None and _uit(db, pid)


def test_alleen_melden_wat_op_de_tv_te_zien_is(db):
    pid = _product(db, "Kauwgom", voorraad=0)  # niet op het prijzenscherm
    assert werk_uitverkocht_bij(db, pid, 2, 0) is None
    assert _uit(db, pid)  # wel onthouden: komt het later op het scherm, dan klopt het meteen
    _zet(db, pid, uitverkocht=0)
    db.execute("UPDATE kiosk_prijzen_instellingen SET uitgelicht_product_id = ? WHERE id = 1", (pid,))
    assert werk_uitverkocht_bij(db, pid, 2, 0) == ("op", "Kauwgom")  # uitgelicht: staat er wel
    assert werk_uitverkocht_bij(db, 999999, 2, 0) is None


def test_wat_op_inactief_gaat_verdwijnt_van_de_tv(ingelogde_client, db):
    pid = _op_de_tv(db, voorraad=2, auto_inactief_bij_nul=1)
    tekst = _boek(ingelogde_client, pid, "uit", 2)
    assert "automatisch op inactief gezet" in tekst and "Op de tv" not in tekst
    # Komt er weer iets binnen en zet je het product weer aan, dan is het gewoon te koop.
    data = _formulier(ingelogde_client, naam="Twix", toon_op_kiosk="on", kiosk_uitverkocht="on", voorraad="24", actief="on")
    tekst = ingelogde_client.post(f"/producten/{pid}/bewerken", data=data, follow_redirects=True).data.decode()
    assert "Op de tv weer te koop: Twix." in tekst and not _uit(db, pid)


def test_de_melding():
    assert tv_melding([]) == tv_melding([None, None]) == ""
    assert tv_melding([None, ("op", "Mars")]) == "Op de tv nu uitverkocht: Mars."
    assert tv_melding([("op", "Mars"), ("terug", "Cola"), ("op", "Twix"), ("op", "Fanta")]) == (
        "Op de tv nu uitverkocht: Mars, Twix en Fanta. Op de tv weer te koop: Cola.")


# ---------- Overal waar de voorraad verandert ----------


def test_boeken_op_de_site(ingelogde_client, db):
    pid = _op_de_tv(db, voorraad=3)
    assert "Op de tv nu uitverkocht" not in _boek(ingelogde_client, pid, "uit", 2)
    assert "Op de tv nu uitverkocht: Twix." in _boek(ingelogde_client, pid, "uit", 1)
    assert _uit(db, pid)
    assert "Op de tv weer te koop: Twix." in _boek(ingelogde_client, pid, "in", 24)
    assert not _uit(db, pid)


def test_tellen_op_de_site(ingelogde_client, db):
    op, terug, gewoon = _op_de_tv(db, "Twix"), _op_de_tv(db, "Mars", voorraad=0, kiosk_uitverkocht=1), _op_de_tv(db, "Nuts")
    tekst = _tel(ingelogde_client, {op: 0, terug: 3, gewoon: 4})
    assert "Op de tv nu uitverkocht: Twix. Op de tv weer te koop: Mars." in tekst
    assert [_uit(db, p) for p in (op, terug, gewoon)] == [True, False, False]
    # En op het scherm zelf: de poll geeft de naam mee voor de melding.
    assert ingelogde_client.get("/kiosk/prijzen/versie").get_json()["uitverkocht"] == ["Twix"]


def test_een_levering_inboeken(ingelogde_client, db):
    pid = _op_de_tv(db, voorraad=0, kiosk_uitverkocht=1)
    resp = ingelogde_client.post("/leveringen/inboeken", data={"csrf_token": _csrf(ingelogde_client), f"aantal_{pid}": "1"},
                                 follow_redirects=True)
    assert "Op de tv weer te koop: Twix." in resp.data.decode() and not _uit(db, pid)


def test_een_factuur_inboeken(ingelogde_client, db):
    leeg = _op_de_tv(db, voorraad=0, kiosk_uitverkocht=1)
    met_de_hand = _op_de_tv(db, "Mars", voorraad=5, kiosk_uitverkocht=1)
    ronde_id = facturen.start_ronde(db)
    for pid in (leeg, met_de_hand):
        assert facturen.voeg_handmatig_toe(db, ronde_id, pid, 24, "") is None
    resp = ingelogde_client.post(f"/facturen/{ronde_id}/afronden", data={"csrf_token": _csrf(ingelogde_client)},
                                 follow_redirects=True)
    assert "Op de tv weer te koop: Twix." in resp.data.decode()
    assert not _uit(db, leeg) and _uit(db, met_de_hand)


def test_een_bestelling_inboeken_corrigeren_en_verwijderen(ingelogde_client, db):
    pid, extra = _op_de_tv(db, voorraad=0, kiosk_uitverkocht=1), _op_de_tv(db, "Mars", voorraad=0, kiosk_uitverkocht=1)
    ingelogde_client.post("/bestellijst/nieuw", data={"csrf_token": _csrf(ingelogde_client), f"aantal_{pid}": "1"})
    bestelling, regel = db.execute("SELECT bestelling_id, id FROM bestelregels ORDER BY id DESC LIMIT 1").fetchone()

    def boek_in(**velden):
        data = {"csrf_token": _csrf(ingelogde_client), **velden}
        return ingelogde_client.post(f"/bestellingen/{bestelling}/inboeken", data=data, follow_redirects=True).data.decode()

    tekst = boek_in(**{f"binnen_{regel}": "on", f"ontvangen_{regel}": "1", "nieuw_product_id": extra, "nieuw_aantal": "1"})
    assert "Op de tv weer te koop: Twix en Mars." in tekst
    assert not _uit(db, pid) and not _uit(db, extra)
    # Toch niet binnen: de voorraad gaat terug naar 0.
    mars = db.execute("SELECT id FROM bestelregels WHERE product_id = ?", (extra,)).fetchone()[0]
    assert "Op de tv nu uitverkocht: Twix." in boek_in(**{f"binnen_{mars}": "on", f"ontvangen_{mars}": "1"})
    assert _uit(db, pid) and not _uit(db, extra)
    resp = ingelogde_client.post(f"/bestellingen/{bestelling}/verwijderen", data={"csrf_token": _csrf(ingelogde_client)},
                                 follow_redirects=True)
    assert "Op de tv nu uitverkocht: Mars." in resp.data.decode() and _uit(db, extra)


def test_een_telling_corrigeren(ingelogde_client, db):
    pid = _op_de_tv(db, voorraad=4)
    _tel(ingelogde_client, {pid: 2})
    regel = db.execute("SELECT id FROM telling_regels WHERE product_id = ?", (pid,)).fetchone()[0]

    def corrigeer(geteld):
        data = {"csrf_token": _csrf(ingelogde_client), "geteld_aantal": str(geteld), "voorraad_aanpassen": "1"}
        return ingelogde_client.post(f"/tellingen/regels/{regel}/corrigeren", data=data, follow_redirects=True).data.decode()

    assert "Op de tv nu uitverkocht: Twix." in corrigeer(0) and _uit(db, pid)
    assert "Op de tv weer te koop: Twix." in corrigeer(3) and not _uit(db, pid)


def test_de_voorraad_op_de_productkaart(ingelogde_client, db):
    pid = _op_de_tv(db, voorraad=4)

    def bewaar(**velden):
        data = _formulier(ingelogde_client, naam="Twix", toon_op_kiosk="on", **velden)
        return ingelogde_client.post(f"/producten/{pid}/bewerken", data=data, follow_redirects=True).data.decode()

    assert "Op de tv nu uitverkocht: Twix." in bewaar(voorraad="0") and _uit(db, pid)
    assert "Op de tv" not in bewaar(voorraad="0", kiosk_uitverkocht="on") and _uit(db, pid)  # er verandert niets
    assert "Op de tv weer te koop: Twix." in bewaar(voorraad="6", kiosk_uitverkocht="on") and not _uit(db, pid)
    # Wie zelf het vinkje omzet, heeft het laatste woord: ook als de voorraad tegelijk verandert.
    bewaar(voorraad="8", kiosk_uitverkocht="on")
    assert _uit(db, pid)
    _zet(db, pid, voorraad=0)
    bewaar(voorraad="0")
    assert not _uit(db, pid)


def test_nergens_vergeten():
    """Elke plek die producten.voorraad verandert, hoort werk_uitverkocht_bij aan te roepen. Alleen de keuken niet."""
    wijzigt = re.compile(r"UPDATE producten\s+SET[^\"]*?(?<![a-z_])voorraad = ", re.S)
    for bestand in [*PROJECT.glob("*.py"), *PROJECT.glob("routes/**/*.py"), *PROJECT.glob("helpers/*.py")]:
        tekst = bestand.read_text(encoding="utf-8")
        plekken = len(wijzigt.findall(tekst))
        if plekken and bestand.name not in ("keukenbeheer.py", "keuken_opzetten.py", "importeer_producten.py"):
            aangeroepen = len(re.findall(r"(?<!def )werk_uitverkocht_bij\(", tekst))
            assert aangeroepen >= plekken, f"{bestand.name}: {plekken} plekken, {aangeroepen} keer aangeroepen"


# ---------- Met de hand, en de app op de Zebra ----------


def test_op_de_zebra_zelf_uitverkocht_zetten_blijft_staan(app_client, db):  # noqa: F811
    """Het raakt op terwijl de site nog 5 denkt te hebben: op de Zebra zet je het op uitverkocht. Dat blijft staan bij het
    tellen en na een levering, en de Zebra vraagt na het inboeken zelf of het weer te koop moet."""
    pid = _op_de_tv(db)
    assert _post(app_client, f"/api/app/producten/{pid}/uitverkocht", uitverkocht=True).status_code == 200
    _post(app_client, "/api/app/tellen/bevestigen", waarden={str(pid): 3})
    assert _uit(db, pid)
    antwoord = _post(app_client, f"/api/app/producten/{pid}/boeken", type="in", aantal=24).get_json()
    assert antwoord["waarschuwing"] is None  # alleen zonder waarschuwing stelt de app zijn vraag (ProductActivity.kt)
    assert _uit(db, pid)
    assert app_client.get(f"/api/app/producten/{pid}").get_json()["info"]["uitverkocht_op_scherm"] is True
    assert _post(app_client, f"/api/app/producten/{pid}/uitverkocht", uitverkocht=False).status_code == 200
    assert not _uit(db, pid)


def test_met_de_hand_weer_te_koop_terwijl_de_voorraad_op_0_staat(app_client, db):  # noqa: F811
    pid = _op_de_tv(db, voorraad=2)
    antwoord = _post(app_client, f"/api/app/producten/{pid}/boeken", type="uit", aantal=2).get_json()
    assert antwoord["waarschuwing"] == "Op de tv nu uitverkocht: Twix." and _uit(db, pid)
    _post(app_client, f"/api/app/producten/{pid}/uitverkocht", uitverkocht=False)  # er lag nog een doos
    _post(app_client, f"/api/app/producten/{pid}/boeken", type="uit", aantal=1)
    assert not _uit(db, pid)


def test_de_zebra_vraagt_niets_als_de_site_het_al_gedaan_heeft(app_client, db):  # noqa: F811
    pid = _op_de_tv(db, voorraad=0, kiosk_uitverkocht=1)
    antwoord = _post(app_client, f"/api/app/producten/{pid}/boeken", type="in", aantal=24).get_json()
    assert antwoord["waarschuwing"] == "Op de tv weer te koop: Twix." and not _uit(db, pid)


def test_de_zebra_vraagt_niets_over_een_product_dat_niet_op_de_tv_staat(app_client, db):  # noqa: F811
    pid = _product(db, "Kauwgom", voorraad=0, kiosk_uitverkocht=1, toon_op_kiosk=0)
    assert app_client.get(f"/api/app/producten/{pid}").get_json()["info"]["uitverkocht_op_scherm"] is False


def test_de_knoppen_bij_het_prijzenscherm(ingelogde_client, db):
    db.execute("UPDATE producten SET toon_op_kiosk = 0")
    db.commit()
    assert 'id="uitverkocht"' not in ingelogde_client.get("/kiosk/prijzen/instellingen").data.decode()
    op, te_koop = _op_de_tv(db, "Twix", kiosk_uitverkocht=1), _op_de_tv(db, "Mars")
    uitgelicht = _product(db, "Snack van de week", toon_op_kiosk=0)
    db.execute("UPDATE kiosk_prijzen_instellingen SET uitgelicht_product_id = ? WHERE id = 1", (uitgelicht,))
    db.commit()
    blok = ingelogde_client.get("/kiosk/prijzen/instellingen").data.decode().split('id="uitverkocht"')[1].split("</script>")[0]
    knoppen = re.findall(r'class="kt-chip( kt-chip--uit)?"\s+aria-pressed="(true|false)"[^>]*>([^<]+)<', blok)
    assert {(naam, stand) for _, stand, naam in knoppen} == {("Twix", "true"), ("Mars", "false"), ("Snack van de week", "false")}
    resp = ingelogde_client.post(f"/kiosk/prijzen/product/{op}/uitverkocht", data={"csrf_token": _csrf(ingelogde_client)})
    assert resp.headers["Location"].endswith("/kiosk/prijzen/instellingen#uitverkocht") and not _uit(db, op)
    ajax = ingelogde_client.post(f"/kiosk/prijzen/product/{te_koop}/uitverkocht", data={"csrf_token": _csrf(ingelogde_client)},
                                 headers={"X-Requested-With": "fetch"}).get_json()
    assert ajax["kiosk_uitverkocht"] == 1 and _uit(db, te_koop)
    assert "/kiosk/prijzen/instellingen#uitverkocht" in ingelogde_client.get("/kiosk").data.decode()


# ---------- Wat bij het live zetten al op was ----------


def test_wat_al_op_was_wordt_een_keer_bijgewerkt(ingelogde_client, db):
    op, over, per_glas, keuken = (_op_de_tv(db, "Twix"), _op_de_tv(db, "Mars"), _op_de_tv(db, "Fust", glazen_per_fust=60),
                                  _op_de_tv(db, "Patat", categorie="Keuken", voorraad=0))
    nooit_geteld = _op_de_tv(db, "Nieuw", voorraad=0)
    _tel(ingelogde_client, {op: 0, over: 3, per_glas: 0})
    db.execute("UPDATE producten SET kiosk_uitverkocht = 0")
    _m8_wat_op_is_staat_op_de_tv_als_uitverkocht(db)
    assert [_uit(db, p) for p in (op, over, per_glas, keuken, nooit_geteld)] == [True, False, False, False, False]
