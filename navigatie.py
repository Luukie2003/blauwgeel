"""Het menu (de zijbalk) en de tabbladen: welke pagina's er zijn, waar ze in het menu staan en bij welke sectie ze horen.

Sinds 2.38.0 is het menu kort: wat bij elkaar hoort is één regel, met de pagina's als tabbladen bovenaan. Een nieuwe pagina
is een item in NAV_ITEMS:

    groep         het onderdeel van het menu (de volgorde staat in NAV_BLOKKEN)
    regel         de regel in het menu; pagina's met dezelfde groep en regel zijn samen één regel, met per pagina een
                  tabblad. Zonder 'regel' is de pagina zelf de regel.
    label         de hele naam, voor het zoeken, de favorieten en de taken ("Kassa tellen")
    tab           de korte naam op het tabblad ("Tellen"); zonder 'tab' het label
    url_endpoint  de pagina zelf
    endpoints     alle pagina's waarbij deze regel in het menu oplicht
    tab_ook_op    pagina's die ook de tabbladen laten zien, naast de pagina zelf
    onder         de pagina staat niet in het menu maar op een overzicht (Rapporten of Beheer), met een link terug
    zoek          andere woorden waarop de zoekbalk de pagina vindt

Wat een account niet mag zien valt weg (zie app.py); bouw_menu() maakt van de rest het menu."""

from collections import Counter

# Voor het filteren: welke groep hoort bij welke sectie. Overzicht, Agenda, Prikbord en Rapporten staan hier bewust niet
# in: die zijn voor iedereen.
NAV_GROEP_SECTIE = {
    "Voorraad": "voorraad",
    "Bestellen": "voorraad",
    "Producten": "voorraad",
    "Keuken": "keuken",
    "Stemmen": "stemmen",
    "Kantine-tv": "kantine_tv",
    "Club van 20": "club_van_20",
}
# Uitzondering per los NAV-item (i.p.v. de hele groep) op NAV_GROEP_SECTIE/NAV_GROEP_ALLEEN_BEHEERDER hieronder -- voor
# een item dat wél sectiegebonden is terwijl de rest van zijn groep anders is. "Geld" bevat bijvoorbeeld de kassa (sectie
# kassa) én de kluis (alleen beheerders), en van "Beheer" kunnen de Teamagenda's ook bij een vrijwilliger horen.
NAV_ITEM_SECTIE = {
    "club_instellingen": "club",
    "kassa_tellen": "kassa",
    "kassa_geschiedenis": "kassa",
    "kassa_mutatie_nieuw": "kassa",
}
# En een pagina die voor iedereen is, ook al is de rest van zijn groep dat niet: de timer bij de Kantine-tv.
NAV_ITEM_VOOR_IEDEREEN = {"timer_pagina"}

