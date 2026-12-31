"""Gegevens voor de dia's: standen, Man of the Match, clublogo's en het samenstellen van de slides."""

import json
import re
from datetime import datetime, time, timedelta

from flask import url_for

import evenementen
import feesten
import kiosk_feest
import kiosk_momenten
import qr
import seizoen_in_cijfers
from club_van_20 import bouw_slides as club_van_20_slides
from helpers import (
    video_info,
    KIOSK_SPONSOR_SJABLOON_AANGEPAST,
    MOTM_RESULTATEN,
    bereken_komende_thuiswedstrijden,
    club_van_team_naam,
    motm_score_weergave,
    vandaag_amsterdam,
)
from helpers.tijd import datum_lang
from sponsoren import bouw_sponsor_dias
from routes.kiosk.gedeeld import _scherm_instellingen


def _poule_slug(titel):
    """Maakt van een titel (bijv. "Zaterdag 4") een url-vriendelijke, interne
    poule-sleutel ("zaterdag-4") -- alleen de titel is zichtbaar voor de
    gebruiker, de sleutel blijft achter de schermen (zie kiosk_stand_teams.poule)."""
    sleutel = re.sub(r"[^a-z0-9]+", "-", titel.strip().lower()).strip("-")
    return sleutel or "poule"


def _sponsor_slide(s, eigen_sjablonen, producten_bij_id=None, venster=None, tijden_per_map=None):
    """Bouwt de slide-dict voor 1 sponsor-/mededelingrij. Bij
    sjabloon == 'aangepast' wordt het gekoppelde zelfgebouwde sjabloon
    (kiosk_sjablonen_custom) verrijkt met de eigen titel/tekst/foto van
    deze sponsor; is dat sjabloon inmiddels verwijderd, dan levert deze
    sponsor gewoon geen slide op (zelfde 'leeg blok'-filosofie als de
    rest van _bouw_slides). Een 'prijs'-element krijgt hier zijn inhoud
    vers uit producten_bij_id -- dat gebeurt bij elke opbouw opnieuw
    (elke paginalaad/versiepoll), dus een latere prijswijziging van het
    gekoppelde product komt vanzelf door, net als de rest van het scherm.

    venster: (van, tot) uit kiosk_momenten.vensters; de diashow toont de dia alleen daartussen (data-van en data-tot,
    in ms). tijden_per_map: de tijdsloten per map, voor een dia met het effect 'programma'."""
    duur = s["weergave_duur_seconden"]
    if s["sjabloon"] == "webpagina" and not s["webpagina_url"]:
        return None  # een webpagina zonder (goedgekeurd) adres heeft niets te tonen
    if s["sjabloon"] == "video_volledig":
        if not s["video"]:
            return None  # een videodia zonder video heeft niets te tonen
        if s["video_hele_duur"] and s["video_duur"]:
            duur = max(2, round(s["video_duur"], 1))  # de dia blijft staan zolang de video duurt
    slide = {
        "type": "sponsor",
        "duur": duur,
        "herhalingen": s["herhalingen"],
        "video": s["video"],
        "video_bytes": (video_info(s["video"], s["video_duur"]) or {}).get("bytes", 0),
        "video_geluid": bool(s["video_geluid"]),
        "sjabloon": s["sjabloon"],
        "titel": s["titel"],
        "tekst": s["tekst"],
        "afbeelding": s["afbeelding"],
        "overgang": s["overgang"],
        "tekst_grootte": s["tekst_grootte"],
        "achtergrond_afbeelding": s["achtergrond_afbeelding"],
        "webpagina_url": s["webpagina_url"],
    }
    effect = s["effect"] if s["effect"] in kiosk_momenten.EFFECTEN else None
    opties = kiosk_momenten.effect_opties(s) if effect else {}
    if effect == "programma":
        opties["momenten"] = (tijden_per_map or {}).get(s["map_id"], [])
    start = kiosk_momenten.tijdstip(s["moment"])
    slide.update({
        "id": s["id"],
        "van": kiosk_momenten.ms(venster[0]) if venster else None,
        "tot": kiosk_momenten.ms(venster[1]) if venster else None,
        "effect": effect,
        "opties": opties,
        "kleur": kiosk_momenten.kleur(effect),
        "label": s["label"] or (f"{start:%H:%M} uur" if start else None),
        "tekst_regels": [regel.strip() for regel in (s["tekst"] or "").splitlines() if regel.strip()],
    })
    if s["sjabloon"] == "griezel":
        # Met een tekening een poster, met het effect 'programma' een programma (1.77.0, zie _kiosk_sponsor_inhoud.html).
        slide["tekening"] = kiosk_momenten.tekening_van(s)
        regels = slide["tekst_regels"]
        if effect == "programma":
            slide["programma_rijen"], regels = kiosk_momenten.programma_regels(regels, opties.get("momenten", []))
        slide["gz"] = kiosk_momenten.griezel_delen(regels)
    if s["sjabloon"] == "feest":
        # Een feestdia (2.12.0, zie kiosk_feest.py): de titel en de knaller zo groot als ze passen.
        slide["tekening"] = kiosk_momenten.tekening_van(s)
        if slide["tekening"] == kiosk_feest.FOTO and not s["afbeelding"]:
            slide["tekening"] = None  # een eigen foto zonder afbeelding: dan gewoon zonder
        slide["fs"] = kiosk_feest.delen(s["titel"], slide["tekst_regels"], bool(slide["tekening"]), slide["label"],
                                        wolk=slide["tekening"] in kiosk_feest.MET_WOLK,
                                        foto=slide["tekening"] == kiosk_feest.FOTO)
        slide["vlaggen"] = kiosk_feest.VLAGGEN
        slide["kleur"] = kiosk_feest.GEEL
    if s["sjabloon"] != KIOSK_SPONSOR_SJABLOON_AANGEPAST:
        return slide
    sjabloon = eigen_sjablonen.get(s["custom_sjabloon_id"])
    if sjabloon is None:
        return None
    producten_bij_id = producten_bij_id or {}
    elementen = []
    for element in json.loads(sjabloon["elementen"]):
        element = dict(element)
        if element.get("type") == "foto":
            element["inhoud"] = s["afbeelding"]
        elif element.get("type") == "titel":
            element["inhoud"] = s["titel"]
        elif element.get("type") == "tekst":
            element["inhoud"] = s["tekst"]
        elif element.get("type") == "prijs":
            product = producten_bij_id.get(element.get("product_id"))
            element["inhoud"] = (
                ("€ " + f"{product['verkoopprijs']:.2f}".replace(".", ",")) if product else None
            )
        elementen.append(element)
    slide.update(
        {
            "custom_achtergrond_kleur": sjabloon["achtergrond_kleur"],
            "custom_achtergrond_afbeelding": sjabloon["achtergrond_afbeelding"],
            "custom_overlay_donker": bool(sjabloon["overlay_donker"]),
            "elementen": elementen,
        }
    )
    return slide


