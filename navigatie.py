"""De zijbalk: welke groepen en pagina's er in het menu staan, en welke daarvan
bij welke sectie horen, plus het kortere menu van de handterminal-weergave.

Puur gegevens (geen code). Een nieuwe pagina in het menu: voeg een item toe aan
NAV_ITEMS (groep, endpoints, url_endpoint, label). Met "verborgen": True staat een pagina niet in de zijbalk, maar wel
in het zoeken, bij de favorieten en (voor een rapport) op Alle rapporten; daar staat dan de zijbalk op."""

# Voor het filteren van de zijbalk: welke navigatiegroep hoort bij welke
# sectie. "Start" en "Rapporten" staan hier bewust niet in -- die blijven
# voor iedereen zichtbaar, net als het vroegere "Algemeen".
NAV_GROEP_SECTIE = {
    "Voorraad": "voorraad",
    "Bestellen": "voorraad",
    "Producten": "voorraad",
    "Keuken": "keuken",
    "Stemmen": "stemmen",
    "Kantine-tv": "kantine_tv",
    "Club van 20": "club_van_20",
}
# Uitzondering per los NAV-item (i.p.v. de hele groep) op NAV_GROEP_SECTIE/
# NAV_GROEP_ALLEEN_BEHEERDER hieronder -- voor een item dat wél sectie-
# gebonden is terwijl de rest van zijn zijbalkgroep anders is. "Geld" bevat
# bijvoorbeeld de kassa (sectie kassa) én de kluis (alleen beheerders), en in
# "Beheer" is Club instellingen delegeerbaar terwijl Accounts/Back-ups/
# Instellingen dat niet zijn.
NAV_ITEM_SECTIE = {
    "club_instellingen": "club",
    "kassa_tellen": "kassa",
    "kassa_geschiedenis": "kassa",
    "kassa_mutatie_nieuw": "kassa",
}