NAV_ITEMS = [
    {
        "groep": "Overzicht",
        "label": "Overzicht",
        "zoek": "dashboard start begin",
        "url_endpoint": "dashboard",
        "endpoints": ["dashboard"],
    },
    # ---------- Agenda ----------
    {
        "groep": "Agenda",
        "regel": "Agenda",
        "label": "Agenda",
        "tab": "Kalender",
        "zoek": "kalender wedstrijden evenementen agenda koppelen",
        "url_endpoint": "agenda",
        "endpoints": ["agenda", "agenda_koppelen"],
    },
    {
        # Een feest in één keer klaarzetten, en achteraf hoe het ging (2.30.0, zie feesten.py).
        "groep": "Agenda",
        "regel": "Agenda",
        "label": "Feesten",
        "url_endpoint": "feesten_overzicht",
        "endpoints": ["feesten_overzicht", "feest_nieuw", "feest_detail"],
    },
    # ---------- Prikbord ----------
    {
        "groep": "Prikbord",
        "regel": "Prikbord",
        "label": "Prikbord",
        "zoek": "bijzonderheden mededelingen",
        "url_endpoint": "bijzonderheden",
        "endpoints": ["bijzonderheden"],
    },
    {
        "groep": "Prikbord",
        "regel": "Prikbord",
        "label": "Taken",
        "url_endpoint": "eigen_taken_pagina",
        "endpoints": ["eigen_taken_pagina", "eigen_taak_nieuw", "eigen_taak_verwijderen", "eigen_taak_detail"],
    },
    # ---------- Voorraad ----------
    {
        "groep": "Voorraad",
        "regel": "Tellen",
        "label": "Voorraad tellen",
        "zoek": "looproute looplijst",
        "url_endpoint": "tellen",
        "endpoints": [
            "tellen",
            "tellen_dagen",
            "tellen_lopen",
            "tellen_lopen_starten",
            "tellen_lopen_hervatten",
            "tellen_lopen_controleren",
            "looproute_pagina",
        ],
    },
    {
        "groep": "Voorraad",
        "label": "Tellingen",
        "url_endpoint": "tellingen_overzicht",
        "endpoints": ["tellingen_overzicht", "tellingen_cijfers", "telling_detail", "telling_regels", "tellingen_gecombineerd_pdf",
                      "tellingen_telfouten"],
    },
    {
        "groep": "Voorraad",
        "label": "In/uit boeken",
        "zoek": "levering inboeken uitboeken breuk",
        "url_endpoint": "boeken",
        "endpoints": ["boeken", "levering_inboeken"],
    },
    {
        "groep": "Voorraad",
        "regel": "Voorraad",
        "label": "Voorraadoverzicht",
        "tab": "Voorraad",
        "zoek": "fusten",
        "url_endpoint": "voorraadoverzicht",
        "endpoints": ["voorraadoverzicht"],
    },
    {
        "groep": "Voorraad",
        "regel": "Voorraad",
        "label": "Mutatieoverzicht",
        "tab": "Mutaties",
        "zoek": "geschiedenis boekingen",
        "url_endpoint": "geschiedenis",
        "endpoints": ["geschiedenis"],
    },
    # ---------- Bestellen ----------
    {
        "groep": "Bestellen",
        "regel": "Bestellijst",
        "label": "Bestellijst",
        "url_endpoint": "bestellijst",
        "endpoints": ["bestellijst", "bestellijst_voorspeld", "bestelling_aanmaken", "bestelling_nieuw", "bestelling_inboeken", "manco_afhandelen",
                      "bestellijst_nalopen", "besteloverzicht_pagina"],
    },
    {
        "groep": "Bestellen",
        "regel": "Bestellijst",
        "label": "Boodschappenlijst",
        "tab": "Boodschappen",
        "url_endpoint": "boodschappenlijst",
        "endpoints": ["boodschappenlijst"],
    },
    {
        "groep": "Bestellen",
        "regel": "Prognose",
        "label": "Prognose",
        "url_endpoint": "prognose_pagina",
        "endpoints": ["prognose_pagina", "prognose_resultaat"],
    },
    {
        # Wat er kwam, en hoe de prognose eerder uitkwam.
        "groep": "Bestellen",
        "regel": "Prognose",
        "label": "Prognose en verkoop",
        "zoek": "terugblik",
        "url_endpoint": "prognose_terugblik",
        "endpoints": ["prognose_terugblik", "prognose_terugblik_resultaat"],
    },
    {
        "groep": "Bestellen",
        "regel": "Prognose",
        "label": "Winterstop",
        "zoek": "zomerstop dicht opmaken",
        "url_endpoint": "prognose_stop",
        "endpoints": ["prognose_stop", "prognose_stop_resultaat"],
    },
    {
        "groep": "Bestellen",
        "regel": "Bestellingen",
        "label": "Bestellingen",
        "url_endpoint": "bestellingen_overzicht",
        "endpoints": ["bestellingen_overzicht", "bestelling_bewerken"],
    },
    {
        "groep": "Bestellen",
        "regel": "Bestellingen",
        "label": "Factuur inboeken",
        "tab": "Facturen",
        "zoek": "facturen",
        "url_endpoint": "facturen_overzicht",
        "endpoints": ["facturen_overzicht", "factuur_ronde", "factuur_voor_bestelling"],
    },
    {
        "groep": "Bestellen",
        "label": "Leveranciers",
        "url_endpoint": "leveranciers_lijst",
        "endpoints": ["leveranciers_lijst", "leverancier_nieuw", "leverancier_bewerken"],
    },
    # ---------- Producten ----------
    {
        "groep": "Producten",
        "regel": "Producten",
        "label": "Producten",
        "zoek": "categorieën categorieen bulk bewerken gearchiveerd",
        "url_endpoint": "producten_lijst",
        "endpoints": [
            "producten_lijst",
            "product_detail",
            "product_nieuw",
            "product_bewerken",
            "product_oude_tellingen",
            "categorieen_lijst",
            "producten_bulk_bewerken",
            "producten_gearchiveerd",
        ],
    },
    {
        "groep": "Producten",
        "regel": "Producten",
        "label": "Barcodes",
        "url_endpoint": "barcodes_overzicht",
        "endpoints": ["barcodes_overzicht", "barcode_zoeken", "artikel_nieuw", "artikel_bewerken"],
    },
    {
        "groep": "Producten",
        "regel": "Producten",
        "label": "Minimumvoorraad",
        "tab": "Minimum",
        "url_endpoint": "producten_minimumvoorraad",
        "endpoints": ["producten_minimumvoorraad"],
    },
    {
        "groep": "Producten",
        "regel": "Producten",
        "label": "Gegevenscontrole",
        "tab": "Controle",
        "url_endpoint": "gegevenscontrole",
        "endpoints": ["gegevenscontrole"],
    },
    {
        "groep": "Producten",
        "regel": "Producten",
        "label": "Verbruiksvoorwerpen",
        "tab": "Verbruik",
        "zoek": "verbruik",
        "url_endpoint": "verbruiksvoorwerpen_lijst",
        "endpoints": ["verbruiksvoorwerpen_lijst"],
    },
    {
        "groep": "Producten",
        "regel": "Prijzen",
        "label": "Prijslijst",
        "url_endpoint": "prijslijst_pagina",
        "endpoints": ["prijslijst_pagina", "prijslijst_pdf_route"],
    },
    {
        "groep": "Producten",
        "regel": "Prijzen",
        "label": "Prijzen aanpassen",
        "tab": "Aanpassen",
        "zoek": "verkoopprijzen",
        "url_endpoint": "producten_prijzen",
        "endpoints": ["producten_prijzen", "prijs_gepland_verwijderen"],
    },
    {
        "groep": "Producten",
        "regel": "Prijzen",
        "label": "Turfkaartjes",
        "zoek": "kaartjes printen",
        "url_endpoint": "kaartjes_pagina",
        "endpoints": ["kaartjes_pagina", "kaartjes_pdf_route"],
    },
    # ---------- Geld ----------
    {
        "groep": "Geld",
        "regel": "Kassa",
        "label": "Kassa tellen",
        "tab": "Tellen",
        "url_endpoint": "kassa_tellen",
        "endpoints": [
            "kassa_tellen",
            "kassa_telling_detail",
            "kassa_telling_bewerken",
            "kassa_telling_coupures_corrigeren",
            "kassa_telling_goedkeuren",
            "kassa_telling_pdf",
            "kassa_telling_heropenen",
        ],
    },
    {
        "groep": "Geld",
        "regel": "Kassa",
        "label": "Kassa geschiedenis",
        "tab": "Geschiedenis",
        "url_endpoint": "kassa_geschiedenis",
        "endpoints": ["kassa_geschiedenis"],
    },
    {
        "groep": "Geld",
        "regel": "Kassa",
        "label": "Afdracht / toevoeging",
        "url_endpoint": "kassa_mutatie_nieuw",
        "endpoints": ["kassa_mutatie_nieuw"],
    },
    {
        "groep": "Geld",
        "regel": "Kluis",
        "label": "Kluis tellen",
        "tab": "Tellen",
        "url_endpoint": "kluis_tellen",
        "endpoints": [
            "kluis_tellen",
            "kluis_telling_detail",
            "kluis_telling_bewerken",
            "kluis_telling_coupures_corrigeren",
            "kluis_telling_goedkeuren",
            "kluis_telling_heropenen",
        ],
    },
    {
        "groep": "Geld",
        "regel": "Kluis",
        "label": "Kluis geschiedenis",
        "tab": "Geschiedenis",
        "url_endpoint": "kluis_geschiedenis",
        "endpoints": ["kluis_geschiedenis"],
    },
    {
        "groep": "Geld",
        "regel": "Kluis",
        "label": "Storting / opname",
        "url_endpoint": "kluis_mutatie_nieuw",
        "endpoints": ["kluis_mutatie_nieuw"],
    },
    {
        "groep": "Geld",
        "label": "Omzet en kassa",
        "url_endpoint": "kassa_omzet_controle",
        "endpoints": ["kassa_omzet_controle"],
    },
    # ---------- Keuken ----------
    {
        "groep": "Keuken",
        "regel": "Keuken",
        "label": "Keukenproducten",
        "tab": "Producten",
        "url_endpoint": "keuken_voorraad",
        "endpoints": ["keuken_voorraad", "keuken_opzetten_pagina"],
        "tab_ook_op": ["keuken_opzetten_pagina"],
    },
    {
        "groep": "Keuken",
        "regel": "Keuken",
        "label": "Keuken tellen",
        "tab": "Tellen",
        "url_endpoint": "keuken_tellen",
        "endpoints": ["keuken_tellen", "keuken_tellen_lopen"],
    },
    {
        "groep": "Keuken",
        "regel": "Keuken",
        "label": "Keuken inboeken",
        "tab": "Inboeken",
        "url_endpoint": "keuken_inboeken",
        "endpoints": ["keuken_inboeken", "keuken_barcode_koppelen", "keuken_verpakking_zetten", "keuken_product_verpakking"],
    },
    {
        "groep": "Keuken",
        "regel": "Keuken",
        "label": "Keuken muteren",
        "tab": "Muteren",
        "url_endpoint": "keuken_muteren",
        "endpoints": ["keuken_muteren"],
    },
    {
        "groep": "Keuken",
        "regel": "Keuken",
        "label": "Keukentellingen",
        "tab": "Tellingen",
        "url_endpoint": "keuken_tellingen_overzicht",
        "endpoints": ["keuken_tellingen_overzicht"],
    },
    {
        "groep": "Keuken",
        "regel": "Keuken",
        "label": "Keuken prijzen",
        "tab": "Prijzen",
        "url_endpoint": "keuken_prijzen",
        "endpoints": ["keuken_prijzen"],
    },
    {
        "groep": "Keuken",
        "regel": "Keuken",
        "label": "Keuken instellingen",
        "tab": "Instellingen",
        "zoek": "frituurvet",
        "url_endpoint": "keuken_instellingen",
        "endpoints": ["keuken_instellingen"],
    },
    # ---------- Kantine-tv ----------
    {
        "groep": "Kantine-tv",
        "regel": "Kantine-tv",
        "label": "Nu op de tv's",
        "tab": "Nu",
        "zoek": "kiosk",
        "url_endpoint": "kiosk_hub",
        "endpoints": ["kiosk_hub"],
    },
    {
        "groep": "Kantine-tv",
        "regel": "Kantine-tv",
        "label": "Dia's",
        "url_endpoint": "kiosk_sponsoren_leden",
        "endpoints": ["kiosk_sponsoren_leden", "kiosk_sponsor_nieuw", "kiosk_sponsor_bewerken"],
    },
    {
        "groep": "Kantine-tv",
        "regel": "Kantine-tv",
        "label": "Diashow",
        "zoek": "standen sjablonen",
        "url_endpoint": "kiosk_diashow",
        "endpoints": [
            "kiosk_diashow",
            "kiosk_stand_plakken",
            "kiosk_scherm_instellingen",
            "kiosk_sjabloon_nieuw",
            "kiosk_sjabloon_bewerken",
        ],
    },
    {
        "groep": "Kantine-tv",
        "regel": "Kantine-tv",
        "label": "Prijzenscherm",
        "zoek": "acties bardienst uitverkocht uitgelicht",
        "url_endpoint": "kiosk_prijzen_instellingen",
        "endpoints": [
            "kiosk_prijzen_instellingen",
            "kiosk_wedstrijddag_welkom_instellingen",
            "kiosk_categorie_kolommen_instellingen",
            "kiosk_uitgelicht_product_instellingen",
            "kiosk_acties",
            "kiosk_actie_nieuw",
            "kiosk_actie_bewerken",
            "kiosk_bardienst",
            "kiosk_bardienst_bewerken",
        ],
        # De twee pagina's die er als tweede rij tabbladen onder hangen (_kiosk_prijzen_subnav.html).
        "tab_ook_op": ["kiosk_acties", "kiosk_bardienst"],
    },
    {
        "groep": "Kantine-tv",
        "regel": "Kantine-tv",
        "label": "Sponsoren",
        "url_endpoint": "kiosk_sponsorlogos",
        "endpoints": ["kiosk_sponsorlogos", "kiosk_sponsorlogo_bewerken"],
    },
    {
        "groep": "Kantine-tv",
        "regel": "Kantine-tv",
        "label": "Tv's",
        "zoek": "koppelen schermen",
        "url_endpoint": "kiosk_tvs_beheer",
        "endpoints": ["kiosk_tvs_beheer"],
    },
    {
        # Een timer linksonder op alle tv's, bijvoorbeeld voor de gehaktballen (zie kiosk_timers.py): voor iedereen.
        "groep": "Kantine-tv",
        "regel": "Kantine-tv",
        "label": "Timer op de tv",
        "tab": "Timer",
        "url_endpoint": "timer_pagina",
        "endpoints": ["timer_pagina"],
    },
    # ---------- Club van 20 ----------
    {
        "groep": "Club van 20",
        "regel": "Club van 20",
        "label": "Leden & betalingen",
        "tab": "Leden",
        "url_endpoint": "club_van_20_overzicht",
        "endpoints": ["club_van_20_overzicht", "club_van_20_lid_nieuw", "club_van_20_lid_bewerken"],
    },
    {
        "groep": "Club van 20",
        "regel": "Club van 20",
        "label": "Aanmeldingen",
        "url_endpoint": "club_van_20_aanmeldingen",
        "endpoints": ["club_van_20_aanmeldingen"],
    },
    {
        "groep": "Club van 20",
        "regel": "Club van 20",
        "label": "Projecten",
        "url_endpoint": "club_van_20_projecten",
        "endpoints": ["club_van_20_projecten", "club_van_20_project_bewerken"],
    },
    {
        "groep": "Club van 20",
        "regel": "Club van 20",
        "label": "Scherm & werving",
        "url_endpoint": "club_van_20_instellingen",
        "endpoints": ["club_van_20_instellingen"],
    },
    {
        "groep": "Club van 20",
        "regel": "Club van 20",
        "label": "Importeren / exporteren",
        "tab": "Importeren",
        "url_endpoint": "club_van_20_importeren",
        "endpoints": ["club_van_20_importeren"],
    },
    # ---------- Stemmen ----------
    {
        "groep": "Stemmen",
        "regel": "Stemmen",
        "label": "Stemmingen",
        "url_endpoint": "stemmen_overzicht",
        "endpoints": [
            "stemmen_overzicht",
            "stemvraag_nieuw",
            "stemvraag_detail",
            "stemvraag_poster_pdf",
            "stemvraag_sluiten",
            "stemvraag_heropenen",
            "stemvraag_verwijderen",
            "stemvraag_einddatum_instellen",
            "stemvraag_instellingen_bijwerken",
            "stem_goedkeuren",
            "stem_afkeuren",
        ],
    },
    {
        "groep": "Stemmen",
        "regel": "Stemmen",
        "label": "Bierbibliotheek",
        "url_endpoint": "bieren_lijst",
        "endpoints": ["bieren_lijst", "bier_verwijderen"],
    },
    # ---------- Rapporten: één pagina in het menu, de rapporten zelf staan daarop (zie RAPPORT_RUBRIEKEN) ----------
    {
        "groep": "Rapporten",
        "label": "Rapporten",
        "zoek": "alle rapporten",
        "url_endpoint": "rapporten_overzicht",
        "endpoints": ["rapporten_overzicht"],
    },
    {
        "groep": "Rapporten",
        "onder": "rapporten_overzicht",
        "label": "Verkooprapport",
        "url_endpoint": "verkooprapport",
        "endpoints": ["verkooprapport", "verkooprapport_pdf_route", "verkooprapport_csv_route"],
    },
    {
        "groep": "Rapporten",
        "onder": "rapporten_overzicht",
        "label": "Omzet per seizoen",
        "url_endpoint": "seizoensrapport",
        "endpoints": ["seizoensrapport", "seizoensrapport_csv_route", "seizoensrapport_pdf_route", "seizoensrapport_historie"],
    },
    {
        "groep": "Rapporten",
        "onder": "rapporten_overzicht",
        "label": "Seizoen in cijfers",
        "url_endpoint": "seizoen_in_cijfers_pagina",
        "endpoints": ["seizoen_in_cijfers_pagina"],
    },
    {
        "groep": "Rapporten",
        "onder": "rapporten_overzicht",
        "label": "Compacte uitdraai",
        "url_endpoint": "compacte_uitdraai",
        "endpoints": ["compacte_uitdraai", "compacte_uitdraai_pdf_route"],
    },
    {
        "groep": "Rapporten",
        "onder": "rapporten_overzicht",
        "label": "Omzet per bardienst",
        "url_endpoint": "bardienstrapport",
        "endpoints": ["bardienstrapport"],
    },
    {
        "groep": "Rapporten",
        "onder": "rapporten_overzicht",
        "label": "Marge",
        "url_endpoint": "marge_rapport",
        "endpoints": ["marge_rapport"],
    },
    {
        "groep": "Rapporten",
        "onder": "rapporten_overzicht",
        "label": "Inkoop en verkoop",
        "url_endpoint": "inkoop_verkoop_rapport",
        "endpoints": ["inkoop_verkoop_rapport"],
    },
    {
        "groep": "Rapporten",
        "onder": "rapporten_overzicht",
        "label": "Merkanalyse",
        "url_endpoint": "merk_rapport",
        "endpoints": ["merk_rapport", "merk_rapport_pdf", "merk_afspraak_toevoegen", "merk_afspraak_verwijderen"],
    },
    {
        "groep": "Rapporten",
        "onder": "rapporten_overzicht",
        "label": "Derving",
        "url_endpoint": "derving_rapport",
        "endpoints": ["derving_rapport"],
    },
    {
        "groep": "Rapporten",
        "onder": "rapporten_overzicht",
        "label": "Niet-lopers",
        "url_endpoint": "niet_lopers_rapport",
        "endpoints": ["niet_lopers_rapport"],
    },
    {
        "groep": "Rapporten",
        "onder": "rapporten_overzicht",
        "label": "Weekoverzicht",
        "url_endpoint": "week_overzicht",
        "endpoints": ["week_overzicht"],
    },
    {
        "groep": "Rapporten",
        "onder": "rapporten_overzicht",
        "label": "Wedstrijden",
        "url_endpoint": "wedstrijden_overzicht",
        "endpoints": ["wedstrijden_overzicht"],
    },
    # ---------- Beheer: ook één pagina, met per onderdeel hoe het ervoor staat (zie routes/beheer.py) ----------
    {
        "groep": "Beheer",
        "label": "Beheer",
        "url_endpoint": "beheer_overzicht",
        "endpoints": ["beheer_overzicht"],
    },
    {
        "groep": "Beheer",
        "onder": "beheer_overzicht",
        "label": "Teamagenda's",
        "zoek": "club instellingen clubinstellingen teams voetbal.nl ical",
        "url_endpoint": "club_instellingen",
        "endpoints": ["club_instellingen"],
    },
    {
        "groep": "Beheer",
        "onder": "beheer_overzicht",
        "label": "Instellingen",
        "zoek": "mededeling banner e-mail privacyverklaring",
        "url_endpoint": "instellingen_pagina",
        "endpoints": ["instellingen_pagina"],
    },
    {
        "groep": "Beheer",
        "onder": "beheer_overzicht",
        "label": "Accounts",
        "zoek": "accounts beheren gebruikers rechten secties",
        "url_endpoint": "accounts_lijst",
        "endpoints": ["accounts_lijst"],
    },
    {
        "groep": "Beheer",
        "onder": "beheer_overzicht",
        "label": "Logboek",
        "url_endpoint": "logboek",
        "endpoints": ["logboek", "logboek_csv_route", "logboek_pdf_route"],
    },
    {
        "groep": "Beheer",
        "onder": "beheer_overzicht",
        "label": "Geplande taken",
        "zoek": "systeemstatus",
        "url_endpoint": "systeemstatus",
        "endpoints": ["systeemstatus"],
    },
    {
        "groep": "Beheer",
        "onder": "beheer_overzicht",
        "label": "Back-ups",
        "zoek": "backup reservekopie",
        "url_endpoint": "backups_lijst",
        "endpoints": ["backups_lijst"],
    },
    {
        "groep": "Beheer",
        "onder": "beheer_overzicht",
        "label": "Opslag",
        "zoek": "schijfruimte",
        "url_endpoint": "opslag_pagina",
        "endpoints": ["opslag_pagina", "opslag_video_opruimen"],
    },
    {
        "groep": "Beheer",
        "onder": "beheer_overzicht",
        "label": "Foutmeldingen",
        "url_endpoint": "fouten_lijst",
        "endpoints": ["fouten_lijst"],
    },
    {
        "groep": "Beheer",
        "onder": "beheer_overzicht",
        "label": "Gebruiksstatistieken",
        "zoek": "bezoek bezoekers",
        "url_endpoint": "gebruiksstatistieken",
        "endpoints": ["gebruiksstatistieken"],
    },
    {
        "groep": "Beheer",
        "onder": "beheer_overzicht",
        "label": "Noodstop",
        "url_endpoint": "noodstop_pagina",
        "endpoints": ["noodstop_pagina"],
    },
]

