"""Een wedstrijd die niet meer op voetbal.nl staat (2.37.2, agenda.py). Binnen twee weken gaat hij als afgelast door (zie
test_afgelaste_wedstrijden.py), verder weg verdwijnt hij van de hele site: een club die uit de poule stapt, of een wedstrijd
die naar een andere dag gaat. Komt hij terug, dan staat alles er weer, met wat iemand erbij had aangevinkt. Alles met
verzonnen tegenstanders."""

from datetime import timedelta

import pytest
from conftest import stel_csrf_token_in as _csrf
from test_afgelaste_wedstrijden import _ics, _rij, _ververs
from test_wedstrijd_agenda import DRIE, TWEE, _d, _id, _kies, _titels, _vinkjes, _volg, _wedstrijd

import agenda
import taakstatus
import wedstrijd_agenda
from activiteiten import bouw_dagen
from helpers import bereken_komende_thuiswedstrijden, bereken_wedstrijd_geschiedenis
from helpers.tijd import vandaag_amsterdam
from helpers.wedstrijden import voeg_thuiswedstrijd_toe
from voorspelling import lees_kalender

WEG, AFGELAST, GEWOON = (1, "weg"), (1, "agenda"), (0, None)
SPOOK = "Blauw Geel'15 3-FC Nergens 9"  # de wedstrijd die van voetbal.nl verdwijnt


def _over(dagen):
    return vandaag_amsterdam() + timedelta(days=dagen)


def _thuis(n):
    return f"Blauw Geel'15 3-VV Voorbeeld {n}"


def _feed(*wedstrijden):
    """De agenda van het derde: (dagen vooruit, omschrijving of (omschrijving, status))."""
    return _ics(*[(_d(_over(dagen)), naam) for dagen, naam in wedstrijden])


def _stand(app, naam=SPOOK):
    rij = _rij(app, naam)
    return rij["afgelast"], rij["afgelast_bron"]


# ---------- Verdwijnen en terugkomen ----------


def test_verder_weg_dan_twee_weken_verdwijnt_hij_daarbinnen_gaat_hij_als_afgelast_door(app, db, monkeypatch):
    dichtbij, net_verder = "Blauw Geel'15 3-FC Dichtbij 1", "Blauw Geel'15 3-FC Verder 1"
    _ververs(app, db, monkeypatch, _feed((14, dichtbij), (15, net_verder), (35, SPOOK), (60, _thuis(1))))

    _ververs(app, db, monkeypatch, _feed((60, _thuis(1))))  # drie zijn er weg, maar de agenda heeft er zelf nog maar een
    assert [_stand(app, n) for n in (dichtbij, net_verder, SPOOK)] == [AFGELAST, GEWOON, GEWOON]

    _ververs(app, db, monkeypatch, _feed((20, _thuis(2)), (60, _thuis(1))))
    assert [_stand(app, n) for n in (dichtbij, net_verder, SPOOK, _thuis(1))] == [AFGELAST, WEG, WEG, GEWOON]


def test_komt_hij_terug_dan_staat_hij_er_weer_met_je_keuze(app, db, monkeypatch):
    feed = _feed((35, SPOOK), (60, _thuis(1)))
    _ververs(app, db, monkeypatch, feed)
    _kies(db, _over(35), SPOOK)
    assert _titels(db, vandaag=_over(0)) == ["Bardienst: Blauw-Geel 3 - FC Nergens 9"]

    _ververs(app, db, monkeypatch, _feed((60, _thuis(1))))
    assert _stand(app) == WEG and _titels(db, vandaag=_over(0)) == []

    assert _ververs(app, db, monkeypatch, feed) == 0  # dezelfde rij, geen tweede
    assert _stand(app) == GEWOON and _titels(db, vandaag=_over(0)) == ["Bardienst: Blauw-Geel 3 - FC Nergens 9"]


