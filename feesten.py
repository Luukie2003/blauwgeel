"""Feesten (2.30.0, Start > Feesten): een feest in één keer klaarzetten, en achteraf zien hoe het ging.

Een feest is een druk evenement (de tabel evenementen, zie Start > Agenda): de prognose, de agenda en het overzicht
kennen het dus meteen, en elk druk evenement van eerder is ook een feest. Daarbij horen:

- dia's: een map op de kantine-tv (kiosk_momenten.py) die alleen tijdens het feest draait;
- acties op het prijzenscherm (kiosk_acties met een begin en einde), ook alleen tijdens het feest;
- de bardienst van die dag (kiosk_bardiensten) en taken (eigen_taken.py);
- wat er besteld moet worden (bestelplan): wat er op het vorige feest verkocht is (per persoon, als van allebei bekend is
  hoeveel mensen er zijn), min wat er dan waarschijnlijk nog ligt.

Doe je een feest nog een keer, dan neemt maak() de dia's, de acties en de taken van het vorige over en schuift alle tijden
mee met het begin: begon het toen om 16.00 uur en nu om 20.00 uur, dan komt het moment van 17.00 uur om 21.00 uur."""

import json
import math
import re
from datetime import date, datetime, time, timedelta

import bestelvoorstel
import eigen_taken
import kiosk_momenten
from helpers.producten import besteleenheid_factor, besteleenheid_naam, inkoop_per_stuk
from helpers.tijd import NACHT_TOT, now_str
from leveranciers import besteldagen
from productkaart import KEUKEN_CATEGORIE
from voorspelling import evenement_deel, verdeling, verwacht_tussen, verwachte_verkoop_sinds_telling, verwachte_voorraad
from voorspelling.basis import DAG_BEGIN_UUR, GROOTTE_GRENZEN

# De tv: de map en de acties gaan een kwartier voor het begin aan en een uur na het einde uit.
VOORAF, NALOOP = timedelta(minutes=15), timedelta(hours=1)
# Zonder tijden: van twaalf uur 's middags tot twee uur 's nachts.
ZONDER_BEGIN, ZONDER_EINDE = time(12, 0), time(2, 0)

ONDERDELEN = {"dias": "Dia's", "bardienst": "Bardienst", "taken": "Taken", "bestellen": "Bestellen"}
DRUKTE = {60: "Veel rustiger", 80: "Iets rustiger", 100: "Even druk", 125: "Drukker", 150: "Veel drukker"}
# Is van allebei de feesten bekend hoeveel mensen er zijn, dan rekent het daar al mee, en gaat de keuze over de rest.
DRUKTE_PER_PERSOON = {60: "Veel minder", 80: "Iets minder", 100: "Evenveel", 125: "Meer", 150: "Veel meer"}

# Het bestelplan rekent pas vanaf zo veel dagen van tevoren: eerder zegt de voorraad van nu nog niet veel over die dag.
BESTEL_DAGEN = 14
MARGE, MARGE_OP = 1.1, 1.3  # iets meer dan de vorige keer, en ruimer als het toen op was (dan was er meer te verkopen)
TOP = 12

# Wat er bij bijna elk feest moet gebeuren: (dagen ervoor, min = erna; de taak; waar hij over gaat, zie eigen_taken.py).
STANDAARD_TAKEN = (
    (7, "Bardienst rondmaken", eigen_taken.SOORT_EIGEN),
    (5, "Bestellen", eigen_taken.SOORT_PRESET + "bestelling_plaatsen"),
    (3, "Dia's nalopen", eigen_taken.SOORT_PRESET + "dia"),
    (2, "Versiering en muziek", eigen_taken.SOORT_EIGEN),
    (1, "Wisselgeld klaarleggen", eigen_taken.SOORT_EIGEN),
    (-1, "Tellen na het feest", eigen_taken.SOORT_PRESET + "voorraad_tellen"),
)

ALLEEN_DRUK = "COALESCE(soort, 'druk') != 'rustig'"

# Wat er in de tekst van een overgenomen dia kan blijven staan van de vorige keer.
OUDE_RESTEN = (
    ("een prijs", re.compile(r"€|\beuro\b", re.IGNORECASE)),
    ("een tijd", re.compile(r"\b\d{1,2}[:.]\d{2}\b(?!\s*euro)|\b\d{1,2}\s*uur\b", re.IGNORECASE)),
    ("een datum", re.compile(r"\b\d{1,2}[-/]\d{1,2}\b|\b\d{1,2}\s+(?:jan|feb|maa|mrt|apr|mei|jun|jul|aug|sep|okt|nov|dec)[a-z]*\b", re.IGNORECASE)),
)


# ---------- Het feest en zijn tijden ----------


def vind(db, feest_id):
    return db.execute("SELECT * FROM evenementen WHERE id = ?", (feest_id or 0,)).fetchone()


def datum_van(feest):
    return date.fromisoformat(feest["datum"])


def schoon_tijd(tekst):
    """'20:00', of None als het geen tijd is."""
    try:
        return datetime.strptime(str(tekst or "").strip()[:5], "%H:%M").strftime("%H:%M")
    except ValueError:
        return None


def begin_en_einde(datum, begin_tijd, eind_tijd):
    """(begin, einde) als datetimes, None waar geen tijd is. Een einde dat niet na het begin ligt, is na middernacht."""
    def op(tijd):
        return datetime.combine(datum, datetime.strptime(tijd, "%H:%M").time()) if tijd else None

    begin, einde = op(begin_tijd), op(eind_tijd)
    if einde and (einde <= begin if begin else eind_tijd < NACHT_TOT):
        einde += timedelta(days=1)
    return begin, einde


def tijden(feest):
    return begin_en_einde(datum_van(feest), feest["begin_tijd"], feest["eind_tijd"])


def tv_venster(datum, begin, einde):
    """Van wanneer tot wanneer de dia's en de acties van een feest op de tv mogen: (vanaf, tot)."""
    vanaf = begin - VOORAF if begin else datetime.combine(datum, ZONDER_BEGIN)
    tot = einde + NALOOP if einde else datetime.combine(datum + timedelta(days=1), ZONDER_EINDE)
    return vanaf, max(tot, vanaf + NALOOP)