# De volgorde van de onderdelen in het menu, in blokken: tussen twee blokken zit wat extra ruimte.
NAV_BLOKKEN = [
    ["Overzicht", "Agenda", "Prikbord"],
    ["Voorraad", "Bestellen", "Producten", "Geld", "Keuken"],
    ["Kantine-tv", "Club van 20", "Stemmen"],
    ["Rapporten", "Beheer"],
]
NAV_GROEP_VOLGORDE = [groep for blok in NAV_BLOKKEN for groep in blok]
_BLOK_VAN = {groep: nummer for nummer, blok in enumerate(NAV_BLOKKEN) for groep in blok}
NAV_ITEMS.sort(key=lambda item: NAV_GROEP_VOLGORDE.index(item["groep"]))

# Beheer (accounts, back-ups, logboek...) is -- op de Teamagenda's na, zie NAV_ITEM_SECTIE hierboven -- alleen voor
# beheerders (zie BEHEERDER_ENDPOINTS). Een vrijwilliger ziet deze groep daarom niet, ook al staat hij niet in
# NAV_GROEP_SECTIE.
NAV_GROEP_ALLEEN_BEHEERDER = {"Beheer"}

# Losse items in een groep die voor iedereen zichtbaar is, maar zelf alleen voor beheerders
# (de route staat dan ook in BEHEERDER_ENDPOINTS).
NAV_ITEM_ALLEEN_BEHEERDER = {
    "keuken_prijzen",
    # Omzet naast het afgerekende geld: een tekort kan op diefstal wijzen, dus alleen voor beheerders.
    "kassa_omzet_controle",
    "marge_rapport",
    "inkoop_verkoop_rapport",
    "merk_rapport",  # met de inkoopprijzen, net als de route (rechten.py)
    "gegevenscontrole",
    "producten_minimumvoorraad",
    "derving_rapport",
    "niet_lopers_rapport",
    "eigen_taken_pagina",
    "feesten_overzicht",
    "producten_prijzen",
    "bardienstrapport",
    # De kluis is gevoeliger dan de kassalade (minder mutaties, groter bedrag).
    "kluis_tellen",
    "kluis_geschiedenis",
    "kluis_mutatie_nieuw",
}

