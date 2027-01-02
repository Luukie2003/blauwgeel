"""Je eigen agenda met wedstrijden, bardiensten en evenementen (2.32.0, herschreven in 2.36.0, evenementen sinds 2.37.0).

Op de Agenda en op de pagina Agenda koppelen kiest iedereen voor zichzelf wat er in zijn telefoonagenda komt:

- een team volgen: vanaf dan komen al zijn thuis- of uitwedstrijden er vanzelf in (wedstrijd_volgen);
- een losse wedstrijd erin zetten, of hem er juist uit laten (wedstrijd_aanwezig.erbij);
- "ik heb bardienst" bij een thuiswedstrijd (wedstrijd_aanwezig.bardienst);
- de feesten en andere evenementen van de Agenda, allemaal (evenement_volgen) of per stuk (evenement_agenda).

Met je eigen, geheime link haalt een agenda-app (Apple Agenda, Google Agenda) het op als iCalendar-bestand (RFC 5545). Zo'n
app kan niet inloggen, dus het token in de link is de sleutel. Wat erin staat:

- Bardienst: per dag één afspraak, van een uur voor de eerste tot een uur na de laatste thuiswedstrijd op ons veld. Heb je
  alleen bij een latere wedstrijd dienst, dan begint hij bij die aftrap; komt er na jouw wedstrijd nog een, dan stopt hij als
  de jouwe is afgelopen.
- Thuis of Uit: elke andere wedstrijd die je erin wilt, van aftrap tot eind, als vrije tijd.
- Afgelast: een wedstrijd van vandaag of later die niet doorgaat, zodat je ziet waarom hij er niet meer staat. Hij telt niet
  mee voor je bardienst.
- Een evenement: met de tijden die op de Agenda staan, ook als vrije tijd. Zonder begintijd staat het er de hele dag.

Een wedstrijd duurt 1 u 45 (2 x 45 minuten en een kwartier rust): de teamagenda's geven alleen de aanvang. De agenda-app haalt
de link zelf opnieuw op (de link vraagt om elk uur), dus een andere aanvang of een afgelasting komt vanzelf door. Verzet de
teamagenda een wedstrijd naar een andere dag, dan gaan je vinkjes mee (agenda.py).

Elke afspraak heeft een vaste UID per account, zodat de agenda-app hem bijwerkt in plaats van dubbel te zetten."""

import re
import secrets
from datetime import date, datetime, time, timedelta, timezone

from agenda import CLUBNAAM
from helpers.tijd import now_str
from helpers.wedstrijden import OVERIG_TEAM, agenda_teams

WEDSTRIJD_DUUR = timedelta(minutes=105)  # 2 x 45 minuten en een kwartier rust
VOOR_DE_EERSTE = timedelta(hours=1)  # bij de eerste thuiswedstrijd van de dag begint je bardienst een uur eerder
NA_DE_LAATSTE = timedelta(hours=1)  # en na de laatste blijf je nog een uur
EVENEMENT_DUUR = timedelta(hours=3)  # staat er bij een evenement alleen een begintijd, dan duurt het in je agenda zo lang
TERUG_DAGEN = 365  # zo lang blijft staan wat geweest is
VERVERSEN = "PT1H"  # hoe vaak de agenda-app de link opnieuw ophaalt (Google Agenda bepaalt dat zelf)
GEKOPPELD_DAGEN = 30  # heeft een agenda-app de link zo lang niet opgehaald, dan is hij niet (meer) gekoppeld
ALLE_TEAMS = "*"  # in wedstrijd_volgen: elk team, ook een team dat er later bij komt
TOKEN_PATROON = re.compile(r"[A-Za-z0-9_-]{20,64}")
UID_DOMEIN = "kantineblauwgeel.nl"
# Ons eigen veld (zie THUIS_LOCATIE in agenda.py): zo kan de agenda-app de route en de reistijd geven.
THUIS_ADRES = "Sportpark Coendersborg, Kooiweg 4, 9722 BZ Groningen"
TIJDZONE = "Europe/Amsterdam"
SOORTEN = {"bardienst": "Bardienst", "thuis": "Thuis", "uit": "Uit", "afgelast": "Afgelast"}

# Wat na de clubnaam in een teamnaam staat: "Blauw Geel'15 JO19-1" -> "JO19-1", "Blauw Geel'15 18+1" -> "18+1".
_TEAM_NA_CLUB = re.compile(rf"{re.escape(CLUBNAAM.split()[-1])}\S*\s+(.+)$", re.IGNORECASE)
# De clubnaam zoals voetbal.nl hem schrijft ("Blauw Geel'15") of zoals iemand hem zelf typte ("Blauw-Geel").
_CLUB_PATROON = CLUBNAAM.replace(" ", "[ -]") + r"(?:\s?'\d\d)?"
_CLUB = re.compile(_CLUB_PATROON, re.IGNORECASE)
# Onze ploeg vooraan in een omschrijving, ook met een streepje in het teamnummer ("Blauw Geel'15 O23-1-Gasten O23-2").
_WIJ_EERST = re.compile(rf"({_CLUB_PATROON}(?:\s+(?:[a-z]*\d+[-+]\d+[a-z]*|[^\s-]+))?)\s*-\s*(.+)", re.IGNORECASE)
_WIJ_LAATST = re.compile(rf"(.+?)\s*-\s*({_CLUB_PATROON}.*)", re.IGNORECASE)
# "Sportpark De Koepel Scharlakenlaan 28 9751HD HAREN GN": zo schrijft voetbal.nl een adres.
_ADRES = re.compile(r"(.+)\s(\d{4})\s?([A-Z]{2}),?\s(.+)")

