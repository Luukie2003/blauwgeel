from datetime import date, datetime, timedelta

from app import bereken_kassa_telling_status, bereken_laatste_telling_status
from helpers import bouw_taken
from routes.kassa import boek_kassa_mutatie


def test_laatste_telling_status_zonder_tellingen(db):
    resultaat = bereken_laatste_telling_status(db)
    assert resultaat["laatste"] is None
    assert resultaat["ok"] is False


def test_laatste_telling_status_binnen_zeven_dagen_is_groen(db):
    datum = (datetime.now() - timedelta(days=2)).strftime("%Y-%m-%d %H:%M")
    db.execute("INSERT INTO tellingen (datum, naam) VALUES (?, 'Luuk')", (datum,))
    db.commit()

    resultaat = bereken_laatste_telling_status(db)
    assert resultaat["ok"] is True
    assert resultaat["dagen_geleden"] == 2


def test_laatste_telling_status_boven_zeven_dagen_is_rood(db):
    datum = (datetime.now() - timedelta(days=10)).strftime("%Y-%m-%d %H:%M")
    db.execute("INSERT INTO tellingen (datum, naam) VALUES (?, 'Luuk')", (datum,))
    db.commit()

    resultaat = bereken_laatste_telling_status(db)
    assert resultaat["ok"] is False


def test_kassa_status_zonder_wedstrijd_en_nog_nooit_geteld_is_rood(db):
    resultaat = bereken_kassa_telling_status(db)
    assert resultaat["status"] == "rood"


def _voeg_thuiswedstrijd_toe(db, dagen_geleden):
    datum = (date.today() - timedelta(days=dagen_geleden)).isoformat()
    db.execute(
        "INSERT INTO wedstrijden (team, datum, omschrijving, thuis) VALUES ('1e', ?, '1e - Test', 1)",
        (datum,),
    )
    db.commit()


def _sluit_kassatelling_af(db, dagen_geleden, geteld=100.0):
    """Een afgesloten kassatelling. Net als bij het goedkeuren wordt de stand van de kassalade het getelde bedrag."""
    datum = (datetime.now() - timedelta(days=dagen_geleden)).strftime("%Y-%m-%d %H:%M")
    db.execute(
        "INSERT INTO kassa_tellingen (datum, naam, afgesloten, geteld_bedrag) VALUES (?, 'Luuk', 1, ?)",
        (datum, geteld),
    )
    db.execute("UPDATE instellingen SET kassalade_stand = ? WHERE id = 1", (geteld,))
    db.commit()


def _overboeking(db, type_, bedrag, dagen_geleden):
    """Een afdracht (uit de la naar de kluis) of toevoeging (in de la) zoals de site die boekt, een paar dagen terug."""
    boek_kassa_mutatie(db, type_, bedrag, "Luuk", None)
    datum = (datetime.now() - timedelta(days=dagen_geleden)).strftime("%Y-%m-%d %H:%M")
    db.execute("UPDATE kassa_mutaties SET datum = ? WHERE id = (SELECT MAX(id) FROM kassa_mutaties)", (datum,))
    db.commit()


def _taken(db):
    return [t["titel"] for t in bouw_taken(db, "beheerder", None)]


def _open_kassatelling(db, dagen_geleden=0):
    datum = (datetime.now() - timedelta(days=dagen_geleden)).strftime("%Y-%m-%d %H:%M")
    db.execute(
        "INSERT INTO kassa_tellingen (datum, naam, afgesloten) VALUES (?, 'Luuk', 0)", (datum,)
    )
    db.commit()


def test_kassa_status_groen_als_geteld_sinds_wedstrijd(db):
    _voeg_thuiswedstrijd_toe(db, dagen_geleden=3)
    _sluit_kassatelling_af(db, dagen_geleden=1)  # na de wedstrijd

    resultaat = bereken_kassa_telling_status(db)
    assert resultaat["status"] == "groen"


def test_kassa_status_rood_als_deadline_verstreken_zonder_telling(db):
    _voeg_thuiswedstrijd_toe(db, dagen_geleden=5)  # deadline was 3 dagen geleden

    resultaat = bereken_kassa_telling_status(db)
    assert resultaat["status"] == "rood"