# Items alleen voor de systeembeheerder: het account dat eigenaar is (zie noodstop.py). De routes controleren dat zelf.
NAV_ITEM_ALLEEN_EIGENAAR = {"noodstop_pagina", "systeemstatus"}

# Het lijn-icoon per onderdeel (2.0, zie templates/_iconen.html), zodat je het menu in één oogopslag kunt scannen.
NAV_GROEP_ICOON = {
    "Overzicht": "start",
    "Agenda": "agenda",
    "Prikbord": "prikbord",
    "Voorraad": "voorraad",
    "Bestellen": "bestellen",
    "Producten": "producten",
    "Geld": "geld",
    "Keuken": "keuken",
    "Kantine-tv": "kantine-tv",
    "Club van 20": "club-van-20",
    "Stemmen": "stemmen",
    "Rapporten": "rapporten",
    "Beheer": "beheer",
}


def _regel_van(item):
    """Bij welke regel van het menu deze pagina hoort: (groep, naam van de regel)."""
    return item["groep"], item.get("regel") or item["label"]


_PAGINAS_PER_REGEL = Counter(_regel_van(item) for item in NAV_ITEMS)


def volledige_naam(item):
    """De naam van een pagina met het onderdeel ervoor ("Geld → Omzet en kassa"), tenzij de naam dat zelf al zegt."""
    naam, groep = item["label"], item["groep"]
    return naam if naam.lower().startswith(groep.lower()) else f"{groep} → {naam}"