def test_komt_hij_als_afgelast_terug_dan_staat_hij_er_als_afgelast(app, db, monkeypatch):
    _ververs(app, db, monkeypatch, _feed((35, SPOOK), (60, _thuis(1))))
    _ververs(app, db, monkeypatch, _feed((60, _thuis(1))))
    _ververs(app, db, monkeypatch, _feed((35, (SPOOK, "CANCELLED")), (60, _thuis(1))))
    assert _stand(app) == AFGELAST

    # Haalt voetbal.nl de afgelaste daarna helemaal weg, dan gaat hij hier ook weg.
    _ververs(app, db, monkeypatch, _feed((60, _thuis(1))))
    assert _stand(app) == WEG


def test_wat_weg_is_blijft_weg_als_de_dag_dichterbij_komt(app, db, monkeypatch):
    _ververs(app, db, monkeypatch, _feed((5, SPOOK), (60, _thuis(1))))
    db.execute("UPDATE wedstrijden SET afgelast = 1, afgelast_bron = 'weg' WHERE omschrijving = ?", (SPOOK,))  # al weken
    db.commit()
    _ververs(app, db, monkeypatch, _feed((60, _thuis(1))))
    assert _stand(app) == WEG


@pytest.mark.parametrize("afgelast", [0, 1])
def test_wat_je_zelf_koos_blijft_staan(app, db, monkeypatch, afgelast):
    _ververs(app, db, monkeypatch, _feed((35, SPOOK), (60, _thuis(1))))
    db.execute("UPDATE wedstrijden SET afgelast = ?, afgelast_bron = 'handmatig' WHERE omschrijving = ?", (afgelast, SPOOK))
    db.commit()
    assert voeg_thuiswedstrijd_toe(db, _over(40).isoformat(), "", DRIE, "Zelf toegevoegd") is None

    _ververs(app, db, monkeypatch, _feed((60, _thuis(1))))

    assert _stand(app) == (afgelast, "handmatig")
    assert _stand(app, "Zelf toegevoegd") == (0, "handmatig")


# ---------- Een agenda die zelf niet klopt ----------


def test_een_afgekapte_of_lege_agenda_laat_niets_verdwijnen(app, db, monkeypatch):
    alles = [(dagen, _thuis(dagen)) for dagen in (20, 27, 34, 41, 48, 55)]
    _ververs(app, db, monkeypatch, _feed(*alles))
    for feed in (
        _feed(*alles[:4]),  # houdt twee speeldagen eerder op
        _feed((-7, _thuis(99))),  # alleen nog wat er al gespeeld is
        _feed((90, _thuis(90))),  # bijna alles is weg, op één na
        _feed(),
    ):
        _ververs(app, db, monkeypatch, feed)
        assert {_stand(app, naam) for _, naam in alles} == {GEWOON}


def test_de_laatste_wedstrijd_van_het_seizoen_kan_wel_verdwijnen(app, db, monkeypatch):
    _ververs(app, db, monkeypatch, _feed((20, _thuis(1)), (27, _thuis(2)), (34, SPOOK)))
    _ververs(app, db, monkeypatch, _feed((20, _thuis(1)), (27, _thuis(2))))
    assert _stand(app) == WEG


def test_een_nieuwe_indeling_vervangt_de_oude(app, db, monkeypatch):
    oud = [(dagen, f"Blauw Geel'15 3-FC Oud {dagen}") for dagen in (20, 27, 34, 41)]
    nieuw = [(dagen, f"Blauw Geel'15 3-FC Nieuw {dagen}") for dagen in (20, 27, 34, 41)]
    _ververs(app, db, monkeypatch, _feed(*oud))
    _ververs(app, db, monkeypatch, _feed(*nieuw))
    assert {_stand(app, n) for _, n in oud} == {WEG} and {_stand(app, n) for _, n in nieuw} == {GEWOON}