# De Nederlandse tijd met zomer- en wintertijd (de regels sinds 1996), want elke tijd met een TZID moet een eigen
# VTIMEZONE hebben (RFC 5545, 3.6.5).
_VTIMEZONE = [
    "BEGIN:VTIMEZONE",
    f"TZID:{TIJDZONE}",
    f"X-LIC-LOCATION:{TIJDZONE}",
    "BEGIN:DAYLIGHT",
    "TZOFFSETFROM:+0100",
    "TZOFFSETTO:+0200",
    "TZNAME:CEST",
    "DTSTART:19700329T020000",
    "RRULE:FREQ=YEARLY;BYMONTH=3;BYDAY=-1SU",
    "END:DAYLIGHT",
    "BEGIN:STANDARD",
    "TZOFFSETFROM:+0200",
    "TZOFFSETTO:+0100",
    "TZNAME:CET",
    "DTSTART:19701025T030000",
    "RRULE:FREQ=YEARLY;BYMONTH=10;BYDAY=-1SU",
    "END:STANDARD",
    "END:VTIMEZONE",
]


# ---------- De link ----------


def link_token(db, gebruiker_id):
    """Het token van de link van dit account, of None als die er nog niet is."""
    rij = db.execute("SELECT token FROM wedstrijd_agenda_links WHERE gebruiker_id = ?", (gebruiker_id,)).fetchone()
    return rij["token"] if rij else None


def maak_link(db, gebruiker_id):
    """Een nieuw token voor de link; een oud token werkt daarna niet meer. Committen doet de aanroeper."""
    token = secrets.token_urlsafe(24)
    db.execute(
        "INSERT OR REPLACE INTO wedstrijd_agenda_links (gebruiker_id, token, aangemaakt_op) VALUES (?, ?, ?)",
        (gebruiker_id, token, now_str()),
    )
    return token


def gebruiker_bij_token(db, token):
    """Het account bij een link, of None: een onbekend of vervangen token, of een geblokkeerd account."""
    if not TOKEN_PATROON.fullmatch(token or ""):
        return None
    return db.execute(
        """SELECT g.id, g.naam FROM wedstrijd_agenda_links l JOIN gebruikers g ON g.id = l.gebruiker_id
           WHERE l.token = ? AND g.actief = 1""",
        (token,),
    ).fetchone()


def opgehaald_op(db, gebruiker_id):
    """Wanneer een agenda-app de link voor het laatst ophaalde, of None."""
    rij = db.execute("SELECT opgehaald_op FROM wedstrijd_agenda_links WHERE gebruiker_id = ?", (gebruiker_id,)).fetchone()
    return rij["opgehaald_op"] if rij else None


def is_gekoppeld(db, gebruiker_id, nu=None):
    """Of er een agenda-app is die de link van dit account ophaalt."""
    laatst = opgehaald_op(db, gebruiker_id)
    return laatst is not None and laatst >= f"{(nu or datetime.now()) - timedelta(days=GEKOPPELD_DAGEN):%Y-%m-%d %H:%M}"


def noteer_opgehaald(db, gebruiker_id, nu=None):
    """De agenda-app heeft de link opgehaald. Hooguit één keer per kwartier opslaan: dat is precies genoeg om te zien dat het
    werkt. Committen doet de aanroeper; geeft terug of er iets is opgeslagen."""
    nu = nu or datetime.now()
    return db.execute(
        """UPDATE wedstrijd_agenda_links SET opgehaald_op = ?
           WHERE gebruiker_id = ? AND (opgehaald_op IS NULL OR opgehaald_op < ?)""",
        (f"{nu:%Y-%m-%d %H:%M}", gebruiker_id, f"{nu - timedelta(minutes=15):%Y-%m-%d %H:%M}"),
    ).rowcount > 0


# ---------- Namen ----------


def _namen(lijst):
    return lijst[0] if len(lijst) == 1 else ", ".join(lijst[:-1]) + " en " + lijst[-1]


def team_kort(wedstrijd):
    """"Blauw Geel'15 O23-1" -> "O23-1". Een zelf toegevoegde wedstrijd zonder team van de club: de omschrijving."""
    team = wedstrijd["team"] or ""
    if CLUBNAAM in team.lower():
        gevonden = _TEAM_NA_CLUB.search(team)
        return gevonden.group(1).strip() if gevonden else team
    return wedstrijd["omschrijving"]