def zoekt_op(item, term):
    """Hoort deze pagina bij wat iemand in de zoekbalk typt? Op de naam, het onderdeel, de regel en de andere woorden."""
    term = term.lower()
    return any(term in tekst.lower() for tekst in (item["label"], item["groep"], item.get("regel", ""), item.get("zoek", "")))


def bouw_menu(zichtbaar, endpoint=None, tellers=None):
    """Het menu voor één account op één pagina. zichtbaar: de items die het account mag zien (zie app.py), endpoint: de
    pagina die openstaat, tellers: {url_endpoint: aantal} voor een getal achter een pagina, zoals nieuwe aanmeldingen.

    {"groepen": [{"naam", "icoon", "nieuw_blok", "actief", "regels": [{"naam", "endpoint", "actief", "teller"}]}],
     "tabs":    [{"naam", "endpoint", "actief", "teller"}],  de tabbladen boven de pagina; leeg als er niets te kiezen is
     "hier":    de naam van de regel waar je bent, of None,
     "terug":   {"naam", "endpoint"} van het overzicht waar deze pagina onder valt, of None}

    Een groep met maar één regel is meteen een link. Ziet een account van een regel met meer pagina's er maar één, dan
    heet de regel zoals die pagina: een vrijwilliger ziet "Timer op de tv" en niet "Kantine-tv"."""
    tellers = tellers or {}
    te_zien = {item["url_endpoint"]: item for item in zichtbaar}
    actief = next((item for item in NAV_ITEMS if endpoint in item["endpoints"]), None)
    overzicht = te_zien.get(actief.get("onder")) if actief else None
    hier = _regel_van(overzicht or actief) if actief else None

    regels = {}
    for item in zichtbaar:
        if item.get("onder") not in te_zien:
            regels.setdefault(_regel_van(item), []).append(item)

    groepen = []
    for sleutel, paginas in regels.items():
        groep, naam = sleutel
        if not groepen or groepen[-1]["naam"] != groep:
            groepen.append({
                "naam": groep,
                "icoon": NAV_GROEP_ICOON[groep],
                "nieuw_blok": bool(groepen) and _BLOK_VAN[groep] != _BLOK_VAN[groepen[-1]["naam"]],
                "actief": False,
                "regels": [],
            })
        groepen[-1]["actief"] |= sleutel == hier
        groepen[-1]["regels"].append({
            "naam": paginas[0]["label"] if len(paginas) == 1 and _PAGINAS_PER_REGEL[sleutel] > 1 else naam,
            "endpoint": paginas[0]["url_endpoint"],
            "actief": sleutel == hier,
            "teller": sum(tellers.get(pagina["url_endpoint"], 0) for pagina in paginas),
        })

    tabs = []
    if actief and len(regels.get(_regel_van(actief), [])) > 1 and endpoint in {actief["url_endpoint"], *actief.get("tab_ook_op", ())}:
        tabs = [
            {
                "naam": pagina.get("tab") or pagina["label"],
                "endpoint": pagina["url_endpoint"],
                "actief": pagina is actief,
                "teller": tellers.get(pagina["url_endpoint"], 0),
            }
            for pagina in regels[_regel_van(actief)]
        ]
    return {
        "groepen": groepen,
        "tabs": tabs,
        "hier": next((regel["naam"] for groep in groepen for regel in groep["regels"] if regel["actief"]), None),
        "terug": {"naam": overzicht["label"], "endpoint": overzicht["url_endpoint"]} if overzicht and endpoint == actief["url_endpoint"] else None,
    }