# De dia met de komende thuiswedstrijden: hoeveel dagen erop passen, en tot hoeveel wedstrijden in totaal hij ruim
# blijft; daarboven wordt hij compacter (zie .wedstrijden-lijst--vol in kiosk_scherm_stijl.css).
WEDSTRIJDEN_DAGEN_OP_DIA = 4
WEDSTRIJDEN_RUIM_OP_DIA = 7

# 's Avonds (1.80.0): vanaf een vaste tijd (avond_vanaf, bijvoorbeeld '16:00') draaien alleen nog de dia's en de
# onderdelen die ook 's avonds mogen (avond_club_van_20, ...), tot de volgende ochtend om OCHTEND_UUR.
OCHTEND_UUR = 6
AVOND_ONDERDELEN = (
    ("club_van_20", "Club van 20"),
    ("wedstrijden", "Komende thuiswedstrijden"),
    ("standen", "Standen"),
    ("motm", "Man of the Match"),
    ("seizoen", "Seizoen in cijfers"),
    ("feesten", "Feesten"),
    ("sponsorlogos", "Sponsorlogo's tussendoor"),
)


def avond_tijd(tekst):
    """'16:00' -> time(16, 0) als dat een geldige avond is (na OCHTEND_UUR), anders None."""
    try:
        tijd = datetime.strptime(str(tekst or "").strip(), "%H:%M").time()
    except ValueError:
        return None
    return tijd if tijd > time(OCHTEND_UUR) else None


def _overdag(instellingen, nu=None):
    """(van, tot) in ms: wanneer een onderdeel dat 's avonds niet meedoet, wel in de diashow hoort, van de ochtend tot
    de avond. Is de avond (of de nacht erna) al begonnen, dan die van de volgende dag: het scherm neemt het onderdeel
    dan de volgende ochtend vanzelf weer mee. None als er geen avond is ingesteld."""
    tijd = avond_tijd(instellingen["avond_vanaf"])
    if tijd is None:
        return None
    nu = nu or datetime.now()
    dag = nu.date() if nu.hour >= OCHTEND_UUR else nu.date() - timedelta(days=1)  # de nacht hoort bij de avond ervoor
    ochtend, avond = datetime.combine(dag, time(OCHTEND_UUR)), datetime.combine(dag, tijd)
    if nu >= avond:
        ochtend, avond = ochtend + timedelta(days=1), avond + timedelta(days=1)
    return kiosk_momenten.ms(ochtend), kiosk_momenten.ms(avond)