def komend(db, vandaag, dagen=None):
    """De feesten vanaf vandaag, het eerste bovenaan (met dagen: hooguit zo ver vooruit)."""
    tot = (vandaag + timedelta(days=dagen)).isoformat() if dagen is not None else "9999"
    return db.execute(
        f"SELECT * FROM evenementen WHERE datum >= ? AND datum <= ? AND {ALLEEN_DRUK} ORDER BY datum, id",
        (vandaag.isoformat(), tot),
    ).fetchall()


def geweest(db, vandaag, aantal=40):
    return db.execute(
        f"SELECT * FROM evenementen WHERE datum < ? AND {ALLEEN_DRUK} ORDER BY datum DESC, id DESC LIMIT ?",
        (vandaag.isoformat(), aantal),
    ).fetchall()


# ---------- De dia's ----------


def dias_van(db, map_id):
    return db.execute(
        "SELECT * FROM kiosk_sponsoren WHERE map_id = ? ORDER BY COALESCE(moment, ''), volgorde, id", (map_id or 0,)
    ).fetchall()


def map_van(db, map_id):
    return db.execute("SELECT * FROM kiosk_dia_mappen WHERE id = ?", (map_id or 0,)).fetchone()


def _eerste_moment(dias):
    return min((t for t in (kiosk_momenten.tijdstip(d["moment"]) for d in dias) if t), default=None)


def mappen_bij(db, feest):
    """De mappen die bij dit feest horen: de gekoppelde eerst, en anders wat die dag begint (een feest van voor 2.30.0, of
    een map die je zelf bij Dia's maakte). [{"map", "dias" (aantal), "begin" (het eerste moment, of None)}]."""
    uit = []
    for m in kiosk_momenten.mappen(db):
        if m["id"] == feest["map_id"] or (m["vanaf"] or "")[:10] == feest["datum"]:
            dias = dias_van(db, m["id"])
            uit.append({"map": m, "dias": len(dias), "begin": _eerste_moment(dias)})
    # De gekoppelde map voorop, dan wat aan staat, dan de grootste.
    return sorted(uit, key=lambda u: (u["map"]["id"] != feest["map_id"], not u["map"]["actief"], -u["dias"], u["map"]["id"]))


def mappen_met_dias(db, behalve=None):
    """Alle mappen met dia's erin, voor het overnemen: [{"map", "dias"}], de nieuwste eerst."""
    aantallen = dict(db.execute("SELECT map_id, COUNT(*) FROM kiosk_sponsoren WHERE map_id IS NOT NULL GROUP BY map_id").fetchall())
    uit = [{"map": m, "dias": aantallen[m["id"]]} for m in kiosk_momenten.mappen(db) if m["id"] in aantallen and m["id"] != behalve]
    return sorted(uit, key=lambda u: -u["map"]["id"])


def bekende_tijden(db, feest):
    """('16:00', '01:00'): de tijden van het feest; staan ze er niet bij, dan die van zijn dia's (het eerste moment, en een
    uur voor de map uitgaat). None waar niets bekend is."""
    begin, einde = feest["begin_tijd"], feest["eind_tijd"]
    if begin is None or einde is None:
        for u in mappen_bij(db, feest):
            tot = kiosk_momenten.tijdstip(u["map"]["tot"])
            begin = begin or (u["begin"].strftime("%H:%M") if u["begin"] else None)
            einde = einde or ((tot - NALOOP).strftime("%H:%M") if tot else None)
    return begin, einde


def _schuif(tekst, delta):
    """Een tijdstip uit de database een stuk verder ('2026-10-31 17:00'); leeg blijft leeg."""
    moment = kiosk_momenten.tijdstip(tekst)
    return kiosk_momenten.tekst(moment + delta) if moment else None


def _schuif_klok(klok, delta):
    """'17:00' een stuk verder op de klok (zonder datum)."""
    return (datetime.strptime(klok, "%H:%M") + delta).strftime("%H:%M")


def _schuif_programma(tekst, delta):
    """De regels van een programma ("16:00 Feest start!") met de nieuwe tijden; de andere regels blijven zoals ze zijn."""
    regels = []
    for regel in (tekst or "").split("\n"):
        gevonden = kiosk_momenten.PROGRAMMA_REGEL.match(regel)
        if gevonden:
            uur, minuut = _schuif_klok(f"{int(gevonden.group(1)):02d}:{gevonden.group(2)}", delta).split(":")
            regel = uur + regel[gevonden.end(1):gevonden.start(2)] + minuut + regel[gevonden.end(2):]
        regels.append(regel)
    return "\n".join(regels) if tekst else tekst


def _verschoven(dia, delta):
    """De velden van een dia die meeschuiven met het feest: het moment, de datums en de tijden van een programma."""
    nieuw = {"moment": _schuif(dia["moment"], delta), "moment_tot": _schuif(dia["moment_tot"], delta)}
    for veld in ("zichtbaar_vanaf", "zichtbaar_tot"):
        nieuw[veld] = (date.fromisoformat(dia[veld]) + timedelta(days=round(delta / timedelta(days=1)))).isoformat() if dia[veld] else None
    if dia["effect"] == "programma" and delta % timedelta(days=1):
        nieuw["tekst"] = _schuif_programma(dia["tekst"], delta)
        if dia["sjabloon"] not in kiosk_momenten.EIGEN_OPMAAK:
            # Een programma dat in een afbeelding staat: de tijden van zijn regels staan los in de opties.
            opties = kiosk_momenten.effect_opties(dia)
            opties["rijen"] = [_schuif_klok(r, delta) if schoon_tijd(r) else r for r in opties["rijen"]]
            nieuw["effect_opties"] = json.dumps(opties)
    return nieuw


def _eigenaar(db, m):
    """Het feest waar een map bij hoort: gekoppeld, of anders het feest op de dag waarop de map begint. Of None."""
    rij = db.execute("SELECT * FROM evenementen WHERE map_id = ?", (m["id"],)).fetchone()
    return rij or db.execute(
        f"SELECT * FROM evenementen WHERE datum = ? AND map_id IS NULL AND {ALLEEN_DRUK} ORDER BY id", ((m["vanaf"] or "")[:10],)
    ).fetchone()