def teams_kort(wedstrijden):
    """De teams van een of meer wedstrijden voor in een klein vakje: "O23-1, 1, 2". Een los cijfer vooraan zegt te weinig, dus
    dan staat er "team 1"."""
    kort = list(dict.fromkeys(team_kort(w) for w in wedstrijden))
    return ("team " if kort and kort[0].isdigit() else "") + ", ".join(kort)


def team_naam(team):
    """Een team zoals je het opschrijft: "Blauw Geel'15 O23-1" -> "Blauw-Geel O23-1"."""
    return _CLUB.sub("Blauw-Geel", team or "").strip()


def _ploegen(wedstrijd):
    """(thuisploeg, uitploeg) uit de omschrijving, of None als er geen twee ploegen in staan. Eerst met de teamnaam zelf: die
    kan een streepje hebben, zoals "O23-1"."""
    team, omschrijving = wedstrijd["team"] or "", (wedstrijd["omschrijving"] or "").strip()
    if team and omschrijving.startswith(team):
        rest = omschrijving[len(team):].lstrip()
        if rest.startswith("-") and rest[1:].strip():
            return team, rest[1:].strip()
    if team and omschrijving.endswith(team):
        rest = omschrijving[: -len(team)].rstrip()
        if rest.endswith("-") and rest[:-1].strip():
            return rest[:-1].strip(), team
    gevonden = _WIJ_EERST.fullmatch(omschrijving) or _WIJ_LAATST.fullmatch(omschrijving)
    return (gevonden.group(1).strip(), gevonden.group(2).strip()) if gevonden else None


def wedstrijd_naam(wedstrijd):
    """"Blauw Geel'15 2-Potetos 4" -> "Blauw-Geel 2 - Potetos 4": de thuisploeg eerst, met onze naam zoals we hem schrijven.
    Een zelf toegevoegde wedstrijd zonder tegenstander heet naar het team; een andere tekst blijft zoals hij is."""
    ploegen = _ploegen(wedstrijd)
    if ploegen:
        return " - ".join(team_naam(ploeg) for ploeg in ploegen)
    omschrijving = (wedstrijd["omschrijving"] or "").strip()
    if wedstrijd["team"] and omschrijving == f"{wedstrijd['team']} thuis":
        return team_naam(wedstrijd["team"])
    return team_naam(omschrijving)


def namen_samen(wedstrijden):
    """Een of meer wedstrijden in één regel: "Blauw-Geel 1 - Gasten 2", "Blauw-Geel 1, 2 en O23-1" of, bij een avond 7 tegen 7,
    "Blauw-Geel 18+1 (3 wedstrijden)"."""
    if len(wedstrijden) == 1:
        return wedstrijd_naam(wedstrijden[0])
    club = list(dict.fromkeys(team_kort(w) for w in wedstrijden if CLUBNAAM in (w["team"] or "").lower()))
    ander = [wedstrijd_naam(w) for w in wedstrijden if CLUBNAAM not in (w["team"] or "").lower()]
    if len(club) == 1 and not ander:
        return f"Blauw-Geel {club[0]} ({len(wedstrijden)} wedstrijden)"
    return ("Blauw-Geel " if club else "") + _namen(club + ander)


def _plaats(tekst):
    """"HAREN GN" -> "Haren GN": een plaatsnaam in hoofdletters weer gewoon, met de provincie erachter zoals hij was."""
    if tekst != tekst.upper():
        return tekst
    return " ".join(
        woord.lower() if woord == "'T"
        else woord if i and len(woord) == 2
        else re.sub(r"[^\W\d_]+", lambda m: m.group().capitalize(), woord)
        for i, woord in enumerate(tekst.split())
    )


def adres(wedstrijd):
    """Waar de wedstrijd is, zoals je het op een kaart zoekt. Thuis is altijd ons eigen veld; van een uitwedstrijd weten we
    het adres als de teamagenda het meegeeft (anders None)."""
    if wedstrijd["thuis"]:
        return THUIS_ADRES
    locatie = " ".join((wedstrijd["locatie"] or "").split())
    gevonden = _ADRES.fullmatch(locatie)
    if not gevonden:
        return locatie or None
    straat, cijfers, letters, plaats = gevonden.groups()
    return f"{straat.strip(' ,')}, {cijfers} {letters} {_plaats(plaats)}"


# ---------- Wat je hebt gekozen ----------


def volgt(db, gebruiker_id):
    """Van welke teams dit account alle thuis- of uitwedstrijden in zijn agenda wil, en vanaf welke dag: {(team, 'thuis' of
    'uit'): 'jjjj-mm-dd'}."""
    return {
        (r["team"], r["waar"]): r["sinds"]
        for r in db.execute("SELECT team, waar, sinds FROM wedstrijd_volgen WHERE gebruiker_id = ?", (gebruiker_id,))
    }


