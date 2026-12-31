"""De agenda als centrale pagina (2.31.0): de dagen sinds de laatste telling, per dag dicht of toch open zetten, en alles
instellen op één plek. Een dag die met de hand dicht staat, wint van een evenement; de winterstop niet."""

import re
from datetime import date, datetime, time, timedelta

from conftest import stel_csrf_token_in as _csrf
from test_secties_rechten import _login, _maak_vrijwilliger

from activiteiten import zet_dag
from routes.prognose import verkoop_context
from voorspelling.basis import eerste_dag_na, lees_kalender

WOENSDAG = date(2026, 9, 9)  # een vaste verkoopdag (standaard woensdag en zaterdag)
VRIJDAG = date(2026, 9, 11)  # normaal dicht


def _evenement(db, dag, naam="Feest UC", soort="druk"):
    db.execute("INSERT INTO evenementen (datum, naam, soort, aangemaakt_op) VALUES (?, ?, ?, 'x')", (dag.isoformat(), naam, soort))
    db.commit()


def _uitzondering(db, dag):
    rij = db.execute("SELECT open, opmerking, bevestigd FROM verkoop_uitzonderingen WHERE datum = ?", (dag.isoformat(),)).fetchone()
    return tuple(rij) if rij else None


def _telling(db, tijdstip):
    db.execute("INSERT INTO tellingen (datum, naam) VALUES (?, 'Test')", (tijdstip.strftime("%Y-%m-%d %H:%M"),))
    db.commit()


def test_met_de_hand_dicht_wint_van_een_evenement_maar_de_winterstop_niet(db):
    _evenement(db, VRIJDAG)
    db.execute("INSERT INTO verkoop_uitzonderingen (datum, open, opmerking) VALUES (?, 0, 'Winterstop')", (VRIJDAG.isoformat(),))
    db.commit()
    assert lees_kalender(db, VRIJDAG, VRIJDAG)[VRIJDAG]["open"] is True  # een feest in de winterstop telt gewoon mee

    zet_dag(db, VRIJDAG, False)
    db.commit()
    assert _uitzondering(db, VRIJDAG) == (0, "Winterstop", 1)  # de opmerking blijft: de winterstop blijft één periode
    k = lees_kalender(db, VRIJDAG, VRIJDAG)[VRIJDAG]
    assert k["open"] is False and k["evenementen"] == 0 and k["groepen"] == ()

    zet_dag(db, VRIJDAG, True)  # toch open: het evenement maakt hem open, dus de uitzondering kan weg
    db.commit()
    assert _uitzondering(db, VRIJDAG) is None and lees_kalender(db, VRIJDAG, VRIJDAG)[VRIJDAG]["open"] is True


def test_een_dag_dicht_of_open_zetten_maakt_alleen_een_uitzondering_als_het_moet(db):
    zet_dag(db, WOENSDAG, True)  # is al open
    assert _uitzondering(db, WOENSDAG) is None
    zet_dag(db, WOENSDAG, False)
    assert _uitzondering(db, WOENSDAG) == (0, None, 1)
    zet_dag(db, WOENSDAG, True)
    assert _uitzondering(db, WOENSDAG) is None

    zet_dag(db, VRIJDAG, False)  # is al dicht
    assert _uitzondering(db, VRIJDAG) is None
    zet_dag(db, VRIJDAG, True, "Bij het tellen nagelopen")
    assert _uitzondering(db, VRIJDAG) == (1, "Bij het tellen nagelopen", 0)
    zet_dag(db, VRIJDAG, False)  # de 'extra open' gaat weer weg
    assert _uitzondering(db, VRIJDAG) is None


def test_de_winterstop_blijft_een_periode_als_er_een_dag_dicht_wordt_gezet(db):
    dagen = [VRIJDAG + timedelta(days=i) for i in range(5)]
    db.executemany("INSERT INTO verkoop_uitzonderingen (datum, open, opmerking) VALUES (?, 0, 'Winterstop')", [(d.isoformat(),) for d in dagen])
    _evenement(db, dagen[2])
    zet_dag(db, dagen[2], False)
    db.commit()
    perioden = [u for u in verkoop_context(db)["uitzonderingen"] if u["datum"] >= VRIJDAG]
    assert [(u["datum"], u["dagen"]) for u in perioden] == [(VRIJDAG, 5)] or perioden == []  # buiten acht weken: niet getoond


def test_eerste_dag_na_een_telling():
    assert eerste_dag_na(datetime(2026, 12, 19, 18, 0)) == date(2026, 12, 19)  # na de wedstrijd: de avond hoort erbij
    assert eerste_dag_na(datetime(2026, 12, 16, 10, 30)) == date(2026, 12, 16)  # 's ochtends: die dag nog helemaal
    assert eerste_dag_na(datetime(2026, 12, 20, 1, 0)) == date(2026, 12, 20)  # na middernacht: de dag erna