def verschuiving_van_map(db, m, datum, begin):
    """Hoeveel de dia's van een map opschuiven voor een feest op deze dag: van het begin van toen naar het begin van nu."""
    feest = _eigenaar(db, m)
    if feest:
        oud_datum = datum_van(feest)
        return _verschuiving(oud_datum, begin_en_einde(oud_datum, *bekende_tijden(db, feest))[0], datum, begin)
    vanaf = kiosk_momenten.tijdstip(m["vanaf"])
    oud = _eerste_moment(dias_van(db, m["id"])) or (vanaf + VOORAF if vanaf else None)
    return _verschuiving(oud.date(), oud, datum, begin) if oud else timedelta(0)


def let_op(dia):
    """Wat er in de tekst van deze dia staat dat per feest verandert ("een prijs en een tijd"), om na het overnemen na te
    kijken. De tijden van een programma schuiven vanzelf mee en tellen dus niet."""
    regels = [dia["titel"] or "", dia["balk_tekst"] or "", *(dia["tekst"] or "").split("\n")]
    if dia["effect"] == "programma":
        regels = [r for r in regels if not kiosk_momenten.PROGRAMMA_REGEL.match(r)]
    gevonden = [wat for wat, patroon in OUDE_RESTEN if any(patroon.search(r) for r in regels)]
    return " en ".join(filter(None, [", ".join(gevonden[:-1]), gevonden[-1]])) if gevonden else None


def maak_map(db, naam, vanaf, tot):
    """Een lege map die alleen tussen vanaf en tot draait. Commit niet."""
    volgende = db.execute("SELECT COALESCE(MAX(volgorde), 0) + 1 FROM kiosk_dia_mappen").fetchone()[0]
    return db.execute(
        "INSERT INTO kiosk_dia_mappen (naam, actief, vanaf, tot, volgorde, aangemaakt_op) VALUES (?, 1, ?, ?, ?, ?)",
        (naam[:60], kiosk_momenten.tekst(vanaf), kiosk_momenten.tekst(tot), volgende, now_str()),
    ).lastrowid


def eigen_map(db, feest):
    """Het id van de map van dit feest; heeft het er nog geen, dan komt er een lege, die alleen tijdens het feest draait.
    Commit niet."""
    if map_van(db, feest["map_id"]):
        return feest["map_id"]
    map_id = maak_map(db, feest["naam"], *tv_venster(datum_van(feest), *tijden(feest)))
    db.execute("UPDATE evenementen SET map_id = ? WHERE id = ?", (map_id, feest["id"]))
    return map_id


def neem_dias_over(db, feest, m):
    """De dia's van map m ook in de map van dit feest, met de tijden verschoven. Geeft hoeveel het er zijn."""
    delta = verschuiving_van_map(db, m, datum_van(feest), tijden(feest)[0])
    aantal = kopieer_dias(db, m["id"], eigen_map(db, feest), delta)
    db.commit()
    return aantal


def koppel_map(db, feest, m):
    """Een map die er al is bij dit feest. Zonder begin en einde krijgt hij die van het feest: anders draait hij altijd."""
    if not m["vanaf"] and not m["tot"]:
        vanaf, tot = tv_venster(datum_van(feest), *tijden(feest))
        db.execute("UPDATE kiosk_dia_mappen SET vanaf = ?, tot = ? WHERE id = ?",
                   (kiosk_momenten.tekst(vanaf), kiosk_momenten.tekst(tot), m["id"]))
    db.execute("UPDATE evenementen SET map_id = ? WHERE id = ?", (m["id"], feest["id"]))
    db.commit()


def kopieer_dias(db, van_map, naar_map, delta):
    """De dia's van een map nog een keer, in een andere map en met de tijden verschoven. De afbeeldingen en video's zijn
    dezelfde bestanden. Geeft hoeveel het er zijn. Commit niet."""
    dias = dias_van(db, van_map)
    for dia in dias:
        rij = {k: dia[k] for k in dia.keys() if k != "id"}
        rij.update(_verschoven(dia, delta), map_id=naar_map, aangemaakt_op=now_str())
        db.execute(f"INSERT INTO kiosk_sponsoren ({', '.join(rij)}) VALUES ({', '.join('?' * len(rij))})", tuple(rij.values()))
    return len(dias)


# ---------- Klaarzetten, wijzigen en verwijderen ----------


def _verschuiving(oud_datum, oud_begin, nieuw_datum, nieuw_begin):
    """Hoeveel alles opschuift: het verschil tussen de twee begintijden, of zonder tijden hele dagen."""
    if oud_begin and nieuw_begin:
        return nieuw_begin - oud_begin
    return timedelta(days=(nieuw_datum - oud_datum).days)


def zelfde_feest(db, naam, datum):
    """Een evenement met deze naam op deze dag dat er al is (twee keer op Klaarzetten geklikt), of None."""
    return db.execute(
        "SELECT * FROM evenementen WHERE datum = ? AND LOWER(naam) = LOWER(?)", (datum.isoformat(), naam)
    ).fetchone()