def test_kassa_status_neutraal_binnen_de_deadline(db):
    _voeg_thuiswedstrijd_toe(db, dagen_geleden=1)  # deadline pas over 1 dag

    resultaat = bereken_kassa_telling_status(db)
    assert resultaat["status"] == "neutraal"


def test_kassa_status_negeert_telling_van_voor_de_wedstrijd(db):
    _sluit_kassatelling_af(db, dagen_geleden=10)  # oude telling, telt niet mee
    _voeg_thuiswedstrijd_toe(db, dagen_geleden=5)

    resultaat = bereken_kassa_telling_status(db)
    assert resultaat["status"] == "rood"


def test_kassa_status_groen_bij_algemene_zeven_dagen_regel_zonder_wedstrijd(db):
    _sluit_kassatelling_af(db, dagen_geleden=3)  # geen wedstrijd, maar wel recent geteld

    resultaat = bereken_kassa_telling_status(db)
    assert resultaat["status"] == "groen"


def test_kassa_status_rood_boven_zeven_dagen_zonder_wedstrijd(db):
    _sluit_kassatelling_af(db, dagen_geleden=10)  # geen wedstrijd, te lang geleden geteld

    resultaat = bereken_kassa_telling_status(db)
    assert resultaat["status"] == "rood"


def test_kassa_status_wedstrijdregel_gaat_voor_algemene_regel(db):
    """Ook al is er ooit binnen 7 dagen geteld, een wedstrijd van >3 dagen
    geleden zonder telling sindsdien moet toch rood geven."""
    _sluit_kassatelling_af(db, dagen_geleden=6)
    _voeg_thuiswedstrijd_toe(db, dagen_geleden=4)  # na de laatste telling, deadline verstreken

    resultaat = bereken_kassa_telling_status(db)
    assert resultaat["status"] == "rood"


def test_kassa_status_oranje_bij_openstaand_concept(db):
    _open_kassatelling(db)

    resultaat = bereken_kassa_telling_status(db)
    assert resultaat["status"] == "oranje"


def test_kassa_status_concept_gaat_voor_alle_andere_regels(db):
    """Zelfs met een gemiste wedstrijd-deadline moet een openstaand concept
    (de allerlaatste telling) oranje laten zien -- iemand is er al mee
    bezig."""
    _voeg_thuiswedstrijd_toe(db, dagen_geleden=5)
    _open_kassatelling(db, dagen_geleden=0)

    resultaat = bereken_kassa_telling_status(db)
    assert resultaat["status"] == "oranje"


def test_kassa_status_negeert_afgesloten_telling_als_er_daarna_een_concept_is(db):
    _sluit_kassatelling_af(db, dagen_geleden=1)
    _open_kassatelling(db, dagen_geleden=0)  # nieuwere, nog open telling

    resultaat = bereken_kassa_telling_status(db)
    assert resultaat["status"] == "oranje"


# ---------- Een lege kassalade (2.32.1) ----------


def test_kassa_status_lege_la_hoeft_niet_geteld(db):
    """Alles is naar de kluis (de la staat op € 0): dan valt er niets te tellen, ook niet na 10 dagen."""
    _sluit_kassatelling_af(db, dagen_geleden=10, geteld=74.0)
    _overboeking(db, "afdracht", 74.0, dagen_geleden=10)

    resultaat = bereken_kassa_telling_status(db)
    assert resultaat["status"] == "leeg"
    assert resultaat["laatste_kassatelling"] is not None  # op het overzicht blijft de laatste telling staan
    assert "Kassa tellen" not in _taken(db)


def test_kassa_status_lege_la_ook_na_een_wedstrijd(db):
    _sluit_kassatelling_af(db, dagen_geleden=10, geteld=50.0)
    _overboeking(db, "afdracht", 50.0, dagen_geleden=10)
    _voeg_thuiswedstrijd_toe(db, dagen_geleden=5)  # de 3 dagen zijn voorbij, maar er zit niets in de la

    assert bereken_kassa_telling_status(db)["status"] == "leeg"


def test_kassa_status_een_lege_la_geteld(db):
    _sluit_kassatelling_af(db, dagen_geleden=9, geteld=0.0)

    assert bereken_kassa_telling_status(db)["status"] == "leeg"