def test_twee_links_van_hetzelfde_team_zijn_samen_een_agenda(app, db, monkeypatch):
    feeds = {
        "https://voorbeeld.nl/thuis.ics": _feed((20, _thuis(1)), (35, SPOOK), (60, _thuis(2))),
        "https://voorbeeld.nl/alles.ics": _feed((27, _thuis(3)), (60, _thuis(2))),
    }
    db.executemany("INSERT INTO agenda_feeds (url) VALUES (?)", [(url,) for url in feeds])
    db.commit()
    monkeypatch.setattr(agenda, "haal_feed_op", lambda url: (DRIE, agenda._parse_ics(feeds[url])))
    for _ in range(2):
        agenda.ververs_wedstrijden(db_pad=app.config["DATABASE"])
        assert {_stand(app, n) for n in (_thuis(1), _thuis(2), _thuis(3), SPOOK)} == {GEWOON}

    feeds["https://voorbeeld.nl/thuis.ics"] = _feed((20, _thuis(1)), (60, _thuis(2)))  # nu staat hij in geen van beide
    agenda.ververs_wedstrijden(db_pad=app.config["DATABASE"])
    assert _stand(app) == WEG


def test_de_agenda_van_het_ene_team_raakt_een_ander_team_niet(app, db, monkeypatch):
    _wedstrijd(db, _over(35), "12:00", "Blauw Geel'15 2-FC Nergens 9", team=TWEE)
    _ververs(app, db, monkeypatch, _feed((20, _thuis(1)), (60, _thuis(2))))
    assert _stand(app, "Blauw Geel'15 2-FC Nergens 9") == GEWOON


# ---------- Je vinkjes ----------


def test_verzet_naar_een_andere_dag_en_weer_terug_houdt_je_bardienst(app, db, monkeypatch):
    _ververs(app, db, monkeypatch, _feed((35, SPOOK), (60, _thuis(1))))
    _kies(db, _over(35), SPOOK)

    for dag in (49, 35):  # naar een nieuwe dag, en daarna toch weer de oude: die rij was er nog, maar stond op 'weg'
        _ververs(app, db, monkeypatch, _feed((dag, SPOOK), (60, _thuis(1))))
        assert _vinkjes(app) == [(_over(dag).isoformat(), SPOOK, 1, 1)]
        assert _titels(db, vandaag=_over(0)) == ["Bardienst: Blauw-Geel 3 - FC Nergens 9"]


def test_ook_als_de_laatste_van_het_seizoen_naar_voren_gaat(app, db, monkeypatch):
    _ververs(app, db, monkeypatch, _feed((20, _thuis(1)), (41, SPOOK)))
    _kies(db, _over(41), SPOOK)
    _ververs(app, db, monkeypatch, _feed((20, _thuis(1)), (27, SPOOK)))
    assert _vinkjes(app) == [(_over(27).isoformat(), SPOOK, 1, 1)]


def test_een_andere_tegenstander_op_dezelfde_dag_neemt_je_bardienst_over(app, db, monkeypatch):
    _ververs(app, db, monkeypatch, _feed((35, SPOOK), (60, _thuis(1))))
    _kies(db, _over(35), SPOOK)

    _ververs(app, db, monkeypatch, _feed((60, _thuis(1)), (67, _thuis(2))))  # eerst alleen weg
    _ververs(app, db, monkeypatch, _feed((35, _thuis(3)), (60, _thuis(1)), (67, _thuis(2))))  # later een ander

    assert _vinkjes(app) == [(_over(35).isoformat(), _thuis(3), 1, 1)]
    assert _titels(db, vandaag=_over(0)) == ["Bardienst: Blauw-Geel 3 - VV Voorbeeld 3"]


def test_naar_een_uitwedstrijd_of_bij_twijfel_gaat_je_bardienst_niet(app, db, monkeypatch):
    _ververs(app, db, monkeypatch, _feed((35, SPOOK), (60, _thuis(1))))
    _kies(db, _over(35), SPOOK)
    _ververs(app, db, monkeypatch, _feed((35, "FC Elders 1-Blauw Geel'15 3"), (60, _thuis(1))))
    assert _vinkjes(app) == [(_over(35).isoformat(), SPOOK, 1, 1)]

    _ververs(app, db, monkeypatch, _feed((35, _thuis(3)), (35, _thuis(4)), (60, _thuis(1))))
    assert _vinkjes(app) == [(_over(35).isoformat(), SPOOK, 1, 1)]
    assert _titels(db, vandaag=_over(0)) == []