def maak(db, naam, datum, begin_tijd, eind_tijd, door, gebruiker_id, *, groep=None, feest_id=None, voorbeeld=None,
         dias_uit=None, met_map=True, acties=True, taken=True, vandaag=None):
    """Zet een feest klaar en geeft (id, [wat er klaarstaat]). feest_id: een evenement dat er al is aanvullen. voorbeeld: het
    feest waar het op lijkt; dias_uit: de map (rij) waar de dia's uit komen, of None; met_map: anders een lege map."""
    begin, einde = begin_en_einde(datum, begin_tijd, eind_tijd)
    vanaf, tot = tv_venster(datum, begin, einde)
    if feest_id:
        db.execute(
            """UPDATE evenementen SET naam = ?, datum = ?, begin_tijd = ?, eind_tijd = ?, voorbeeld_id = ?,
                      groep = COALESCE(?, groep), klaargezet = 1 WHERE id = ?""",
            (naam, datum.isoformat(), begin_tijd, eind_tijd, voorbeeld["id"] if voorbeeld else None, groep, feest_id),
        )
    else:
        feest_id = db.execute(
            """INSERT INTO evenementen (datum, naam, soort, groep, begin_tijd, eind_tijd, voorbeeld_id, klaargezet, aangemaakt_door, aangemaakt_op)
               VALUES (?, ?, 'druk', ?, ?, ?, ?, 1, ?, ?)""",
            (datum.isoformat(), naam, groep, begin_tijd, eind_tijd, voorbeeld["id"] if voorbeeld else None, door, now_str()),
        ).lastrowid
    klaar = []
    feest = vind(db, feest_id)
    if dias_uit:
        klaar.append(_telwoord(neem_dias_over(db, feest, dias_uit), "dia", "dia's"))
    elif met_map and not map_van(db, feest["map_id"]):
        eigen_map(db, feest)
        klaar.append("een lege map voor de dia's")
    if voorbeeld and acties:
        rijen = db.execute("SELECT product_id, tekst FROM kiosk_acties WHERE evenement_id = ? ORDER BY id", (voorbeeld["id"],)).fetchall()
        for a in rijen:
            voeg_actie_toe(db, feest_id, a["product_id"], a["tekst"], vanaf, tot)
        if rijen:
            klaar.append(_telwoord(len(rijen), "actie", "acties"))
    db.commit()
    if voorbeeld and taken:
        aantal = len(_neem_taken_over(db, feest_id, voorbeeld, datum, naam, door, gebruiker_id, vandaag or date.today()))
        if aantal:
            klaar.append(_telwoord(aantal, "taak", "taken"))
    return feest_id, klaar


def _telwoord(aantal, een, meer):
    return f"{aantal} {een if aantal == 1 else meer}"


def voeg_actie_toe(db, feest_id, product_id, tekst, vanaf, tot):
    """Een actie op het prijzenscherm, alleen tijdens het feest. Commit niet."""
    db.execute(
        "INSERT INTO kiosk_acties (product_id, tekst, actief, evenement_id, vanaf, tot, aangemaakt_op) VALUES (?, ?, 1, ?, ?, ?, ?)",
        (product_id, tekst, feest_id, kiosk_momenten.tekst(vanaf), kiosk_momenten.tekst(tot), now_str()),
    )


def wijzig(db, feest, naam, datum, begin_tijd, eind_tijd, schuif_mee=True, vandaag=None):
    """Een andere naam, dag of tijd. schuif_mee: de dia's, de acties en de taken die nog open staan, schuiven mee."""
    oud_begin, oud_einde = tijden(feest)
    begin, einde = begin_en_einde(datum, begin_tijd, eind_tijd)
    db.execute("UPDATE evenementen SET naam = ?, datum = ?, begin_tijd = ?, eind_tijd = ? WHERE id = ?",
               (naam, datum.isoformat(), begin_tijd, eind_tijd, feest["id"]))
    if schuif_mee:
        delta = _verschuiving(datum_van(feest), oud_begin, datum, begin)
        oud_venster, venster = tv_venster(datum_van(feest), oud_begin, oud_einde), tv_venster(datum, begin, einde)
        m = map_van(db, feest["map_id"])
        if m:
            # Een begin of einde dat iemand zelf koos, houdt zijn afstand tot het feest.
            grenzen = [
                kiosk_momenten.tekst(nieuw) if m[veld] == kiosk_momenten.tekst(oud) else _schuif(m[veld], delta)
                for veld, oud, nieuw in zip(("vanaf", "tot"), oud_venster, venster)
            ]
            db.execute("UPDATE kiosk_dia_mappen SET vanaf = ?, tot = ? WHERE id = ?", (*grenzen, m["id"]))
            for dia in dias_van(db, m["id"]):
                nieuw = _verschoven(dia, delta)
                db.execute(f"UPDATE kiosk_sponsoren SET {', '.join(f'{k} = ?' for k in nieuw)} WHERE id = ?", (*nieuw.values(), dia["id"]))
        db.execute("UPDATE kiosk_acties SET vanaf = ?, tot = ? WHERE evenement_id = ?",
                   (*(kiosk_momenten.tekst(g) for g in venster), feest["id"]))
        dagen, vandaag = (datum - datum_van(feest)).days, vandaag or date.today()
        for t in db.execute("SELECT id, deadline FROM taken WHERE evenement_id = ? AND afgerond_op IS NULL AND deadline IS NOT NULL",
                            (feest["id"],)).fetchall() if dagen else ():
            nieuw = max(vandaag, date.fromisoformat(t["deadline"]) + timedelta(days=dagen))
            db.execute("UPDATE taken SET deadline = ?, start_op = ? WHERE id = ?",
                       (nieuw.isoformat(), datum.isoformat() if nieuw > datum else None, t["id"]))
    db.commit()


def verwijder(db, feest_id):
    """Het feest gaat niet door: het evenement weg, met zijn acties en de taken die nog open staan. De dia's blijven bewaard,
    in een map die uit staat. Voor een gewoon evenement zonder dat alles verandert er verder niets."""
    feest = vind(db, feest_id)
    if feest is None:
        return None
    db.execute("DELETE FROM kiosk_acties WHERE evenement_id = ?", (feest_id,))
    db.execute("DELETE FROM taken WHERE evenement_id = ? AND afgerond_op IS NULL", (feest_id,))
    db.execute("UPDATE taken SET evenement_id = NULL WHERE evenement_id = ?", (feest_id,))
    db.execute("UPDATE evenementen SET voorbeeld_id = NULL WHERE voorbeeld_id = ?", (feest_id,))
    if feest["map_id"]:
        db.execute("UPDATE kiosk_dia_mappen SET actief = 0 WHERE id = ?", (feest["map_id"],))
    db.execute("DELETE FROM evenementen WHERE id = ?", (feest_id,))
    db.commit()
    return feest


# ---------- Wat er klaarstaat ----------