# Eenvoudige weergave (Mijn voorkeuren): wie dat aanzet, ziet in het menu alleen zijn favorieten (de rest achter
# "Alle onderdelen") en op het overzicht grote knoppen. Zonder eigen keuze zijn dit de favorieten.
STANDAARD_FAVORIETEN = ["tellen", "boeken", "bestellijst", "bijzonderheden"]


def favoriete_items(zichtbare_items, favorieten):
    """De menu-items uit 'favorieten' (een tekst met url_endpoints, komma's ertussen; leeg = de standaard), in die
    volgorde, en alleen als dit account ze mag zien."""
    gekozen = [f for f in (favorieten or "").split(",") if f] or STANDAARD_FAVORIETEN
    per_endpoint = {item["url_endpoint"]: item for item in zichtbare_items}
    return [per_endpoint[f] for f in gekozen if f in per_endpoint]


# Rapporten (2.27.0): het overzicht per onderwerp, met in één zin wat je er ziet. Alleen wat dit account mag zien komt erop
# (zie app.py); een rapport dat hier niet staat, komt onder "Overig".
RAPPORT_RUBRIEKEN = [
    ("Omzet", "Wat er verkocht is, per periode, per week en per seizoen."),
    ("Winst en inkoop", "Wat het oplevert en hoe het zit met de leveranciers."),
    ("Voorraad", "Wat er weggaat zonder te verkopen, en wat stil blijft liggen."),
    ("Overig", "Om uit te printen, en de wedstrijden waar de prognose mee rekent."),
]
RAPPORT_UITLEG = {
    "verkooprapport": ("Omzet", "Omzet en verkochte aantallen tussen twee datums, ook als pdf of csv."),
    "week_overzicht": ("Omzet", "De afgelopen week, elke maandagochtend bijgewerkt en ook per mail."),
    "seizoensrapport": ("Omzet", "Dit seizoen naast de vorige, bijvoorbeeld voor de penningmeester."),
    "seizoen_in_cijfers_pagina": ("Omzet", "Het seizoen in een paar grote getallen, zonder bedragen (ook op de tv)."),
    "bardienstrapport": ("Omzet", "Wat er gemiddeld verkocht wordt in de diensten van iedereen op de planning."),
    "marge_rapport": ("Winst en inkoop", "Wat elk product en elke categorie oplevert, en waar je het minst verdient."),
    "inkoop_verkoop_rapport": ("Winst en inkoop", "Wat er is ingekocht naast wat er verkocht is en nog ligt."),
    "merk_rapport": ("Winst en inkoop", "Alles over één merk, voor een gesprek met de vertegenwoordiger."),
    "derving_rapport": ("Voorraad", "Wat er zonder te verkopen uit de voorraad ging: breuk, over de datum, weggegeven."),
    "niet_lopers_rapport": ("Voorraad", "Producten die wel geteld zijn maar niet verkopen: daar zit geld vast."),
    "compacte_uitdraai": ("Overig", "Kasverslag, kluis en voorraad op één A4, om uit te printen."),
    "wedstrijden_overzicht": ("Overig", "De komende thuiswedstrijden; zelf een wedstrijd toevoegen of afgelasten."),
}