NAV_ITEMS = [
    {
        "groep": "Start",
        "endpoints": ["dashboard"],
        "url_endpoint": "dashboard",
        "label": "Overzicht",
    },
    {
        "groep": "Start",
        "endpoints": ["agenda", "agenda_koppelen"],
        "url_endpoint": "agenda",
        "label": "Agenda",
    },
    {
        # Een feest in één keer klaarzetten, en achteraf hoe het ging (2.30.0, zie feesten.py).
        "groep": "Start",
        "endpoints": ["feesten_overzicht", "feest_nieuw", "feest_detail"],
        "url_endpoint": "feesten_overzicht",
        "label": "Feesten",
    },
    {
        "groep": "Start",
        "endpoints": ["bijzonderheden"],
        "url_endpoint": "bijzonderheden",
        "label": "Prikbord",
    },
    {
        # Een timer linksonder op alle tv's, bijvoorbeeld voor de gehaktballen (zie kiosk_timers.py): voor iedereen.
        "groep": "Start",
        "endpoints": ["timer_pagina"],
        "url_endpoint": "timer_pagina",
        "label": "Timer op de tv",
    },
    {
        "groep": "Start",
        "endpoints": ["eigen_taken_pagina", "eigen_taak_nieuw", "eigen_taak_verwijderen"],
        "url_endpoint": "eigen_taken_pagina",
        "label": "Taken",
    },
    {
        "groep": "Voorraad",
        "endpoints": ["voorraadoverzicht"],
        "url_endpoint": "voorraadoverzicht",
        "label": "Voorraadoverzicht",
    },
    {
        "groep": "Voorraad",
        "endpoints": ["boeken", "levering_inboeken"],
        "url_endpoint": "boeken",
        "label": "In/uit boeken",
    },
    {
        "groep": "Voorraad",
        "endpoints": ["geschiedenis"],
        "url_endpoint": "geschiedenis",
        "label": "Mutatieoverzicht",
    },
    {
        "groep": "Voorraad",
        "endpoints": [
            "tellen",
            "tellen_dagen",
            "tellen_lopen",
            "tellen_lopen_starten",
            "tellen_lopen_hervatten",
            "tellen_lopen_controleren",
            "looproute_pagina",
        ],
        "url_endpoint": "tellen",
        "label": "Voorraad tellen",
    },
    {
        "groep": "Voorraad",
        "endpoints": ["tellingen_overzicht", "tellingen_cijfers", "telling_detail", "telling_regels", "tellingen_gecombineerd_pdf",
                      "tellingen_telfouten"],
        "url_endpoint": "tellingen_overzicht",
        "label": "Tellingen",
    },
    {
        "groep": "Voorraad",
        "endpoints": ["kaartjes_pagina", "kaartjes_pdf_route"],
        "url_endpoint": "kaartjes_pagina",
        "label": "Kaartjes printen",
    },
    {
        "groep": "Bestellen",
        "endpoints": ["bestellijst", "bestellijst_voorspeld", "bestelling_aanmaken", "bestelling_nieuw", "bestelling_inboeken", "manco_afhandelen",
                      "bestellijst_nalopen", "besteloverzicht_pagina"],
        "url_endpoint": "bestellijst",
        "label": "Bestellijst",
    },
    {
        "groep": "Bestellen",
        # Met Prognose en verkoop als tweede tabblad (_prognose_tabs.html).
        "endpoints": ["prognose_pagina", "prognose_resultaat", "prognose_terugblik", "prognose_stop"],
        "url_endpoint": "prognose_pagina",
        "label": "Prognose",
    },
    {
        "groep": "Bestellen",
        "endpoints": ["boodschappenlijst"],
        "url_endpoint": "boodschappenlijst",
        "label": "Boodschappenlijst",
    },
    {
        "groep": "Bestellen",
        "endpoints": ["bestellingen_overzicht"],
        "url_endpoint": "bestellingen_overzicht",
        "label": "Bestellingen",
    },
    {
        "groep": "Bestellen",
        "endpoints": ["facturen_overzicht", "factuur_ronde"],
        "url_endpoint": "facturen_overzicht",
        "label": "Factuur inboeken",
    },
    {
        "groep": "Bestellen",
        "endpoints": ["leveranciers_lijst", "leverancier_nieuw", "leverancier_bewerken"],
        "url_endpoint": "leveranciers_lijst",
        "label": "Leveranciers",
    },
    {
        "groep": "Producten",
        "endpoints": [
            "producten_lijst",
            "product_nieuw",
            "product_bewerken",
            "product_oude_tellingen",
            "categorieen_lijst",
            "producten_bulk_bewerken",
            "producten_gearchiveerd",
        ],
        "url_endpoint": "producten_lijst",
        "label": "Producten",
    },
    {
        "groep": "Producten",
        "endpoints": ["barcodes_overzicht", "barcode_zoeken", "artikel_nieuw", "artikel_bewerken"],
        "url_endpoint": "barcodes_overzicht",
        "label": "Barcodes",
    },
    {
        "groep": "Producten",
        "endpoints": ["prijslijst_pagina", "prijslijst_pdf_route"],
        "url_endpoint": "prijslijst_pagina",
        "label": "Prijslijst",
    },
    {
        "groep": "Producten",
        "endpoints": ["producten_prijzen", "prijs_gepland_verwijderen"],
        "url_endpoint": "producten_prijzen",
        "label": "Prijzen aanpassen",
    },
    {
        "groep": "Producten",
        "endpoints": ["producten_minimumvoorraad"],
        "url_endpoint": "producten_minimumvoorraad",
        "label": "Minimumvoorraad",
    },
    {
        "groep": "Producten",
        "endpoints": ["gegevenscontrole"],
        "url_endpoint": "gegevenscontrole",
        "label": "Gegevenscontrole",
    },
    {
        "groep": "Producten",
        "endpoints": ["verbruiksvoorwerpen_lijst"],
        "url_endpoint": "verbruiksvoorwerpen_lijst",
        "label": "Verbruiksvoorwerpen",
    },
    {
        "groep": "Geld",
        "endpoints": [
            "kassa_tellen",
            "kassa_telling_detail",
            "kassa_telling_bewerken",
            "kassa_telling_goedkeuren",
            "kassa_telling_pdf",
            "kassa_telling_heropenen",
        ],
        "url_endpoint": "kassa_tellen",
        "label": "Kassa tellen",
    },
    {
        "groep": "Geld",
        "endpoints": ["kassa_geschiedenis"],
        "url_endpoint": "kassa_geschiedenis",
        "label": "Kassa geschiedenis",
    },
    {
        "groep": "Geld",
        "endpoints": ["kassa_mutatie_nieuw"],
        "url_endpoint": "kassa_mutatie_nieuw",
        "label": "Afdracht / toevoeging",
    },
    {
        "groep": "Geld",
        "endpoints": ["kassa_omzet_controle"],
        "url_endpoint": "kassa_omzet_controle",
        "label": "Omzet en kassa",
    },
    {
        "groep": "Geld",
        "endpoints": [
            "kluis_tellen",
            "kluis_telling_detail",
            "kluis_telling_bewerken",
            "kluis_telling_goedkeuren",
            "kluis_telling_heropenen",
        ],
        "url_endpoint": "kluis_tellen",
        "label": "Kluis tellen",
    },
    {
        "groep": "Geld",
        "endpoints": ["kluis_geschiedenis"],
        "url_endpoint": "kluis_geschiedenis",
        "label": "Kluis geschiedenis",
    },
    {
        "groep": "Geld",
        "endpoints": ["kluis_mutatie_nieuw"],
        "url_endpoint": "kluis_mutatie_nieuw",
        "label": "Storting / opname",
    },
    {
        "groep": "Keuken",
        "endpoints": ["keuken_voorraad", "keuken_opzetten_pagina"],
        "url_endpoint": "keuken_voorraad",
        "label": "Producten",
    },
    {
        "groep": "Keuken",
        "endpoints": ["keuken_tellen", "keuken_tellen_lopen"],
        "url_endpoint": "keuken_tellen",
        "label": "Tellen",
    },
    {
        "groep": "Keuken",
        "endpoints": ["keuken_inboeken", "keuken_barcode_koppelen", "keuken_verpakking_zetten", "keuken_product_verpakking"],
        "url_endpoint": "keuken_inboeken",
        "label": "Inboeken",
    },
    {
        "groep": "Keuken",
        "endpoints": ["keuken_muteren"],
        "url_endpoint": "keuken_muteren",
        "label": "Muteren",
    },
    {
        "groep": "Keuken",
        "endpoints": ["keuken_tellingen_overzicht"],
        "url_endpoint": "keuken_tellingen_overzicht",
        "label": "Tellingen",
    },
    {
        "groep": "Keuken",
        "endpoints": ["keuken_prijzen"],
        "url_endpoint": "keuken_prijzen",
        "label": "Prijzen",
    },
    {
        "groep": "Keuken",
        "endpoints": ["keuken_instellingen"],
        "url_endpoint": "keuken_instellingen",
        "label": "Instellingen",
    },
    # De kantine-tv (1.79.0): dezelfde onderdelen als de tabbladen bovenaan elke pagina (templates/_kt_kop.html).
    {
        "groep": "Kantine-tv",
        "endpoints": ["kiosk_hub"],
        "url_endpoint": "kiosk_hub",
        "label": "Nu",
    },
    {
        "groep": "Kantine-tv",
        "endpoints": [
            "kiosk_sponsoren_leden",
            "kiosk_sponsor_nieuw",
            "kiosk_sponsor_bewerken",
        ],
        "url_endpoint": "kiosk_sponsoren_leden",
        "label": "Dia's",
    },
    {
        "groep": "Kantine-tv",
        "endpoints": [
            "kiosk_diashow",
            "kiosk_stand_plakken",
            "kiosk_scherm_instellingen",
            "kiosk_sjabloon_nieuw",
            "kiosk_sjabloon_bewerken",
        ],
        "url_endpoint": "kiosk_diashow",
        "label": "Diashow",
    },
    {
        "groep": "Kantine-tv",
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
        "url_endpoint": "kiosk_prijzen_instellingen",
        "label": "Prijzenscherm",
    },
    {
        "groep": "Kantine-tv",
        "endpoints": ["kiosk_sponsorlogos", "kiosk_sponsorlogo_bewerken"],
        "url_endpoint": "kiosk_sponsorlogos",
        "label": "Sponsoren",
    },
    {
        "groep": "Kantine-tv",
        "endpoints": ["kiosk_tvs_beheer"],
        "url_endpoint": "kiosk_tvs_beheer",
        "label": "Tv's",
    },
    {
        "groep": "Club van 20",
        "endpoints": [
            "club_van_20_overzicht",
            "club_van_20_lid_nieuw",
            "club_van_20_lid_bewerken",
        ],
        "url_endpoint": "club_van_20_overzicht",
        "label": "Leden & betalingen",
    },
    {
        "groep": "Club van 20",
        "endpoints": ["club_van_20_aanmeldingen"],
        "url_endpoint": "club_van_20_aanmeldingen",
        "label": "Aanmeldingen",
    },
    {
        "groep": "Club van 20",
        "endpoints": ["club_van_20_projecten", "club_van_20_project_bewerken"],
        "url_endpoint": "club_van_20_projecten",
        "label": "Projecten",
    },
    {
        "groep": "Club van 20",
        "endpoints": ["club_van_20_instellingen"],
        "url_endpoint": "club_van_20_instellingen",
        "label": "Scherm & werving",
    },
    {
        "groep": "Club van 20",
        "endpoints": ["club_van_20_importeren"],
        "url_endpoint": "club_van_20_importeren",
        "label": "Importeren / exporteren",
    },
    {
        "groep": "Stemmen",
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
        "url_endpoint": "stemmen_overzicht",
        "label": "Overzicht",
    },
    {
        "groep": "Stemmen",
        "endpoints": ["bieren_lijst", "bier_verwijderen"],
        "url_endpoint": "bieren_lijst",
        "label": "Bierbibliotheek",
    },
    {
        "groep": "Rapporten",
        "endpoints": ["rapporten_overzicht"],
        "url_endpoint": "rapporten_overzicht",
        "label": "Alle rapporten",
    },
    {
        "groep": "Rapporten",
        "endpoints": ["verkooprapport", "verkooprapport_pdf_route", "verkooprapport_csv_route"],
        "url_endpoint": "verkooprapport",
        "label": "Verkooprapport",
    },
    {
        "groep": "Rapporten",
        "endpoints": ["seizoensrapport", "seizoensrapport_csv_route", "seizoensrapport_pdf_route"],
        "url_endpoint": "seizoensrapport",
        "verborgen": True,
        "label": "Omzet per seizoen",
    },
    {
        "groep": "Rapporten",
        "endpoints": ["seizoen_in_cijfers_pagina"],
        "url_endpoint": "seizoen_in_cijfers_pagina",
        "verborgen": True,
        "label": "Seizoen in cijfers",
    },
    {
        "groep": "Rapporten",
        "endpoints": ["compacte_uitdraai", "compacte_uitdraai_pdf_route"],
        "url_endpoint": "compacte_uitdraai",
        "verborgen": True,
        "label": "Compacte uitdraai",
    },
    {
        "groep": "Rapporten",
        "endpoints": ["bardienstrapport"],
        "url_endpoint": "bardienstrapport",
        "verborgen": True,
        "label": "Omzet per bardienst",
    },
    {
        "groep": "Rapporten",
        "endpoints": ["marge_rapport"],
        "url_endpoint": "marge_rapport",
        "label": "Marge",
    },
    {
        "groep": "Rapporten",
        "endpoints": ["inkoop_verkoop_rapport"],
        "url_endpoint": "inkoop_verkoop_rapport",
        "verborgen": True,
        "label": "Inkoop en verkoop",
    },
    {
        "groep": "Rapporten",
        "endpoints": ["merk_rapport", "merk_rapport_pdf", "merk_afspraak_toevoegen", "merk_afspraak_verwijderen"],
        "url_endpoint": "merk_rapport",
        "verborgen": True,
        "label": "Merkanalyse",
    },
    {
        "groep": "Rapporten",
        "endpoints": ["derving_rapport"],
        "url_endpoint": "derving_rapport",
        "verborgen": True,
        "label": "Derving",
    },
    {
        "groep": "Rapporten",
        "endpoints": ["niet_lopers_rapport"],
        "url_endpoint": "niet_lopers_rapport",
        "verborgen": True,
        "label": "Niet-lopers",
    },
    {
        "groep": "Rapporten",
        "endpoints": ["week_overzicht"],
        "url_endpoint": "week_overzicht",
        "label": "Weekoverzicht",
    },
    {
        "groep": "Rapporten",
        "endpoints": ["wedstrijden_overzicht"],
        "url_endpoint": "wedstrijden_overzicht",
        "verborgen": True,
        "label": "Wedstrijden",
    },
    {
        "groep": "Beheer",
        "endpoints": ["accounts_lijst"],
        "url_endpoint": "accounts_lijst",
        "label": "Accounts beheren",
    },
    {
        "groep": "Beheer",
        "endpoints": ["noodstop_pagina"],
        "url_endpoint": "noodstop_pagina",
        "label": "Noodstop",
    },
    {
        "groep": "Beheer",
        "endpoints": ["systeemstatus"],
        "url_endpoint": "systeemstatus",
        "label": "Systeemstatus",
    },
    {
        "groep": "Beheer",
        "endpoints": ["club_instellingen"],
        "url_endpoint": "club_instellingen",
        "label": "Club instellingen",
    },
    {
        "groep": "Beheer",
        "endpoints": ["logboek", "logboek_csv_route", "logboek_pdf_route"],
        "url_endpoint": "logboek",
        "label": "Logboek",
    },
    {
        "groep": "Beheer",
        "endpoints": ["backups_lijst"],
        "url_endpoint": "backups_lijst",
        "label": "Back-ups",
    },
    {
        "groep": "Beheer",
        "endpoints": ["opslag_pagina", "opslag_video_opruimen"],
        "url_endpoint": "opslag_pagina",
        "label": "Opslag",
    },
    {
        "groep": "Beheer",
        "endpoints": ["instellingen_pagina"],
        "url_endpoint": "instellingen_pagina",
        "label": "Instellingen",
    },
    {
        "groep": "Beheer",
        "endpoints": ["gebruiksstatistieken"],
        "url_endpoint": "gebruiksstatistieken",
        "label": "Gebruiksstatistieken",
    },
    {
        "groep": "Beheer",
        "endpoints": ["fouten_lijst"],
        "url_endpoint": "fouten_lijst",
        "label": "Foutmeldingen",
    },
]