def acties_van(db, feest_id):
    return db.execute(
        """SELECT ka.*, p.naam AS product_naam, p.verkoopprijs, p.afbeelding, p.actief AS product_actief
           FROM kiosk_acties ka JOIN producten p ON p.id = ka.product_id WHERE ka.evenement_id = ? ORDER BY ka.id""",
        (feest_id,),
    ).fetchall()


def bardiensten_van(db, feest):
    """De diensten van die dag, het vroegst eerst. Een dienst die na middernacht begint, staat op de dag erna."""
    datum = datum_van(feest)
    return db.execute(
        """SELECT * FROM kiosk_bardiensten WHERE (datum = ? AND start_tijd >= ?) OR (datum = ? AND start_tijd < ?)
           ORDER BY datum, start_tijd, id""",
        (datum.isoformat(), NACHT_TOT, (datum + timedelta(days=1)).isoformat(), NACHT_TOT),
    ).fetchall()


def voeg_dienst_toe(db, feest, start, eind, namen):
    """Een dienst bij dit feest; begint hij na middernacht, dan op de dag erna. Commit niet."""
    dag = datum_van(feest) + timedelta(days=1 if start < NACHT_TOT else 0)
    db.execute("INSERT INTO kiosk_bardiensten (datum, start_tijd, eind_tijd, namen, aangemaakt_op) VALUES (?, ?, ?, ?, ?)",
               (dag.isoformat(), start, eind, namen, now_str()))


def voorgestelde_diensten(db, feest, voorbeeld):
    """De diensten van het vorige feest die er nu nog niet staan: [{"start", "eind", "wie" (wie het toen deed)}]. De tijden
    schuiven mee met het begin, en de laatste dienst stopt als het feest stopt. Een dienst die toen al voor het feest
    ophield, hoorde bij de wedstrijddag en staat er niet bij. Namen vul je zelf in: pas dan komen ze op de tv."""
    if not voorbeeld:
        return []
    oud_begin, oud_einde = begin_en_einde(datum_van(voorbeeld), *bekende_tijden(db, voorbeeld))
    begin, einde = tijden(feest)
    delta = _verschuiving(datum_van(voorbeeld), oud_begin, datum_van(feest), begin)
    staan_er = {b["start_tijd"] for b in bardiensten_van(db, feest)}
    uit = []
    for b in bardiensten_van(db, voorbeeld):
        van, tot = begin_en_einde(date.fromisoformat(b["datum"]), b["start_tijd"], b["eind_tijd"])
        if oud_begin and tot <= oud_begin:
            continue
        nieuw_van, nieuw_tot = van + delta, tot + delta
        if einde and (nieuw_tot > einde or (oud_einde and tot >= oud_einde)):
            nieuw_tot = einde
        if nieuw_van < nieuw_tot and f"{nieuw_van:%H:%M}" not in staan_er:
            uit.append({"start": f"{nieuw_van:%H:%M}", "eind": f"{nieuw_tot:%H:%M}", "wie": b["namen"]})
    return uit


def taken_van(db, feest_id):
    """De taken van dit feest: wat open staat eerst, op datum."""
    return eigen_taken._verrijk(db, db.execute(
        """SELECT * FROM taken WHERE evenement_id = ?
           ORDER BY (afgerond_op IS NOT NULL), (deadline IS NULL), deadline, id""", (feest_id,)
    ).fetchall())


def niet_nodig(feest):
    return {x for x in (feest["niet_nodig"] or "").split(",") if x in ONDERDELEN}


def zet_nodig(db, feest, onderdeel, nodig):
    """Een onderdeel dat dit feest niet nodig heeft (of toch wel), zodat het niet als 'nog te doen' blijft staan."""
    over = niet_nodig(feest)
    (over.discard if nodig else over.add)(onderdeel)
    db.execute("UPDATE evenementen SET niet_nodig = ? WHERE id = ?", (",".join(o for o in ONDERDELEN if o in over), feest["id"]))
    db.commit()


def onderdelen(db, feest, nu=None):
    """Hoe het ervoor staat: [{"sleutel", "naam", "stand": "klaar", "bezig", "open" of "niet", "groot" (het getal op het
    scorebord), "tekst" (wat eronder staat), "kort" (voor de lijst met feesten)}]. Alleen een paar tellingen, geen
    voorspelling: dit staat ook op het overzicht."""
    m = map_van(db, feest["map_id"])
    dias = db.execute("SELECT COUNT(*) FROM kiosk_sponsoren WHERE map_id = ? AND actief = 1", (feest["map_id"] or 0,)).fetchone()[0]
    diensten = bardiensten_van(db, feest)
    taken, klaar = db.execute(
        "SELECT COUNT(*), COUNT(afgerond_op) FROM taken WHERE evenement_id = ?", (feest["id"],)
    ).fetchone()
    besteld = feest["besteld_op"]
    uiterlijk = None if besteld else uiterste_bestelmoment(db, datum_van(feest), nu or datetime.now())
    standen = {}
    if not dias:
        standen["dias"] = ("open", "0", "nog geen dia's", "nog geen")
    elif not (m and m["actief"]):
        standen["dias"] = ("open", str(dias), "dia's, de map staat uit", "de map staat uit")
    else:
        standen["dias"] = ("klaar", str(dias), "dia op de tv" if dias == 1 else "dia's op de tv", str(dias))
    if diensten:
        laatste = diensten[-1]["eind_tijd"]
        standen["bardienst"] = ("klaar", str(len(diensten)), f"{'bardienst' if len(diensten) == 1 else 'bardiensten'}, tot {laatste}",
                                f"tot {laatste}")
    else:
        standen["bardienst"] = ("open", "0", "nog niemand achter de bar", "nog niemand")
    if not taken:
        standen["taken"] = ("open", "0", "nog geen taken", "nog geen")
    else:
        standen["taken"] = ("klaar" if klaar == taken else "bezig", f"{klaar}/{taken}", "taken klaar", f"{klaar} van {taken} klaar")
    if besteld:
        standen["bestellen"] = ("klaar", f"{int(besteld[8:10])}-{int(besteld[5:7])}", "op de bestellijst gezet", "geregeld")
    elif uiterlijk:
        dag = f"{uiterlijk.day}-{uiterlijk.month}"
        standen["bestellen"] = ("open", dag, "uiterlijk bestellen", f"uiterlijk {dag}")
    else:
        standen["bestellen"] = ("open", "–", "nog bestellen", "nog niet gedaan")
    over = niet_nodig(feest)
    return [
        dict(zip(("sleutel", "naam", "stand", "groot", "tekst", "kort"),
                 (s, naam, *(("niet", "–", f"{naam.lower()} niet nodig", "niet nodig") if s in over else standen[s]))))
        for s, naam in ONDERDELEN.items()
    ]