def test_kassa_status_nooit_geteld_blijft_rood_ook_met_een_stand_van_nul(db):
    """Zonder telling is € 0 niet 'leeg', maar nog niet ingevuld."""
    resultaat = bereken_kassa_telling_status(db)
    assert resultaat["status"] == "rood" and resultaat["tekst"] == "Nog nooit geteld"


def test_kassa_status_concept_gaat_ook_voor_een_lege_la(db):
    _sluit_kassatelling_af(db, dagen_geleden=10, geteld=0.0)
    _open_kassatelling(db)

    assert bereken_kassa_telling_status(db)["status"] == "oranje"


def test_kassa_status_recent_geteld_en_leeg_blijft_geteld(db):
    _sluit_kassatelling_af(db, dagen_geleden=1, geteld=74.0)
    _overboeking(db, "afdracht", 74.0, dagen_geleden=1)

    assert bereken_kassa_telling_status(db)["status"] == "groen"


def test_kassa_status_wisselgeld_in_een_lege_la_is_een_nieuw_begin(db):
    """Na een stop gaat er wisselgeld in de lege la. Dan staat er niet meteen 'Te laat' door de telling van weken
    geleden: de klok begint opnieuw, net als na een telling."""
    _sluit_kassatelling_af(db, dagen_geleden=40, geteld=74.0)
    _overboeking(db, "afdracht", 74.0, dagen_geleden=40)
    _overboeking(db, "toevoeging", 60.0, dagen_geleden=1)

    resultaat = bereken_kassa_telling_status(db)
    assert resultaat["status"] == "neutraal"
    assert resultaat["tekst"].startswith("Sinds ") and "weer geld in de la" in resultaat["tekst"]
    assert "Kassa tellen" not in _taken(db)


def test_kassa_status_na_het_wisselgeld_gelden_de_gewone_regels(db):
    _sluit_kassatelling_af(db, dagen_geleden=40, geteld=74.0)
    _overboeking(db, "afdracht", 74.0, dagen_geleden=40)
    _overboeking(db, "toevoeging", 60.0, dagen_geleden=6)
    _voeg_thuiswedstrijd_toe(db, dagen_geleden=4)  # na het wisselgeld, en de 3 dagen zijn voorbij

    resultaat = bereken_kassa_telling_status(db)
    assert resultaat["status"] == "rood"
    assert resultaat["tekst"].startswith("Nog niet geteld sinds wedstrijd van")
    assert "Kassa tellen" in _taken(db)


def test_kassa_status_bijvullen_van_een_la_met_geld_verandert_niets(db):
    """Alleen geld in een lége la is een nieuw begin. Wisselgeld bij een la waar al geld in zit laat de telling staan."""
    _sluit_kassatelling_af(db, dagen_geleden=10, geteld=74.0)
    _overboeking(db, "toevoeging", 20.0, dagen_geleden=1)

    assert bereken_kassa_telling_status(db)["status"] == "rood"


def test_kassa_status_na_leeg_en_weer_gevuld_telt_het_laatste_vullen(db):
    _sluit_kassatelling_af(db, dagen_geleden=30, geteld=74.0)
    _overboeking(db, "afdracht", 74.0, dagen_geleden=30)
    _overboeking(db, "toevoeging", 40.0, dagen_geleden=20)  # eerste keer gevuld
    _overboeking(db, "afdracht", 40.0, dagen_geleden=12)  # weer leeg
    _overboeking(db, "toevoeging", 50.0, dagen_geleden=2)  # en weer gevuld

    resultaat = bereken_kassa_telling_status(db)
    assert resultaat["status"] == "neutraal"
    assert (date.today() - timedelta(days=2)).strftime("%d-%m") in resultaat["tekst"]


def test_overzicht_toont_een_lege_kassalade(ingelogde_client, db):
    _sluit_kassatelling_af(db, dagen_geleden=10, geteld=74.0)
    _overboeking(db, "afdracht", 74.0, dagen_geleden=10)

    html = ingelogde_client.get("/").data.decode()
    assert 'title="De kassalade is leeg, er valt niets te tellen">Leeg</span>' in html
    assert "Meer dan 7 dagen niet geteld" not in html