@pytest.mark.parametrize("echte", [SPOOK, _thuis(3)])
def test_de_keuze_bij_een_zelf_toegevoegde_gaat_naar_de_echte(app, db, monkeypatch, echte):
    """De verdwenen wedstrijd komt terug, of het team speelt die dag tegen een ander."""
    _ververs(app, db, monkeypatch, _feed((35, SPOOK), (60, _thuis(1))))
    _ververs(app, db, monkeypatch, _feed((60, _thuis(1))))
    assert voeg_thuiswedstrijd_toe(db, _over(35).isoformat(), "12:00", DRIE, "Het derde speelt toch") is None
    _kies(db, _over(35), "Het derde speelt toch")

    _ververs(app, db, monkeypatch, _feed((35, echte), (60, _thuis(1))))

    assert _vinkjes(app) == [(_over(35).isoformat(), echte, 1, 1)]


# ---------- Hij staat nergens meer en telt nergens mee ----------


def _spook_overal(db):
    """Dezelfde tegenstander vandaag, binnenkort, verder weg en al geweest, thuis en uit, bij een team dat je volgt."""
    _volg(db, (DRIE, "thuis"), (DRIE, "uit"), sinds=_over(-10))
    for dagen in (-4, 0, 3, 30):
        _wedstrijd(db, _over(dagen), "12:00", SPOOK, team=DRIE)
        _wedstrijd(db, _over(dagen), "15:00", "FC Nergens 9-Blauw Geel'15 3", team=DRIE, thuis=0)


def test_hij_staat_op_geen_enkele_pagina_meer(app, ingelogde_client, db):
    """Elke pagina zonder nummer in het adres, en die met een dag of een zoekwoord. Een nieuwe lijst met wedstrijden die
    vergeet de verdwenen weg te laten, valt hier door de mand."""
    from rooktest import te_openen

    _spook_overal(db)
    eigen_agenda = f"/wedstrijden/agenda/{wedstrijd_agenda.maak_link(db, _id(db))}.ics"
    db.commit()
    dagen = [_over(dagen).isoformat() for dagen in (-4, 0, 3, 30)]
    adressen = [url for _, url in te_openen(app)] + [eigen_agenda, "/agenda/koppelen?alles=1", "/zoeken?q=Nergens", "/api/app/agenda?dagen=60"]
    adressen += [f"{pagina}?dag={dag}" for pagina in ("/agenda", "/agenda/koppelen") for dag in dagen]

    def waar():
        return {url for url in adressen if b"FC Nergens 9" in ingelogde_client.get(url).data}

    bekend = {"/agenda", "/wedstrijden", "/agenda/koppelen", "/api/app/agenda", "/zoeken?q=Nergens", eigen_agenda}
    assert bekend <= waar()

    db.execute("UPDATE wedstrijden SET afgelast = 1, afgelast_bron = 'weg'")
    db.commit()
    assert waar() == set()


def test_hij_telt_niet_mee_in_de_lijsten_en_de_prognose(db):
    _spook_overal(db)
    db.execute("UPDATE wedstrijden SET afgelast = 1, afgelast_bron = 'weg'")
    db.commit()

    assert bereken_komende_thuiswedstrijden(db, dagen=60, inclusief_afgelast=True) == []
    assert bereken_wedstrijd_geschiedenis(db, inclusief_afgelast=True) == []
    assert all(not d["wedstrijden"] for d in bouw_dagen(db, _over(0), _over(-5), _over(40)))
    assert lees_kalender(db, _over(3), _over(3))[_over(3)]["wedstrijden"] == 0
    assert wedstrijd_agenda.teams_om_te_volgen(db, _over(0)) == []