def zet_volgen(db, gebruiker_id, getoond, gekozen, vandaag):
    """getoond: de vinkjes {(team, waar)} die in het formulier stonden; gekozen: die aan stonden. Wat er niet bij stond, blijft
    zoals het was. Een team volgen geldt vanaf vandaag, dus wat al gespeeld is komt er niet alsnog in. Committen doet de
    aanroeper."""
    for team, waar in getoond:
        if (team, waar) in gekozen:
            db.execute(
                "INSERT OR IGNORE INTO wedstrijd_volgen (gebruiker_id, team, waar, sinds) VALUES (?, ?, ?, ?)",
                (gebruiker_id, team, waar, vandaag.isoformat()),
            )
        else:
            db.execute("DELETE FROM wedstrijd_volgen WHERE gebruiker_id = ? AND team = ? AND waar = ?", (gebruiker_id, team, waar))


def teams_om_te_volgen(db, vandaag):
    """De teams met een gekoppelde agenda en die waarvan er nog een wedstrijd komt: eerst 1, 2 en 3, dan de rest op naam."""
    komend = {r["team"] for r in db.execute(
        "SELECT DISTINCT team FROM wedstrijden WHERE datum >= ? AND afgelast_bron IS NOT 'weg'", (vandaag.isoformat(),)
    )}
    teams = (komend | set(agenda_teams(db))) - {None, ""}

    def volgorde(team):
        kort = team_kort({"team": team, "omschrijving": team})
        return (team == OVERIG_TEAM, 0 if kort.isdigit() else 1, int(kort) if kort.isdigit() else 0, kort.lower())

    return sorted(teams, key=volgorde)


def wedstrijden_met_keuze(db, gebruiker_id, van, tot=None):
    """De wedstrijden van 'van' tot en met 'tot' (dates; tot None: alles wat komt), thuis en uit, op volgorde, met wat dit
    account erbij koos. Naast de velden van de wedstrijd zelf: naam, kort (het team), bardienst, erbij (de wedstrijd moet in de
    agenda: zelf aangevinkt, of omdat hij het team volgt), standaard (wat er zonder eigen vinkje zou gelden) en in_agenda."""
    gevolgd = volgt(db, gebruiker_id)
    wedstrijden = []
    for rij in db.execute(
        """SELECT w.id, w.datum, w.tijd, w.team, w.omschrijving, w.thuis, w.afgelast, w.handmatig, w.locatie,
                  a.bardienst, a.erbij
           FROM wedstrijden w LEFT JOIN wedstrijd_aanwezig a ON a.wedstrijd_id = w.id AND a.gebruiker_id = ?
           WHERE w.datum >= ? AND w.datum <= ? AND w.afgelast_bron IS NOT 'weg'
           ORDER BY w.datum, COALESCE(NULLIF(w.tijd, ''), '99:99'), w.team, w.id""",
        (gebruiker_id, van.isoformat(), tot.isoformat() if tot else "9999-12-31"),
    ):
        w = dict(rij)
        plek = "thuis" if w["thuis"] else "uit"
        w["naam"], w["kort"] = wedstrijd_naam(w), team_kort(w)
        w["bardienst"] = bool(w["bardienst"]) and bool(w["thuis"])
        w["standaard"] = any((team, plek) in gevolgd and gevolgd[team, plek] <= w["datum"] for team in (w["team"], ALLE_TEAMS))
        w["erbij"] = w["standaard"] if w["erbij"] is None else bool(w["erbij"])
        w["in_agenda"] = w["bardienst"] or w["erbij"]
        wedstrijden.append(w)
    return wedstrijden


def _zet_keuze(db, gebruiker_id, w, bardienst, erbij):
    """Slaat op wat iemand bij een wedstrijd koos, als dat anders is dan het was. Een eigen keuze die hetzelfde is als wat het
    team dat hij volgt al geeft, hoeft er niet te staan."""
    if (bardienst, erbij) == (w["bardienst"], w["erbij"]):
        return False
    eigen = None if erbij == w["standaard"] else int(erbij)
    if not bardienst and eigen is None:
        db.execute("DELETE FROM wedstrijd_aanwezig WHERE gebruiker_id = ? AND wedstrijd_id = ?", (gebruiker_id, w["id"]))
    else:
        db.execute(
            """INSERT INTO wedstrijd_aanwezig (gebruiker_id, wedstrijd_id, aangevinkt_op, bardienst, erbij) VALUES (?, ?, ?, ?, ?)
               ON CONFLICT (gebruiker_id, wedstrijd_id) DO UPDATE SET bardienst = excluded.bardienst, erbij = excluded.erbij""",
            (gebruiker_id, w["id"], now_str(), int(bardienst), eigen),
        )
    return True