def met_iets_klaar(db):
    """De id's van de evenementen met een actie of een taak, in één keer (zie is_klaargezet)."""
    return {r[0] for r in db.execute(
        """SELECT evenement_id FROM kiosk_acties WHERE evenement_id IS NOT NULL
           UNION SELECT evenement_id FROM taken WHERE evenement_id IS NOT NULL"""
    ).fetchall()}


def is_klaargezet(db, feest, bezig=None):
    """Of iemand al met dit feest bezig is bij Start > Feesten. Een evenement dat alleen op de agenda staat, is dat niet, ook
    niet met tijden erbij. bezig: de uitkomst van met_iets_klaar, voor een hele lijst."""
    if any(feest[veld] for veld in ("klaargezet", "map_id", "voorbeeld_id", "besteld_op", "niet_nodig", "notitie")):
        return True
    if bezig is not None:
        return feest["id"] in bezig
    return bool(db.execute(
        "SELECT EXISTS(SELECT 1 FROM kiosk_acties WHERE evenement_id = ?) OR EXISTS(SELECT 1 FROM taken WHERE evenement_id = ?)",
        (feest["id"], feest["id"]),
    ).fetchone()[0])


def nog_te_doen(db, feest, nu=None):
    """Wat er nog open staat, voor de regel op het overzicht: "dia's, bardienst en bestellen (uiterlijk 28-10)", of None. De
    taken horen daar niet bij: die staan al bij de mensen die ze doen."""
    uit = [
        o["naam"].lower() + (f" ({o['kort']})" if o["kort"].startswith("uiterlijk") else "")
        for o in onderdelen(db, feest, nu) if o["stand"] == "open" and o["sleutel"] != "taken"
    ]
    return " en ".join(filter(None, [", ".join(uit[:-1]), uit[-1]])) if uit else None


# ---------- Taken ----------


def _neem_taken_over(db, feest_id, voorbeeld, datum, naam, door, gebruiker_id, vandaag):
    """De taken van het vorige feest, voor dezelfde mensen (wie er niet meer is, valt weg; is er niemand over, dan voor
    jezelf), even lang voor het feest."""
    dagen = (datum - datum_van(voorbeeld)).days
    actief = {g["id"] for g in eigen_taken.toewijsbare_gebruikers(db)}
    uit = []
    for t in taken_van(db, voorbeeld["id"]):
        deadline = max(vandaag, date.fromisoformat(t["deadline"]) + timedelta(days=dagen)) if t["deadline"] else None
        mensen = [m["id"] for m in t["mensen"] if m["id"] in actief] or [gebruiker_id]
        uit.append(zet_taak(db, feest_id, naam, datum, t["titel"], t["soort"], deadline, mensen, bool(t["iedereen"]), door,
                            t["stappen"], gebruiker_id))
    return [x for x in uit if x]


def zet_taak(db, feest_id, feest_naam, datum, titel, soort, deadline, mensen, iedereen, door, stappen=None, terugval=None):
    """Een taak bij dit feest; geeft het id, of None als het niet lukt. Mag iemand niet op de pagina van de taak komen
    (terugval: het eigen account), dan wordt het een taak zonder pagina. Een taak voor na het feest komt pas op de dag zelf
    op het overzicht."""
    uitleg = f"Voor {feest_naam} op {datum.day}-{datum.month}"
    start_op = datum.isoformat() if deadline and deadline > datum else None
    deadline = deadline.isoformat() if deadline else None
    taak_id, fout = eigen_taken.maak_taak(db, titel, uitleg, soort, deadline, mensen, iedereen, door, stappen=stappen)
    if fout and soort != eigen_taken.SOORT_EIGEN:
        taak_id, fout = eigen_taken.maak_taak(db, titel, uitleg, eigen_taken.SOORT_EIGEN, deadline, mensen or [terugval], iedereen,
                                              door, stappen=stappen)
    if fout:
        return None
    db.execute("UPDATE taken SET evenement_id = ?, start_op = ? WHERE id = ?", (feest_id, start_op, taak_id))
    db.commit()
    return taak_id


def standaard_taken(db, feest, nu=None):
    """De taken die je met een vinkje toevoegt: [{"titel", "soort", "deadline" (date)}]. Wat er al staat, blijft weg."""
    nu = nu or datetime.now()
    datum = datum_van(feest)
    staan_er = {t["titel"].lower() for t in taken_van(db, feest["id"])}
    bestellen = uiterste_bestelmoment(db, datum, nu)
    uit = []
    for dagen, titel, soort in STANDAARD_TAKEN:
        if titel.lower() in staan_er:
            continue
        dag = datum - timedelta(days=dagen)
        if soort.endswith("bestelling_plaatsen") and bestellen:
            dag = bestellen.date()
        uit.append({"titel": titel, "soort": soort, "deadline": max(nu.date(), dag)})
    return uit


# ---------- Bestellen ----------


def uiterste_bestelmoment(db, datum, nu):
    """Het eerste moment waarop je bij een leverancier voor het laatst op tijd kunt bestellen, of None. Alleen de
    leveranciers waar ook echt iets vandaan komt."""
    import sluitperiode

    momenten = sluitperiode.laatste_bestelmomenten(sluitperiode.leveranciers_in_gebruik(db), datum, nu)
    return momenten[0][0] if momenten else None


def _middernacht(feest):
    return datetime.combine(datum_van(feest) + timedelta(days=1), time())


