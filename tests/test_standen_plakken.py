"""Een stand van voetbal.nl plakken (2.30.0, standen_plakken.py): lezen, de poule herkennen, overnemen. De teams zijn verzonnen,
de schrijfwijzen niet: een nummer, een jaartal, O23-1 en 18+1 in de naam."""

import pytest
from conftest import stel_csrf_token_in as _csrf
from helpers import club_van_team_naam

import standen_plakken
from standen_plakken import StandFout, lees

KOP = ["#", "Team", "G", "W", "GL", "V", "P", "+", "-", "PM"]
STAND = [
    (1, "Groen Wit 6", 7, 6, 1, 0, 19, 30, 8, 0),
    (2, "Blauw Geel'15 2", 7, 6, 0, 1, 18, 25, 9, 0),
    (3, "Haven 2", 6, 4, 0, 2, 12, 14, 8, 0),
    (4, "Snelheid 1897 7", 6, 2, 0, 4, 5, 10, 19, 1),
    (5, "HFC '15 6", 5, 0, 1, 4, 1, 3, 21, 0),
]


def _tekst(stand=STAND, tussen="\t", kop=True):
    regels = [tussen.join(KOP)] if kop else []
    return "\n".join(regels + [tussen.join(str(x) for x in rij) for rij in stand])


def _zet_klaar(db, teams, poule="za2", eigen="Blauw Geel'15 2"):
    for i, (naam, w, gl, v) in enumerate(teams):
        db.execute("""INSERT INTO kiosk_stand_teams (poule, naam, club, eigen_team, volgorde, gewonnen, gelijk, verloren)
                      VALUES (?, ?, ?, ?, ?, ?, ?, ?)""", (poule, naam, club_van_team_naam(naam), int(naam == eigen), i, w, gl, v))
    db.commit()


def _stand(db, poule="za2"):
    return [(r["naam"], r["gewonnen"], r["gelijk"], r["verloren"]) for r in db.execute(
        "SELECT * FROM kiosk_stand_teams WHERE poule = ? ORDER BY volgorde, id", (poule,))]


OUD = [("Blauw Geel'15 2", 5, 0, 1), ("Groen Wit 6", 5, 1, 0), ("Haven 2", 4, 0, 1), ("HFC '15 6", 0, 1, 3), ("Snelheid 1897 7", 2, 0, 3)]
NIEUW = [(n, w, gl, v) for _, n, _g, w, gl, v, *_ in STAND]


# ---------- Lezen ----------


@pytest.mark.parametrize("tekst", [
    _tekst(), _tekst(tussen="\n"), _tekst(tussen=" "), _tekst(kop=False), _tekst(tussen="\t\n"), _tekst().replace("\t", " \t "),
    "Stand algemeen\nPeriode 1\n" + _tekst(tussen="\n") + "\nAdvertentie\nMeer van voetbal.nl\n12",
])
def test_lezen_zoals_het_uit_het_klembord_komt(tekst):
    (tabel,) = lees(tekst)
    assert [(t["naam"], t["gewonnen"], t["gelijk"], t["verloren"]) for t in tabel] == NIEUW
    assert [t["punten"] for t in tabel] == [19, 18, 12, 5, 1]
    assert [t["mindering"] for t in tabel] == [0, 0, 0, 1, 0]


def test_meer_poules_na_elkaar_en_een_begin_van_het_seizoen():
    ander = [(1, "Zuid 18+1", 0, 0, 0, 0, 0, 0, 0, 0), (2, "Haven 2", 0, 0, 0, 0, 0, 0, 0, 0)]
    for tussen in ("\t", "\n", " "):
        een, twee = lees(_tekst(tussen=tussen) + "\n" + _tekst(ander, tussen))
        assert len(een) == 5 and [t["naam"] for t in twee] == ["Zuid 18+1", "Haven 2"]


def test_een_site_met_de_punten_achteraan():
    (tabel,) = lees("\n".join(f"{p}\t{n}\t{g}\t{w}\t{gl}\t{v}\t{voor}\t{tegen}\t{voor - tegen}\t{pt}"
                              for p, n, g, w, gl, v, pt, voor, tegen, pm in STAND if not pm))
    assert [(t["gespeeld"], t["punten"]) for t in tabel] == [(7, 19), (7, 18), (6, 12), (5, 1)]