def zet_dag(db, gebruiker_id, dag, getoond, agenda, bardienst):
    """De vinkjes van één dag zoals ze in het formulier stonden. getoond, agenda en bardienst: id's van wedstrijden; een
    wedstrijd die er bij het openen van de pagina nog niet was, blijft zoals hij is. Committen doet de aanroeper; geeft het
    aantal wijzigingen terug.

    Het vinkje "in mijn agenda" staat ook aan als je er bardienst hebt. Haal je alleen de bardienst weg, dan blijft de
    wedstrijd er dus alleen in staan als je hem zelf had gekozen of het team volgt; haal je dat vinkje weg, dan is ook de
    bardienst weg."""
    gewijzigd = 0
    for w in wedstrijden_met_keuze(db, gebruiker_id, dag, dag):
        if w["id"] not in getoond:
            continue
        in_agenda, dienst = w["id"] in agenda, w["id"] in bardienst and bool(w["thuis"])
        if not w["bardienst"]:
            keuze = dienst, in_agenda
        elif in_agenda:
            keuze = dienst, w["erbij"]
        else:
            keuze = False, False
        gewijzigd += _zet_keuze(db, gebruiker_id, w, *keuze)
    return gewijzigd


def zet_hele_dag(db, gebruiker_id, dag, aan):
    """Bij elke thuiswedstrijd die die dag doorgaat bardienst (aan), of bij geen enkele meer. Committen doet de aanroeper."""
    gewijzigd = 0
    for w in wedstrijden_met_keuze(db, gebruiker_id, dag, dag):
        if w["thuis"] and not (aan and w["afgelast"]):
            gewijzigd += _zet_keuze(db, gebruiker_id, w, aan, w["erbij"])
    return gewijzigd


# ---------- Evenementen: feesten, borrels en wat er verder op de Agenda staat ----------


def volgt_evenementen(db, gebruiker_id):
    """Vanaf welke dag ('jjjj-mm-dd') dit account alle evenementen in zijn agenda wil, of None."""
    rij = db.execute("SELECT sinds FROM evenement_volgen WHERE gebruiker_id = ?", (gebruiker_id,)).fetchone()
    return rij["sinds"] if rij else None


def zet_volgen_evenementen(db, gebruiker_id, aan, vandaag):
    """Alle evenementen in de eigen agenda, net als bij een team vanaf vandaag, of niet meer. Committen doet de aanroeper."""
    if aan:
        db.execute("INSERT OR IGNORE INTO evenement_volgen (gebruiker_id, sinds) VALUES (?, ?)", (gebruiker_id, vandaag.isoformat()))
    else:
        db.execute("DELETE FROM evenement_volgen WHERE gebruiker_id = ?", (gebruiker_id,))


def evenementen_met_keuze(db, gebruiker_id, van, tot=None):
    """De evenementen van 'van' tot en met 'tot' (dates; tot None: alles wat komt), op volgorde: id, datum, naam, titel (zoals
    hij in de agenda-app heet), tijd en details (in woorden), begin en eind (datetimes, of None), en standaard en in_agenda (zie
    wedstrijden_met_keuze). Wat alleen op de site hoort, zoals de bijzonderheden, gaat niet mee."""
    import feesten  # hier pas: evenementen.py gebruikt zelf teams_kort uit dit bestand
    from evenementen import details_tekst, naam_met_type, tijd_tekst

    sinds = volgt_evenementen(db, gebruiker_id)
    evenementen = []
    for rij in db.execute(
        """SELECT e.id, e.datum, e.naam, e.type, e.groep, e.begin_tijd, e.eind_tijd, e.personen, a.erbij
           FROM evenementen e LEFT JOIN evenement_agenda a ON a.evenement_id = e.id AND a.gebruiker_id = ?
           WHERE e.datum >= ? AND e.datum <= ? ORDER BY e.datum, COALESCE(e.begin_tijd, ''), e.id""",
        (gebruiker_id, van.isoformat(), tot.isoformat() if tot else "9999-12-31"),
    ):
        begin, eind = feesten.tijden(rij)
        standaard = sinds is not None and sinds <= rij["datum"]
        evenementen.append({
            "id": rij["id"], "datum": rij["datum"], "naam": rij["naam"], "titel": naam_met_type(rij), "tijd": tijd_tekst(rij),
            "details": details_tekst(rij), "begin": begin, "eind": eind, "standaard": standaard,
            "in_agenda": standaard if rij["erbij"] is None else bool(rij["erbij"]),
        })
    return evenementen


def zet_evenement(db, gebruiker_id, evenement_id, aan):
    """Eén evenement wel (aan) of niet in de eigen agenda. Committen doet de aanroeper; geeft het evenement terug zoals het er nu
    voor staat (zie evenementen_met_keuze), of None als het niet meer bestaat."""
    rij = db.execute("SELECT datum FROM evenementen WHERE id = ?", (evenement_id,)).fetchone()
    if rij is None:
        return None
    dag = date.fromisoformat(rij["datum"])
    evenement = next(e for e in evenementen_met_keuze(db, gebruiker_id, dag, dag) if e["id"] == evenement_id)
    if aan == evenement["standaard"]:  # dan hoeft er niets bewaard te worden, zie _zet_keuze
        db.execute("DELETE FROM evenement_agenda WHERE gebruiker_id = ? AND evenement_id = ?", (gebruiker_id, evenement_id))
    else:
        db.execute("INSERT OR REPLACE INTO evenement_agenda (gebruiker_id, evenement_id, erbij) VALUES (?, ?, ?)",
                   (gebruiker_id, evenement_id, int(aan)))
    return {**evenement, "in_agenda": aan}