def test_club_instellingen_telt_hem_niet_mee(ingelogde_client, db):
    _wedstrijd(db, _over(20), "12:00", _thuis(1), team=DRIE)
    _wedstrijd(db, _over(30), "12:00", SPOOK, team=DRIE)
    db.execute("UPDATE wedstrijden SET afgelast = 1, afgelast_bron = 'weg' WHERE omschrijving = ?", (SPOOK,))
    db.commit()
    assert "<strong>1</strong> komende wedstrijden" in ingelogde_client.get("/club-instellingen").data.decode()


def test_een_verdwenen_wedstrijd_kun_je_zelf_terugzetten(app, client, ingelogde_client, db, monkeypatch):
    _ververs(app, db, monkeypatch, _feed((35, SPOOK), (60, _thuis(1))))
    _kies(db, _over(35), SPOOK)
    _ververs(app, db, monkeypatch, _feed((60, _thuis(1))))

    client.post("/wedstrijden/toevoegen", data={
        "csrf_token": _csrf(client), "datum": _over(35).isoformat(), "tijd": "13:00", "team": DRIE, "omschrijving": SPOOK,
    })

    rij = _rij(app, SPOOK)
    assert (rij["afgelast"], rij["afgelast_bron"], rij["handmatig"], rij["tijd"]) == (0, "handmatig", 1, "13:00")
    assert _titels(db, vandaag=_over(0)) == ["Bardienst: Blauw-Geel 3 - FC Nergens 9"]
    assert "al in de lijst" in voeg_thuiswedstrijd_toe(db, _over(35).isoformat(), "13:00", DRIE, SPOOK)

    _ververs(app, db, monkeypatch, _feed((60, _thuis(1))))  # voetbal.nl heeft hem nog steeds niet: jouw keuze wint
    assert _stand(app) == (0, "handmatig")


# ---------- Wat je ervan ziet bij het verversen ----------


def test_verversen_meldt_hoeveel_er_weg_zijn(app, client, ingelogde_client, db, monkeypatch):
    tweede = "FC Nergens 9-Blauw Geel'15 3"
    _ververs(app, db, monkeypatch, _feed((35, SPOOK), (42, tweede), (60, _thuis(1)), (67, _thuis(2))))

    def ververs(*feed):
        _ververs(app, db, monkeypatch, _feed(*feed))  # zet ook de nagebootste agenda klaar voor de knop
        db.execute("UPDATE wedstrijden SET afgelast = 0, afgelast_bron = NULL")
        db.commit()
        client.post("/club-instellingen/verversen", data={"csrf_token": _csrf(client)})
        return client.get("/club-instellingen").data.decode()

    later = ((60, _thuis(1)), (67, _thuis(2)))
    assert "0 nieuwe wedstrijden toegevoegd." in ververs((35, SPOOK), (42, tweede), *later)
    assert "0 nieuwe wedstrijden toegevoegd, en 1 weggehaald die niet meer op voetbal.nl staat." in ververs((35, SPOOK), *later)
    assert "0 nieuwe wedstrijden toegevoegd, en 2 weggehaald die niet meer op voetbal.nl staan." in ververs(*later)


def test_de_nachtelijke_taak_legt_het_een_keer_vast(app, db, monkeypatch):
    _ververs(app, db, monkeypatch, _feed((35, SPOOK), (60, _thuis(1))))
    _ververs(app, db, monkeypatch, _feed((60, _thuis(1))))
    db.execute("UPDATE wedstrijden SET afgelast = 0, afgelast_bron = NULL")
    db.commit()

    for melding in ("0 nieuwe wedstrijden, 1 niet meer op voetbal.nl", "0 nieuwe wedstrijden"):  # de nacht erna niet weer
        agenda.dagelijkse_taak(db_pad=app.config["DATABASE"])
        assert next(t for t in taakstatus.overzicht(db) if t["sleutel"] == "agenda")["melding"] == melding