# Groepen komen in deze volgorde in de zijbalk te staan (Python dicts noch
# SQL-resultaten garanderen een stabiele groepsvolgorde als items ooit worden
# herschikt, dus NAV_ITEMS wordt bij het opbouwen van de zijbalk hierop
# gesorteerd). Nieuwe groepen hoeven hier alleen aan toegevoegd te worden om
# vanzelf een eigen sectie te krijgen.
NAV_GROEP_VOLGORDE = [
    "Start",
    "Voorraad",
    "Bestellen",
    "Producten",
    "Geld",
    "Keuken",
    "Kantine-tv",
    "Club van 20",
    "Stemmen",
    "Rapporten",
    "Beheer",
]
NAV_ITEMS.sort(key=lambda item: NAV_GROEP_VOLGORDE.index(item["groep"]))

# Beheer (accounts, back-ups, logboek...) is -- op het "club_instellingen"-item na, zie
# NAV_ITEM_SECTIE hierboven -- volledig beheerder-only (zie BEHEERDER_ENDPOINTS). De zijbalk toont
# deze groep daarom nooit aan een vrijwilliger, ook al staat hij niet in NAV_GROEP_SECTIE.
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

# Een klein pictogram voor elke groep, zodat je het menu in één oogopslag kunt scannen.
# Het lijn-icoon per groep in de zijbalk (2.0, zie templates/_iconen.html).
NAV_GROEP_ICOON = {
    "Start": "start",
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

# Eenvoudige weergave (Mijn voorkeuren): wie dat aanzet, ziet in het menu alleen zijn favorieten (de rest achter
# "Alle onderdelen") en op het overzicht grote knoppen. Zonder eigen keuze zijn dit de favorieten.
STANDAARD_FAVORIETEN = ["tellen", "boeken", "bestellijst", "bijzonderheden"]


def favoriete_items(zichtbare_items, favorieten):
    """De menu-items uit 'favorieten' (een tekst met url_endpoints, komma's ertussen; leeg = de standaard), in die
    volgorde, en alleen als dit account ze mag zien."""
    gekozen = [f for f in (favorieten or "").split(",") if f] or STANDAARD_FAVORIETEN
    per_endpoint = {item["url_endpoint"]: item for item in zichtbare_items}
    return [per_endpoint[f] for f in gekozen if f in per_endpoint]


# Alle rapporten (2.27.0): het overzicht per onderwerp, met in één zin wat je er ziet. Alleen wat dit account in het menu
# mag zien komt erop (zie app.py); een rapport dat hier niet staat, komt onder "Overig".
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