def _alleen_overdag(slides, instellingen, sleutel, overdag):
    """Mag dit onderdeel 's avonds niet mee, dan krijgen zijn slides het venster van overdag (data-van en data-tot). Een slide
    die zelf al eerder ophoudt (een feest dat voorbij is), houdt zijn eigen einde."""
    if overdag and not instellingen["avond_" + sleutel]:
        for slide in slides:
            slide["van"], slide["tot"] = overdag[0], min(overdag[1], slide.get("tot") or overdag[1])
    return slides


def feestaffiche_slide(evenement, nu, duur):
    """Het affiche van een evenement dat eraan komt (2.35.0): de naam, de dag en de tijd, en een ster die aftelt. Op de dag zelf
    valt er confetti. Zie kiosk_feest.affiche en templates/_kiosk_feestaffiche.html."""
    dag, tijd = feesten.datum_van(evenement), evenementen.tijd_tekst(evenement)
    dagen = (dag - nu.date()).days
    return {
        "type": "feestaffiche",
        "duur": duur,
        "tot": kiosk_momenten.ms(evenementen.affiche_tot(evenement)),
        "effect": "feest" if dagen <= 0 else None,
        "opties": {},
        "vlaggen": kiosk_feest.VLAGGEN,
        "affiche": kiosk_feest.affiche(evenement["naam"], datum_lang(dag), f"{tijd} uur" if tijd else "",
                                       evenementen.aftellen(evenementen.type_van(evenement), dagen)),
    }