# ---------- De dagen en de afspraken ----------


def _moment(datum, tijd):
    return datetime.combine(date.fromisoformat(datum), time.fromisoformat(tijd))


def _eindes(wedstrijden):
    """{id: tot wanneer hij duurt} voor de wedstrijden van één dag met een aanvang. Speelt een team die dag vaker, zoals op
    een avond 7 tegen 7 om 19:30, 20:00 en 20:30, dan duren die wedstrijden niet langer dan er tussen twee aftrappen zit."""
    aftrappen = {}
    for w in wedstrijden:
        if w["tijd"] and w["team"] != OVERIG_TEAM:
            aftrappen.setdefault(w["team"], set()).add(_moment(w["datum"], w["tijd"]))
    duur = {}
    for team, momenten in aftrappen.items():
        op_volgorde = sorted(momenten)
        duur[team] = min([WEDSTRIJD_DUUR, *(b - a for a, b in zip(op_volgorde, op_volgorde[1:], strict=False))])
    return {w["id"]: _moment(w["datum"], w["tijd"]) + duur.get(w["team"], WEDSTRIJD_DUUR) for w in wedstrijden if w["tijd"]}


def _bardienst(datum, thuis, eindes):
    """De bardienst die bij de vinkjes van een dag hoort, of None. Of een wedstrijd de eerste of de laatste is, gaat over alle
    thuiswedstrijden die die dag doorgaan, ook die waar je geen dienst hebt. begin en eind zijn None als van geen van je
    wedstrijden de aanvang bekend is: dan wordt het een afspraak voor de hele dag."""
    op_het_veld = [w for w in thuis if not w["afgelast"]]
    mijn = [w for w in op_het_veld if w["bardienst"]]
    if not mijn:
        return None
    dienst = {
        "soort": "bardienst", "datum": datum, "begin": None, "eind": None, "bij_de_eerste": False, "bij_de_laatste": False,
        "enige": len(op_het_veld) == 1, "wedstrijden": mijn, "afgelast": [w for w in thuis if w["afgelast"] and w["bardienst"]],
    }
    met_tijd = [w for w in mijn if w["tijd"]]
    if met_tijd:
        eerste = min(w["tijd"] for w in met_tijd)
        laatste = max(eindes[w["id"]] for w in met_tijd)
        dienst["bij_de_eerste"] = eerste == min(w["tijd"] for w in op_het_veld if w["tijd"])
        dienst["bij_de_laatste"] = laatste == max(eindes[w["id"]] for w in op_het_veld if w["tijd"])
        dienst["begin"] = _moment(datum.isoformat(), eerste) - (VOOR_DE_EERSTE if dienst["bij_de_eerste"] else timedelta(0))
        dienst["eind"] = laatste + (NA_DE_LAATSTE if dienst["bij_de_laatste"] else timedelta(0))
    dienst["uitleg"] = _uitleg(dienst)
    return dienst


def _uitleg(dienst):
    """Waarom een bardienst zo laat begint en eindigt, in gewone taal."""
    if not dienst["begin"]:
        return "De aanvang is nog niet bekend. Zodra die er is, staan de tijden er vanzelf bij."
    if dienst["enige"]:
        return "Van een uur voor de wedstrijd tot een uur erna."
    if dienst["bij_de_eerste"] and dienst["bij_de_laatste"]:
        return "Van een uur voor de eerste thuiswedstrijd tot een uur na de laatste."
    begin = (
        "Je begint een uur voor de eerste thuiswedstrijd"
        if dienst["bij_de_eerste"]
        else "Je begint bij de aftrap, want er is die dag al een eerdere thuiswedstrijd"
    )
    eind = (
        "je blijft tot een uur na de laatste"
        if dienst["bij_de_laatste"]
        else "je bent klaar als de wedstrijd is afgelopen, want daarna komt er nog een"
    )
    return f"{begin}, en {eind}." if dienst["bij_de_eerste"] else f"{begin}. {eind[0].upper()}{eind[1:]}."