def test_onzin_en_getallen_die_niet_kloppen():
    for tekst in ("", "Hallo", "1 2 3 4 5 6 7 8", "Groen Wit 6\t7\t6\t1\t0\t19"):
        with pytest.raises(StandFout, match="geen stand"):
            lees(tekst)
    with pytest.raises(StandFout, match="Bij Haven 2 kloppen de getallen niet: 6 gespeeld, 5 gewonnen"):
        lees(_tekst([*STAND[:2], (3, "Haven 2", 6, 5, 0, 2, 12, 14, 8, 0), *STAND[3:]]))


# ---------- Overnemen ----------


def test_dezelfde_teams_staan_er_in_een_keer_goed_in(ingelogde_client, client, db):
    _zet_klaar(db, OUD)
    ids = {r["naam"]: r["id"] for r in db.execute("SELECT id, naam FROM kiosk_stand_teams")}

    tekst = ingelogde_client.post("/kiosk/scherm/standen/plakken", data={
        "csrf_token": _csrf(ingelogde_client), "tekst": _tekst(tussen="\n")}, follow_redirects=True).data.decode()

    assert "Bijgewerkt: ZA 2 (wij staan 2e met 18 punten)." in tekst and "bijgewerkt " in tekst
    assert _stand(db) == NIEUW
    assert {r["naam"]: r["id"] for r in db.execute("SELECT id, naam FROM kiosk_stand_teams")} == ids
    # De punten in mindering gaan er op de dia af.
    dia = client.get("/kiosk/scherm").data.decode()
    stuk = dia[dia.index("Snelheid 1897 7"):]
    assert ">5<" in stuk[:stuk.index("HFC")]


def test_een_eigen_kortere_naam_blijft_staan_en_wordt_onthouden(ingelogde_client, db):
    _zet_klaar(db, [("Snelheid 7" if n.startswith("Snelheid") else n, w, gl, v) for n, w, gl, v in OUD])
    data = {"csrf_token": _csrf(ingelogde_client), "tekst": _tekst()}
    # De eerste keer laat de site het zien, want de naam is niet precies gelijk.
    tekst = ingelogde_client.post("/kiosk/scherm/standen/plakken", data=data).data.decode()
    assert "Stand overnemen" in tekst and "voetbal.nl: Snelheid 1897 7" in tekst and _stand(db)[0][0] == "Blauw Geel&#39;15 2".replace("&#39;", "'")
    ingelogde_client.post("/kiosk/scherm/standen/plakken", data={**data, "actie": "overnemen", "poule_0": "za2"})
    assert [r[0] for r in _stand(db)] == ["Groen Wit 6", "Blauw Geel'15 2", "Haven 2", "Snelheid 7", "HFC '15 6"]
    # De tweede keer weet de site het.
    (deel,) = standen_plakken.voorstel(db, lees(_tekst()))
    assert deel["direct"]


def test_een_nieuwe_competitie_vraagt_eerst(ingelogde_client, db):
    _zet_klaar(db, OUD)
    voorjaar = [(1, "Blauw Geel '15 2", 1, 1, 0, 0, 3, 4, 1, 0), (2, "Noord 3", 1, 0, 0, 1, 0, 1, 4, 0), (3, "Haven 3", 0, 0, 0, 0, 0, 0, 0, 0)]
    data = {"csrf_token": _csrf(ingelogde_client), "tekst": _tekst(voorjaar)}

    tekst = ingelogde_client.post("/kiosk/scherm/standen/plakken", data=data).data.decode()
    assert "3 teams, 2 nieuw, 4 eraf" in tekst and "minder wedstrijden dan nu" in tekst
    assert "Haven 2" in tekst[tekst.index("Gaan van de tv af"):]
    assert _stand(db) == OUD  # er is nog niets veranderd

    ingelogde_client.post("/kiosk/scherm/standen/plakken", data={**data, "actie": "overnemen", "poule_0": "za2"})
    assert _stand(db) == [("Blauw Geel'15 2", 1, 0, 0), ("Noord 3", 0, 0, 1), ("Haven 3", 0, 0, 0)]
    rij = db.execute("SELECT eigen_team, club FROM kiosk_stand_teams WHERE naam = 'Noord 3'").fetchone()
    assert (rij["eigen_team"], rij["club"]) == (0, "Noord")