def _bouw_slides(db, nu=None):
    """Bouwt de geordende lijst slides voor het kantine scherm, op basis
    van kiosk_scherm_instellingen: elke slide is een dict met minstens
    'type' en 'duur' (seconden weergavetijd), plus type-specifieke
    velden. Een blok (sponsoren/club van 20/wedstrijden) dat uitstaat of
    toevallig leeg is, levert gewoon geen slides op -- dan draait de
    diashow vanzelf zonder lege pagina. Een blok dat 's avonds niet
    meedoet, krijgt het venster van overdag (zie _overdag)."""
    instellingen = _scherm_instellingen(db)
    overdag = _overdag(instellingen, nu)
    blokken = []

    if instellingen["toon_sponsoren"]:
        vandaag = vandaag_amsterdam().isoformat()  # een dia met een begin- of einddatum staat er alleen tussen die dagen
        sponsoren = db.execute(
            """SELECT * FROM kiosk_sponsoren
               WHERE actief = 1
                 AND (zichtbaar_vanaf IS NULL OR zichtbaar_vanaf <= ?)
                 AND (zichtbaar_tot IS NULL OR zichtbaar_tot >= ?)
               ORDER BY volgorde, id""",
            (vandaag, vandaag),
        ).fetchall()
        # Eigen sjablonen alvast allemaal ophalen (klein aantal, geen
        # N+1 nodig) zodat _sponsor_slide er per sponsor zo 1 uit kan
        # pakken zonder telkens een losse query.
        eigen_sjablonen = {
            r["id"]: r for r in db.execute("SELECT * FROM kiosk_sjablonen_custom").fetchall()
        }
        producten_bij_id = {
            r["id"]: r
            for r in db.execute("SELECT id, verkoopprijs FROM producten").fetchall()
        }
        # Mappen en momenten (kiosk_momenten.py): een dia in een map die uit staat, of waarvan het tijdslot voorbij is,
        # doet niet mee; de rest krijgt zijn venster mee, zodat het scherm hem precies op tijd in de diashow neemt.
        open_ = kiosk_momenten.vensters(db, sponsoren)
        tijden = kiosk_momenten.tijden_per_map(db, sponsoren)
        slides = [
            slide
            for s in sponsoren
            if s["id"] in open_
            and (slide := _sponsor_slide(s, eigen_sjablonen, producten_bij_id, open_[s["id"]], tijden)) is not None
        ]
        if slides:
            blokken.append((instellingen["sponsoren_volgorde"], slides))

    if instellingen["toon_club_van_20"]:
        # Naammuur + opbrengst/doel + teamstrijd + welkom + werving, zie
        # club_van_20.bouw_slides voor wie er op het scherm staat. De
        # QR-code op de wervingsdia wijst naar de publieke Club van
        # 20-pagina.
        slides = club_van_20_slides(
            db,
            instellingen,
            qr_svg=(
                qr.qr_svg(url_for("club_van_20_publiek", _external=True))
                if instellingen["club_van_20_toon_werving"] or instellingen["club_van_20_toon_onbetaald"]
                else None
            ),
        )
        if slides:
            blokken.append((instellingen["club_van_20_volgorde"],
                            _alleen_overdag(slides, instellingen, "club_van_20", overdag)))

    if instellingen["toon_wedstrijden"]:
        # Hooguit WEDSTRIJDEN_DAGEN_OP_DIA dagen, en per dag op aanvangstijd (een 7-tegen-7-avond heeft er drie). Met
        # veel wedstrijden wordt de dia compacter (vol), zodat alles ook op een kleine tv in beeld blijft.
        komende = [
            {**dag, "wedstrijden": sorted(dag["wedstrijden"], key=lambda w: (w["tijd"] or "99:99", w["omschrijving"]))}
            for dag in bereken_komende_thuiswedstrijden(db)[:WEDSTRIJDEN_DAGEN_OP_DIA]
        ]
        if komende:
            blokken.append(
                (
                    instellingen["wedstrijden_volgorde"],
                    _alleen_overdag([{
                        "type": "wedstrijden",
                        "duur": instellingen["wedstrijden_duur_seconden"],
                        "dagen": komende,
                        "vol": sum(len(dag["wedstrijden"]) for dag in komende) > WEDSTRIJDEN_RUIM_OP_DIA,
                    }], instellingen, "wedstrijden", overdag),
                )
            )

    # 1 keer opgehaald i.p.v. per blok apart: standen EN Man of the
    # Match tonen allebei clublogo's via hetzelfde register.
    club_logos = (
        _club_logos(db) if instellingen["toon_standen"] or instellingen["toon_motm"] else {}
    )

    if instellingen["toon_standen"]:
        stand_slides = []
        for poule in _stand_poules(db):
            teams = _stand_teams(db, poule["sleutel"])
            if not teams:
                continue
            stand_slides.append(
                {
                    "type": "stand",
                    "duur": instellingen["standen_duur_seconden"],
                    "titel": poule["titel"],
                    "teams": [
                        _stand_team_weergave(i + 1, t, club_logos) for i, t in enumerate(teams)
                    ],
                }
            )
        if stand_slides:
            blokken.append((instellingen["standen_volgorde"],
                            _alleen_overdag(stand_slides, instellingen, "standen", overdag)))

    if instellingen["toon_motm"]:
        # Alleen teams met een ingevulde speler en/of uitslag komen op de
        # dia (zie kiosk_motm_volgorde_opslaan) -- allebei leeg betekent
        # dat het team niet heeft gespeeld, en heeft geen enkel team iets
        # ingevuld dan slaat de hele dia over, net als de andere blokken
        # hierboven bij lege data. Tegenstander-logo komt uit hetzelfde
        # register als de standen-dia's (club_van_team_naam), dus een
        # tegenstander die daar al een logo heeft staan (vaak het geval,
        # zelfde competities) toont 'm hier automatisch mee.
        motm_teams = [
            {
                "team": t["team"],
                "speler": _motm_namen_weergave(t["speler"]),
                "uitslag": motm_score_weergave(t["uitslag"], t["resultaat"]),
                "resultaat": t["resultaat"] if t["resultaat"] in MOTM_RESULTATEN else None,
                "resultaat_label": MOTM_RESULTATEN.get(t["resultaat"]),
                "tegenstander": (t["tegenstander"] or "").strip(),
                "tegenstander_logo": (
                    club_logos.get(club_van_team_naam(t["tegenstander"]))
                    if (t["tegenstander"] or "").strip()
                    else None
                ),
            }
            for t in _motm_teams(db)
            if (t["speler"] or "").strip() or (t["uitslag"] or "").strip() or t["resultaat"] in MOTM_RESULTATEN
        ]
        if motm_teams:
            blokken.append(
                (
                    instellingen["motm_volgorde"],
                    _alleen_overdag([{
                        "type": "motm",
                        "duur": instellingen["motm_duur_seconden"],
                        "titel": instellingen["motm_titel"],
                        "teams": motm_teams,
                    }], instellingen, "motm", overdag),
                )
            )

    if instellingen["toon_seizoen"]:
        # Alleen lezen wat er bewaard is: het rekenen gebeurt bij het voorverwarmen en op de pagina (zie
        # seizoen_in_cijfers.ververs), nooit hier, want het scherm vraagt elke minuut om de dia's.
        cijfers = seizoen_in_cijfers.lees(db)
        verborgen = seizoen_in_cijfers.verborgen_uit(instellingen["seizoen_verborgen"])
        slides = seizoen_in_cijfers.tv_slides(cijfers, instellingen["seizoen_duur_seconden"], verborgen) if cijfers else []
        if slides:
            blokken.append((instellingen["seizoen_volgorde"], _alleen_overdag(slides, instellingen, "seizoen", overdag)))

    if instellingen["toon_feesten"]:
        # Alleen wat is aangevinkt om op de tv te mogen (evenementen.op_tv), het eerstvolgende feest voorop.
        nu_ = nu or datetime.now()
        slides = [feestaffiche_slide(e, nu_, instellingen["feesten_duur_seconden"]) for e in evenementen.op_tv(db, nu_)]
        if slides:
            blokken.append((instellingen["feesten_volgorde"], _alleen_overdag(slides, instellingen, "feesten", overdag)))

    blokken.sort(key=lambda blok: blok[0])
    alle = [slide for _, slides in blokken for slide in slides]
    # Sponsordia's komen niet als blok, maar tussen de andere dia's door:
    # de JS in kiosk_scherm.html haalt ze uit de gewone volgorde en toont
    # na elke N dia's de volgende sponsor (zie sponsors_elke_dias).
    if instellingen["sponsors_toon_dias"]:
        alle.extend(_alleen_overdag(bouw_sponsor_dias(db, instellingen), instellingen, "sponsorlogos", overdag))
    return alle