def mijn_dagen(db, gebruiker_id, van, tot=None):
    """{'jjjj-mm-dd': dag} voor elke dag met een wedstrijd of evenement, op volgorde. Een dag: datum, thuis en uit (de
    wedstrijden met je keuze, zie wedstrijden_met_keuze), uit_kort (de teams die uit spelen, voor op de kalender), bardienst (zie
    _bardienst, of None), meer_thuis (twee of meer thuiswedstrijden die doorgaan), hele_dag (bij al die wedstrijden bardienst) en
    evenementen (zie evenementen_met_keuze)."""
    per_dag = {}
    for w in wedstrijden_met_keuze(db, gebruiker_id, van, tot):
        per_dag.setdefault(w["datum"], ([], []))[0].append(w)
    for e in evenementen_met_keuze(db, gebruiker_id, van, tot):
        per_dag.setdefault(e["datum"], ([], []))[1].append(e)
    dagen = {}
    for iso, (lijst, evenementen) in sorted(per_dag.items()):
        thuis, uit = [w for w in lijst if w["thuis"]], [w for w in lijst if not w["thuis"]]
        eindes, datum = _eindes(lijst), date.fromisoformat(iso)
        for w in lijst:
            w["eind"] = eindes.get(w["id"])
        gaat_door = [w for w in thuis if not w["afgelast"]]
        dagen[iso] = {
            "datum": datum,
            "thuis": thuis,
            "uit": uit,
            "uit_kort": teams_kort([w for w in uit if not w["afgelast"]]),
            "bardienst": _bardienst(datum, thuis, eindes),
            "meer_thuis": len(gaat_door) > 1,
            "hele_dag": bool(gaat_door) and all(w["bardienst"] for w in gaat_door),
            "evenementen": evenementen,
        }
    return dagen


def afspraken(dagen, vandaag):
    """Wat er in de agenda-app komt, op volgorde: per dag de bardienst, en elke andere wedstrijd en elk evenement dat je erin
    wilt. Meer wedstrijden van één team op een dag (7 tegen 7) worden één afspraak. Een wedstrijd die niet doorgaat staat er
    alleen nog bij als hij vandaag of later zou zijn, en niet als je bardienst er die dag toch is: die noemt hem dan zelf."""
    lijst = []
    for dag in dagen.values():
        if dag["bardienst"]:
            lijst.append(dag["bardienst"])
        los = {}
        for w in dag["thuis"] + dag["uit"]:
            in_de_dienst = w["bardienst"] and dag["bardienst"]
            if not w["in_agenda"] or in_de_dienst or (w["afgelast"] and dag["datum"] < vandaag):
                continue
            groep = w["id"] if w["team"] == OVERIG_TEAM else w["team"]
            los.setdefault((groep, w["thuis"], w["afgelast"]), []).append(w)
        for (_, thuis, afgelast), groep in los.items():
            met_tijd = [w for w in groep if w["tijd"]]
            lijst.append({
                "soort": "afgelast" if afgelast else "thuis" if thuis else "uit",
                "datum": dag["datum"],
                "begin": _moment(met_tijd[0]["datum"], met_tijd[0]["tijd"]) if met_tijd else None,
                "eind": max(w["eind"] for w in met_tijd) if met_tijd else None,
                "wedstrijden": groep,
            })
        for e in dag["evenementen"]:
            if e["in_agenda"]:
                eind = (e["eind"] or e["begin"] + EVENEMENT_DUUR) if e["begin"] else None
                lijst.append({"soort": "evenement", "datum": dag["datum"], "begin": e["begin"], "eind": eind, "evenement": e})
    return sorted(lijst, key=lambda a: (a["datum"], a["begin"] or datetime.min, a["soort"]))


def titel(afspraak):
    """Wat er in de agenda staat, met vooraan wat het is: "Bardienst: Blauw-Geel 1, 2 en O23-1", "Uit: Potetos 4 - Blauw-Geel 2"
    of "Kerstborrel"."""
    if afspraak["soort"] == "evenement":
        return afspraak["evenement"]["titel"]
    namen = namen_samen(afspraak["wedstrijden"])
    if afspraak["soort"] == "thuis" and namen.lower().startswith("thuis"):
        return namen  # zelf toegevoegd zonder naam: "Thuiswedstrijd"
    return f"{SOORTEN[afspraak['soort']]}: {namen}"


def beschrijving(afspraak, pagina_url=None):
    """De tekst onder een afspraak: de wedstrijden met hun aanvang, bij een bardienst waarom hij zo laat begint en eindigt, bij
    een evenement voor wie het is, en waar je het wijzigt."""
    blokken, wedstrijden = [], afspraak.get("wedstrijden", [])
    if afspraak["soort"] == "evenement":
        details = afspraak["evenement"]["details"]
        blokken += [details[0].upper() + details[1:]] if details else []
    elif len(wedstrijden) > 1 or afspraak["soort"] == "bardienst":
        regels = [f"{w['tijd']} {w['naam']}" if w["tijd"] else f"{w['naam']} (aanvang nog niet bekend)" for w in wedstrijden]
        regels += [f"Afgelast: {w['naam']}" for w in afspraak.get("afgelast", [])]
        blokken.append("\n".join(regels))
    elif afspraak["soort"] != "afgelast":
        tijd = wedstrijden[0]["tijd"]
        blokken.append(f"Aftrap {tijd}" if tijd else "De aanvang is nog niet bekend.")
    if afspraak["soort"] == "bardienst":
        blokken.append(afspraak["uitleg"])
    if pagina_url:
        blokken.append(f"Wijzigen: {pagina_url}")
    return "\n\n".join(blokken)


# ---------- Het iCalendar-bestand (RFC 5545) ----------