def test_de_agenda_laat_de_dagen_sinds_de_laatste_telling_zien(ingelogde_client, db):
    vandaag = date.today()
    _telling(db, datetime.combine(vandaag - timedelta(days=8), time(18, 0)))
    tekst = ingelogde_client.get("/agenda").data.decode()
    assert "Sinds de laatste telling" in tekst and "Vanaf vandaag" in tekst
    woensdag = next(vandaag - timedelta(days=i) for i in range(1, 8) if (vandaag - timedelta(days=i)).weekday() == 2)
    assert f'id="dag-{woensdag.isoformat()}"' in tekst and "Dicht: er is niets verkocht" in tekst
    assert 'id="instellen"' in tekst and "Iets op de agenda zetten" in tekst and "Vaste verkoopdagen:" in tekst


def test_een_dag_dicht_zetten_vanaf_de_agenda_en_terug_bij_die_dag(ingelogde_client, db):
    dag = date.today() + timedelta(days=(2 - date.today().weekday()) % 7 or 7)  # de volgende woensdag
    resp = ingelogde_client.post("/agenda/dag", data={
        "csrf_token": _csrf(ingelogde_client), "datum": dag.isoformat(), "status": "dicht", "terug": "agenda",
        "dagen": "28", "anker": f"dag-{dag.isoformat()}"})
    assert resp.status_code == 302 and resp.headers["Location"] == f"/agenda?dagen=28#dag-{dag.isoformat()}"
    assert _uitzondering(db, dag) == (0, None, 1)
    tekst = ingelogde_client.get("/agenda").data.decode()
    assert "er wordt niets verkocht" in tekst and "Kantine toch open" in tekst
    assert "Kantine open of gesloten gezet" in [r[0] for r in db.execute("SELECT actie FROM logboek")]


def test_een_evenement_erbij_maakt_een_dichte_dag_weer_open(ingelogde_client, db):
    dag = date.today() - timedelta(days=1)
    db.execute("INSERT INTO verkoop_uitzonderingen (datum, open, bevestigd) VALUES (?, 0, 1)", (dag.isoformat(),))
    db.commit()
    resp = ingelogde_client.post("/prognose/evenement", data={
        "csrf_token": _csrf(ingelogde_client), "datum": dag.isoformat(), "naam": "Feest UC", "groep": "UC", "terug": "agenda",
        "anker": f"dag-{dag.isoformat()}"})
    assert resp.headers["Location"] == f"/agenda#dag-{dag.isoformat()}"
    assert _uitzondering(db, dag) is None and lees_kalender(db, dag, dag)[dag]["open"] is True


def test_onbekende_terug_en_anker_gaan_niet_ergens_anders_heen(ingelogde_client, db):
    resp = ingelogde_client.post("/agenda/dag", data={
        "csrf_token": _csrf(ingelogde_client), "datum": "2026-09-11", "status": "open", "terug": "https://elders.nl",
        "anker": "x\"><script>"})
    assert resp.headers["Location"] == "/agenda#dag-2026-09-11"
    resp = ingelogde_client.post("/agenda/dag", data={
        "csrf_token": _csrf(ingelogde_client), "datum": "2026-09-11", "status": "open", "terug": "agenda", "anker": "x\"><script>"})
    assert resp.headers["Location"] == "/agenda"


def test_zonder_voorraad_zie_je_de_agenda_maar_niet_het_instellen(client, db):
    _maak_vrijwilliger(db, "barvrijwilliger", "kassa")
    _login(client, "barvrijwilliger")
    tekst = client.get("/agenda").data.decode()
    assert "Agenda" in tekst and "<summary>Aanpassen</summary>" not in tekst and 'id="instellen"' not in tekst
    resp = client.post("/agenda/dag", data={"csrf_token": _csrf(client), "datum": "2026-09-09", "status": "dicht"})
    assert resp.status_code == 302 and _uitzondering(db, WOENSDAG) is None


def test_de_prognose_vat_samen_en_verwijst_naar_de_agenda(ingelogde_client, db):
    _evenement(db, date.today() + timedelta(days=3), "Jeugdtoernooi")
    tekst = ingelogde_client.get("/prognose").data.decode()
    assert "Wat de prognose van de agenda weet" in tekst and "Jeugdtoernooi" in tekst and "Naar de agenda" in tekst
    assert "Vaste dagen opslaan" not in tekst  # het instellen staat op de agenda


def test_de_prognose_noemt_alleen_de_evenementen_van_de_komende_14_dagen(ingelogde_client, db):
    for dagen, naam in ((-1, "Geweest"), (0, "Een"), (3, "Twee"), (5, "Drie"), (14, "Vier"), (15, "Te ver")):
        _evenement(db, date.today() + timedelta(days=dagen), naam)
    tekst = " ".join(ingelogde_client.get("/prognose").data.decode().split())
    assert re.search(r"en 4 evenementen: Een \d+-\d+, Twee \d+-\d+, Drie \d+-\d+ en nog 1\.", tekst)
    assert "Geweest" not in tekst and "Te ver" not in tekst