def _gedekt_vanaf(feest):
    """Vanaf wanneer een telling het feest dekt: na middernacht, ook als het dan nog even doorgaat, of als het eerder klaar is."""
    einde = tijden(feest)[1]
    return min(einde, _middernacht(feest)) if einde else _middernacht(feest)


def _telling_na(db, feest):
    """De eerste telling na het feest, of None."""
    grens = _gedekt_vanaf(feest).strftime(kiosk_momenten.FORMAAT)
    return db.execute("SELECT * FROM tellingen WHERE datum >= ? ORDER BY datum, id LIMIT 1", (grens,)).fetchone()


def _gedekt(db, feest, data):
    """De telling die laat zien wat er op het feest verkocht is, of None: er moet ervoor en erna geteld zijn."""
    if data is None or data["eerste"] >= _middernacht(feest):
        return None
    return _telling_na(db, feest)


def omzetten(db, lijst, nu=None):
    """{id: omzet van die dag} van de feesten waar al na geteld is, voor het overzicht."""
    data = verdeling(db, nu) if lijst else None
    return {
        f["id"]: data["omzet"].get(datum_van(f), 0.0)
        for f in lijst if data["eerste"] < _middernacht(f) and data["laatste"] >= _gedekt_vanaf(f)
    } if data else {}


def _regels_van(db, telling):
    return db.execute(
        "SELECT product_id, voorraad_voor, geteld_aantal, verkocht FROM telling_regels WHERE telling_id = ?", (telling["id"],)
    ).fetchall()


def resultaat(db, feest, nu=None):
    """Hoe het ging, of None zolang er na het feest nog niet geteld is. De verkoop van een telling gaat vaak over meer dagen;
    het voorspelmodel verdeelt die (voorspelling.verdeling), dus de aantallen van de dag zelf zijn een schatting.

    {"omzet" (van die dag, met de wedstrijden), "gewoon" (wat zo'n weekdag anders doet, of None), "telling", "van" (de
    telling ervoor), "producten": [{"id", "naam", "eenheid", "aantal", "omzet"}] (het meeste geld eerst), "te_koop" (de
    product-id's die er toen waren, ook wat niet verkocht is), "op": de product-id's die daarna op waren}."""
    data = verdeling(db, nu) if _telling_na(db, feest) else None
    telling = _gedekt(db, feest, data)
    if telling is None:
        return None
    datum = datum_van(feest)
    vorige = db.execute("SELECT datum FROM tellingen WHERE datum < ? ORDER BY datum DESC LIMIT 1", (telling["datum"],)).fetchone()
    regels = _regels_van(db, telling)
    per_product = data["producten"].get(datum, {})
    namen = {p["id"]: p for p in db.execute("SELECT id, naam, eenheid, categorie FROM producten").fetchall()}
    producten = [
        {"id": pid, "naam": namen[pid]["naam"], "eenheid": namen[pid]["eenheid"], "aantal": aantal, "omzet": euro}
        for pid, (aantal, euro) in per_product.items() if pid in namen and aantal >= 0.5
    ]
    return {
        "omzet": data["omzet"].get(datum, 0.0),
        "gewoon": _gewone_dag(db, data, datum),
        "telling": telling,
        "van": vorige["datum"] if vorige else None,
        "producten": sorted(producten, key=lambda p: (-p["omzet"], p["naam"].lower())),
        "te_koop": {r["product_id"] for r in regels if r["verkocht"] > 0 or r["voorraad_voor"] > 0 or r["geteld_aantal"] > 0},
        "op": {r["product_id"] for r in regels if r["geteld_aantal"] <= 0 and r["verkocht"] > 0
               and r["product_id"] in namen and namen[r["product_id"]]["categorie"] != KEUKEN_CATEGORIE},
    }