def test_een_onbekende_poule_wordt_een_nieuwe_of_niet(ingelogde_client, db):
    _zet_klaar(db, OUD)
    ander = [(1, "Blauw Geel'15 4", 1, 1, 0, 0, 3, 4, 1, 0), (2, "West 9", 1, 0, 0, 1, 0, 1, 4, 0)]
    data = {"csrf_token": _csrf(ingelogde_client), "tekst": _tekst() + "\n" + _tekst(ander)}

    tekst = ingelogde_client.post("/kiosk/scherm/standen/plakken", data=data).data.decode()
    assert "De site herkent deze teams niet" in tekst and "Dit zijn dezelfde teams als nu" in tekst
    zonder_titel = {**data, "actie": "overnemen", "poule_0": "za2", "poule_1": "nieuw"}
    assert "Geef de nieuwe poule een titel" in ingelogde_client.post("/kiosk/scherm/standen/plakken", data=zonder_titel).data.decode()
    dubbel = {**data, "actie": "overnemen", "poule_0": "za2", "poule_1": "za2"}
    assert "twee keer dezelfde poule" in ingelogde_client.post("/kiosk/scherm/standen/plakken", data=dubbel).data.decode()
    assert _stand(db) == OUD

    ingelogde_client.post("/kiosk/scherm/standen/plakken", data={**zonder_titel, "titel_1": "Zaterdag 4"})
    assert _stand(db) == NIEUW and _stand(db, "zaterdag-4") == [("Blauw Geel'15 4", 1, 0, 0), ("West 9", 0, 0, 1)]
    assert db.execute("SELECT eigen_team FROM kiosk_stand_teams WHERE naam = 'Blauw Geel''15 4'").fetchone()[0] == 1

    overslaan = {**data, "actie": "overnemen", "poule_0": "overslaan", "poule_1": "overslaan"}
    assert "Er is niets veranderd" in ingelogde_client.post(
        "/kiosk/scherm/standen/plakken", data=overslaan, follow_redirects=True).data.decode()


def test_een_ander_teamnummer_is_een_ander_team(db):
    _zet_klaar(db, [("Haven 2", 1, 0, 0), ("Haven 3", 0, 0, 1), ("Blauw Geel'15 2", 0, 0, 0)])
    teams = standen_plakken._teams(db, "za2")
    gevonden, over = standen_plakken._koppel([{"naam": "Haven 3"}, {"naam": "Haven 4"}, {"naam": "BLAUW-GEEL '15 2"}], teams)
    assert {i: t["naam"] for i, t in gevonden.items()} == {0: "Haven 3", 2: "Blauw Geel'15 2"} and [t["naam"] for t in over] == ["Haven 2"]


def test_een_halve_tabel_valt_op(db):
    _zet_klaar(db, OUD)
    (deel,) = standen_plakken.voorstel(db, lees(_tekst(STAND[:3])))
    assert not deel["direct"] and "hele tabel geselecteerd" in deel["waarschuwing"] and len(deel["weg"]) == 2


def test_onzin_plakken_verandert_niets(ingelogde_client, db):
    _zet_klaar(db, OUD)
    tekst = ingelogde_client.post("/kiosk/scherm/standen/plakken", data={
        "csrf_token": _csrf(ingelogde_client), "tekst": "niets"}, follow_redirects=True).data.decode()
    assert "Hier staat geen stand in" in tekst and _stand(db) == OUD


def test_met_de_hand_opslaan_werkt_de_datum_bij(ingelogde_client, db):
    _zet_klaar(db, OUD)
    ingelogde_client.post("/kiosk/scherm/standen/za2/volgorde", data={
        "csrf_token": _csrf(ingelogde_client), "volgorde": "[]", "statistieken": '{"1": {"w": 1, "gl": 0, "v": 0}}'})
    assert db.execute("SELECT bijgewerkt_op FROM kiosk_stand_poules WHERE sleutel = 'za2'").fetchone()[0]
    assert db.execute("SELECT bijgewerkt_op FROM kiosk_stand_poules WHERE sleutel = 'za3'").fetchone()[0] is None