def _tekst(waarde):
    """Een TEXT-waarde (3.3.11): backslash, puntkomma, komma en een nieuwe regel krijgen een backslash."""
    return (
        str(waarde).replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\r\n", "\n").replace("\n", "\\n")
    )


def _vouw(regel):
    """Een regel is hooguit 75 octets; daarna gaat hij verder op een regel die met een spatie begint (3.1). Nooit midden
    in een teken: een ë of een emoji is meer dan één octet."""
    delen, huidig, lengte, ruimte = [], [], 0, 75
    for teken in regel:
        octets = len(teken.encode("utf-8"))
        if lengte + octets > ruimte:
            delen.append("".join(huidig))
            huidig, lengte, ruimte = [], 0, 74  # de spatie vooraan telt mee
        huidig.append(teken)
        lengte += octets
    delen.append("".join(huidig))
    return "\r\n ".join(delen)


def _lokaal(moment):
    return f"{moment:%Y%m%dT%H%M%S}"


def _uid(afspraak, gebruiker_id):
    """Vast per account: de bardienst per dag (nog hetzelfde als voor 2.36.0), een wedstrijd en een evenement op zijn nummer."""
    if afspraak["soort"] == "bardienst":
        return f"wedstrijddag-{afspraak['datum']:%Y%m%d}-{gebruiker_id}@{UID_DOMEIN}"
    if afspraak["soort"] == "evenement":
        return f"evenement-{afspraak['evenement']['id']}-{gebruiker_id}@{UID_DOMEIN}"
    return f"wedstrijd-{min(w['id'] for w in afspraak['wedstrijden'])}-{gebruiker_id}@{UID_DOMEIN}"


def maak_ics(lijst, gebruiker_id, nu=None, pagina_url=None):
    """Het hele bestand, met CRLF aan het eind van elke regel. lijst: zie afspraken. nu: het tijdstip van maken (DTSTAMP, in
    UTC). Alleen een bardienst houdt je agenda bezet (TRANSP). De link naar de site staat alleen in de tekst: met een URL-regel
    erbij toont Apple Agenda hem drie keer."""
    nu = nu or datetime.now(timezone.utc)
    stempel = f"{nu.astimezone(timezone.utc):%Y%m%dT%H%M%SZ}"
    regels = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        "PRODID:-//s.v. Blauw-Geel 1915//Kantine Beheer//NL",
        "CALSCALE:GREGORIAN",
        "METHOD:PUBLISH",
        "NAME:Blauw-Geel",
        "X-WR-CALNAME:Blauw-Geel",
        f"X-WR-CALDESC:{_tekst('Je bardiensten, en de wedstrijden en evenementen die je zelf hebt gekozen, uit Kantine Beheer')}",
        f"X-WR-TIMEZONE:{TIJDZONE}",
        "X-APPLE-CALENDAR-COLOR:#1E3A8A",
        f"REFRESH-INTERVAL;VALUE=DURATION:{VERVERSEN}",
        f"X-PUBLISHED-TTL:{VERVERSEN}",
        *_VTIMEZONE,
    ]
    for afspraak in lijst:
        dag = afspraak["datum"]
        plek = THUIS_ADRES if afspraak["soort"] == "evenement" else adres(afspraak["wedstrijden"][0])
        regels += ["BEGIN:VEVENT", f"UID:{_uid(afspraak, gebruiker_id)}", f"DTSTAMP:{stempel}"]
        if afspraak["begin"]:
            regels += [
                f"DTSTART;TZID={TIJDZONE}:{_lokaal(afspraak['begin'])}",
                f"DTEND;TZID={TIJDZONE}:{_lokaal(afspraak['eind'])}",
            ]
        else:
            regels += [f"DTSTART;VALUE=DATE:{dag:%Y%m%d}", f"DTEND;VALUE=DATE:{dag + timedelta(days=1):%Y%m%d}"]
        regels.append(f"SUMMARY:{_tekst(titel(afspraak))}")
        tekst = beschrijving(afspraak, pagina_url)
        if tekst:
            regels.append(f"DESCRIPTION:{_tekst(tekst)}")
        if plek:
            regels.append(f"LOCATION:{_tekst(plek)}")
        bezet = afspraak["soort"] == "bardienst" and afspraak["begin"]
        regels += ["STATUS:CONFIRMED", f"TRANSP:{'OPAQUE' if bezet else 'TRANSPARENT'}", "END:VEVENT"]
    regels.append("END:VCALENDAR")
    return "".join(_vouw(regel) + "\r\n" for regel in regels)


def agenda_voor(db, gebruiker_id, vandaag, nu=None, pagina_url=None):
    """Het bestand voor de link van dit account: de afgelopen TERUG_DAGEN en alles wat komt."""
    dagen = mijn_dagen(db, gebruiker_id, vandaag - timedelta(days=TERUG_DAGEN))
    return maak_ics(afspraken(dagen, vandaag), gebruiker_id, nu=nu, pagina_url=pagina_url)