def _gewone_dag(db, data, datum):
    """De middelste omzet van dezelfde weekdag zonder feest, in de vier maanden eromheen (minstens drie dagen)."""
    feestdagen = {r[0] for r in db.execute(f"SELECT datum FROM evenementen WHERE {ALLEEN_DRUK}").fetchall()}
    bedragen = sorted(
        omzet for dag, omzet in data["omzet"].items()
        if dag.weekday() == datum.weekday() and dag != datum and abs((dag - datum).days) <= 120 and omzet > 0
        and dag.isoformat() not in feestdagen
    )
    return bedragen[len(bedragen) // 2] if len(bedragen) >= 3 else None


def verhouding_mensen(feest, voorbeeld):
    """Hoeveel keer zo veel mensen er op dit feest komen als op het vorige (1.25: een kwart meer), of None als het van een
    van de twee niet bekend is."""
    if voorbeeld is None or not (feest["personen"] and voorbeeld["personen"]):
        return None
    return min(GROOTTE_GRENZEN[1], max(GROOTTE_GRENZEN[0], feest["personen"] / voorbeeld["personen"]))


def bestelplan(db, feest, nu=None):
    """Wat er voor dit feest nodig is en wat je daarvoor moet bestellen. Per product: wat er op het vorige feest verkocht is
    (naar het aantal mensen en hoe druk het wordt, plus een marge; kende dat feest het product niet, dan de verwachting van de
    prognose voor die dag), min wat er dan waarschijnlijk nog ligt: de voorraad van nu plus wat onderweg is, min de verkoop tot
    het feest. Het is nooit minder dan het gewone besteladvies.

    {"beschikbaar", "vorig" (het resultaat van het vorige feest, of None), "per_persoon" (er is gerekend met het aantal mensen
    van toen en nu), "te_vroeg" (pas vanaf "vanaf" rekent het uit wat je moet bestellen), "groepen": [{"leverancier",
    "uiterlijk", "stand": "moment", "te_laat" of "vrij", "regels"}], "genoeg": regels waar niets voor nodig is, "toen": wat
    toen verkocht is maar nu inactief is, "aantal", "kosten"}."""
    nu = nu or datetime.now()
    datum = datum_van(feest)
    voorbeeld = vind(db, feest["voorbeeld_id"])
    vorig = resultaat(db, voorbeeld, nu) if voorbeeld else None
    toen = {p["id"]: p for p in vorig["producten"]} if vorig else {}
    factor_druk = (feest["drukte"] or 100) / 100
    # Meer of minder mensen dan toen: dat geldt voor wat er bij het feest hoorde, niet voor een wedstrijd van die dag. In de
    # prognose (voor wat er toen niet was) zit het aantal mensen al, zie voorspelling.basis.grootte_gewicht.
    verhouding = verhouding_mensen(feest, voorbeeld) if vorig else None
    deel = evenement_deel(db, datum_van(voorbeeld), nu) if verhouding not in (None, 1) else {}
    begin = datetime.combine(datum, time(DAG_BEGIN_UUR))
    dag = verwacht_tussen(db, max(nu, begin), begin + timedelta(days=1), nu)
    te_vroeg = (datum - nu.date()).days > BESTEL_DAGEN
    tot_dan = verwacht_tussen(db, nu, begin, nu) if begin > nu and not te_vroeg else {}
    adviezen = {} if te_vroeg else bestelvoorstel.adviezen(db, nu)["producten"]
    sinds = verwachte_verkoop_sinds_telling(db, nu)
    onderweg, gekozen = bestelvoorstel.onderweg(db), bestelvoorstel.bijstellingen(db)

    per_lev, genoeg, inactief, kosten = {}, [], [], 0.0
    for p in db.execute(
        """SELECT * FROM producten WHERE categorie != ? AND COALESCE(gearchiveerd, 0) = 0
           ORDER BY categorie COLLATE NOCASE, naam COLLATE NOCASE""", (KEUKEN_CATEGORIE,)
    ).fetchall():
        pid, factor = p["id"], besteleenheid_factor(p)
        was_op = bool(vorig) and pid in vorig["op"]
        if vorig and pid in vorig["te_koop"]:
            verkocht = toen[pid]["aantal"] if pid in toen else 0.0
            van_feest = deel.get(p["categorie"], deel.get(None, 1.0))
            mensen = 1 - van_feest + van_feest * (verhouding or 1)
            nodig = verkocht * mensen * factor_druk * (MARGE_OP if was_op else MARGE)
        else:
            verkocht = None
            nodig = dag[pid]["hoog"] * factor_druk if pid in dag else 0.0
        nodig = math.ceil(nodig - 0.05)  # 12,04 is gewoon 12
        if nodig < 1:
            continue
        regel = {"id": pid, "naam": p["naam"], "eenheid": p["eenheid"], "verkocht": round(verkocht) if verkocht is not None else None,
                 "was_op": was_op, "nodig": nodig}
        if not p["actief"]:
            inactief.append(regel)
            continue
        stand = verwachte_voorraad(sinds.get(pid), p["voorraad"])
        ligt = (stand["verwacht"] if stand else max(0, p["voorraad"])) + onderweg.get(pid, 0)
        over = max(0, round(ligt - (tot_dan[pid]["verwacht"] if pid in tot_dan else 0.0)))
        stuks = max(0, nodig - over)
        if stuks and (p["bestel_hoeveelheid"] or 0) > 0:
            stuks = max(stuks, p["bestel_hoeveelheid"])  # dezelfde regel als bestelvoorstel.advies
        colli = max(-(-stuks // factor), adviezen[pid]["advies_eenheden"] if pid in adviezen else 0)
        keuze = bestelvoorstel.gekozen(gekozen.get(pid))
        regel.update(ligt=ligt, over=over, onderweg=onderweg.get(pid, 0), colli=0 if te_vroeg else colli, gekozen=keuze,
                     bestellen=keuze if keuze is not None else colli, factor=factor,
                     besteleenheid=besteleenheid_naam(p) if factor > 1 else p["eenheid"], prijs=round(factor * inkoop_per_stuk(p), 2))
        if te_vroeg or colli or keuze:
            per_lev.setdefault(p["leverancier_id"], []).append(regel)
            kosten += 0 if te_vroeg else regel["bestellen"] * regel["prijs"]
        else:
            genoeg.append(regel)
    leveranciers = {r["id"]: r for r in db.execute("SELECT * FROM leveranciers WHERE actief = 1").fetchall()}
    return {
        "beschikbaar": bool(vorig or dag),
        "voorbeeld": voorbeeld,
        "vorig": vorig,
        "per_persoon": verhouding is not None,
        "te_vroeg": te_vroeg,
        "vanaf": datum - timedelta(days=BESTEL_DAGEN),
        "groepen": sorted((_leverancier(leveranciers.get(lev_id), regels, datum, nu) for lev_id, regels in per_lev.items()),
                          key=lambda g: (g["leverancier"] is None, (g["leverancier"] or "").lower())),
        "genoeg": genoeg,
        "toen": inactief,
        "aantal": sum(1 for regels in per_lev.values() for r in regels if r["bestellen"] > 0),
        "kosten": kosten,
    }


def _leverancier(lev, regels, datum, nu):
    """Een leverancier in het bestelplan: tot wanneer je kunt bestellen zodat het er op tijd is."""
    import sluitperiode

    uit = {"leverancier": lev["naam"] if lev else None, "regels": regels, "uiterlijk": None, "stand": "vrij"}
    if lev and besteldagen(lev):
        moment = sluitperiode.laatste_bestelmoment(lev, datum, nu)
        uit["stand"] = "moment" if moment else "te_laat"
        uit["uiterlijk"] = bestelvoorstel.dag_tekst(moment, met_tijd=True) if moment else None
    return uit


def zet_op_bestellijst(db, feest, aantallen, door, gebruiker_id):
    """De gekozen colli op de bestellijst ({product_id: aantal}); 0 is: dit niet voor het feest, dan geldt het gewone advies
    weer. Geeft hoeveel producten er nu op staan."""
    al_gekozen = bestelvoorstel.bijstellingen(db)
    for pid, aantal in aantallen.items():
        if aantal > 0:
            bestelvoorstel.zet_bestelaantal(db, pid, aantal, door, gebruiker_id)
        elif pid in al_gekozen:
            bestelvoorstel.zet_bestelaantal(db, pid, None)
    db.execute("UPDATE evenementen SET besteld_op = ? WHERE id = ?", (now_str(), feest["id"]))
    db.commit()
    return sum(1 for aantal in aantallen.values() if aantal > 0)