def _stand_teams(db, poule):
    return db.execute(
        "SELECT * FROM kiosk_stand_teams WHERE poule = ? ORDER BY volgorde, id", (poule,)
    ).fetchall()


def _stand_poules(db):
    return db.execute("SELECT * FROM kiosk_stand_poules ORDER BY volgorde, id").fetchall()


def _stand_poule_sleutels(db):
    return {p["sleutel"] for p in _stand_poules(db)}


def _unieke_poule_sleutel(db, titel):
    """Voegt indien nodig -2, -3, ... toe zodat de sleutel uniek blijft,
    bijv. als er al een poule "Zaterdag 2" bestaat en je maakt 'm
    nogmaals aan (of een titel die toevallig tot dezelfde sleutel
    slugify't)."""
    basis = _poule_slug(titel)
    bestaande = _stand_poule_sleutels(db)
    sleutel = basis
    i = 2
    while sleutel in bestaande:
        sleutel = f"{basis}-{i}"
        i += 1
    return sleutel


def _motm_teams(db):
    return db.execute("SELECT * FROM kiosk_motm ORDER BY volgorde, id").fetchall()


def _motm_namen_weergave(speler):
    """speler mag meerdere, komma-gescheiden namen bevatten (bijv. een
    gedeelde Man of the Match) -- op de dia worden die netjes met "&"
    samengevoegd i.p.v. de kale komma's te tonen."""
    namen = [n.strip() for n in (speler or "").split(",") if n.strip()]
    if len(namen) <= 1:
        return namen[0] if namen else ""
    return ", ".join(namen[:-1]) + " & " + namen[-1]


def _club_logos(db):
    """Alle geregistreerde clublogo's in 1 keer, als {club: afbeelding} --
    zodat _stand_team_weergave hieronder niet per team een eigen query
    hoeft te doen (was een N+1: 1 query per team op elke paginalading
    EN elke 10s-poll van het kantine scherm)."""
    return {
        r["club"]: r["afbeelding"]
        for r in db.execute("SELECT club, afbeelding FROM kiosk_club_logos").fetchall()
    }


def _stand_team_weergave(positie, team, club_logos):
    """Bouwt 1 team-rij voor de standen-dia (zie kiosk_scherm.html) --
    Gespeeld en Punten worden hier berekend uit W/GL/V (3-1-0-systeem,
    zelfde als voetbal.nl) i.p.v. los opgeslagen, zodat ze nooit uit de
    pas kunnen gaan lopen met de ingevulde W/GL/V. Punten in mindering
    komen mee met een geplakte stand (zie standen_plakken.py)."""
    gewonnen, gelijk, verloren = team["gewonnen"], team["gelijk"], team["verloren"]
    return {
        "positie": positie,
        "naam": team["naam"],
        "eigen_team": bool(team["eigen_team"]),
        "logo": club_logos.get(team["club"]) if team["club"] else None,
        "gewonnen": gewonnen,
        "gelijk": gelijk,
        "verloren": verloren,
        "gespeeld": gewonnen + gelijk + verloren,
        "punten": gewonnen * 3 + gelijk - team["mindering"],
    }
