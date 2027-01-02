"""Migraties: kolommen en gegevens die zijn toegevoegd nadat de database van een
bestaande installatie al was aangemaakt. CREATE TABLE IF NOT EXISTS (schema.sql)
vult die niet aan, dus dat gebeurt hier, zelfhelend, bij elke start."""

from datetime import date, datetime

import taakstatus
from database.seed import SEED_PRODUCTEN
from helpers import club_van_team_naam, voeg_maanden_toe


# Columns added after the initial release. CREATE TABLE IF NOT EXISTS won't
# retrofit these onto a database file that was created before the column
# existed, so they're added by hand on every connection (cheap PRAGMA check).
KOLOM_MIGRATIES = [
    ("producten", "verkoopprijs", "REAL NOT NULL DEFAULT 0"),
    ("producten", "artikelcode", "TEXT"),
    ("producten", "actief", "INTEGER NOT NULL DEFAULT 1"),
    ("mutaties", "telling_id", "INTEGER REFERENCES tellingen(id)"),
    ("gebruikers", "rol", "TEXT NOT NULL DEFAULT 'beheerder'"),
    ("gebruikers", "laatste_login", "TEXT"),
    # Hoeveel keer "overal uitloggen" is gebruikt: een sessie met een oudere versie is niet meer geldig.
    ("gebruikers", "sessie_versie", "INTEGER NOT NULL DEFAULT 0"),
    ("producten", "besteleenheid", "TEXT"),
    ("producten", "besteleenheid_factor", "INTEGER NOT NULL DEFAULT 1"),
    ("producten", "inkoopprijs", "REAL NOT NULL DEFAULT 0"),
    ("producten", "subcategorie", "TEXT"),
    ("gebruikers", "email", "TEXT"),
    ("gebruikers", "reset_token_hash", "TEXT"),
    ("gebruikers", "reset_token_verloopt", "TEXT"),
    ("gebruikers", "mail_factuur", "INTEGER NOT NULL DEFAULT 0"),
    ("gebruikers", "mail_week_overzicht", "INTEGER NOT NULL DEFAULT 0"),
    ("gebruikers", "mail_club_aanmelding", "INTEGER NOT NULL DEFAULT 0"),
    ("instellingen", "banner_tekst", "TEXT"),
    # Hoeveel schijfruimte de hosting voor deze site beschikbaar heeft (MB), voor de waarschuwing bij Beheer > Opslag.
    ("instellingen", "opslag_quota_mb", "INTEGER NOT NULL DEFAULT 1024"),
    # De laatste opslagmeting (zie opslag.py): het dashboard leest dit, zodat het niet zelf alle bestanden telt.
    ("instellingen", "opslag_gemeten_bytes", "INTEGER"),
    ("instellingen", "opslag_gemeten_op", "TEXT"),
    # Waarom er iets is uitgeboekt zonder verkocht te zijn (breuk, over de datum, ...), voor het derving-overzicht.
    ("mutaties", "reden", "TEXT"),
    # Een dia op de kantine-tv alleen tonen tussen twee data (leeg: geen grens).
    ("kiosk_sponsoren", "zichtbaar_vanaf", "TEXT"),
    ("kiosk_sponsoren", "zichtbaar_tot", "TEXT"),
    # Eigen taken: terugkerend (zie eigen_taken.py), pas zichtbaar vanaf een datum, en een checklist met stappen.
    ("taken", "herhaling", "TEXT"),
    ("taken", "start_op", "TEXT"),
    ("taken", "stappen", "TEXT"),
    ("taak_toewijzingen", "afgevinkt", "TEXT"),
    ("instellingen", "privacy_contact", "TEXT"),
    # Weekdagen waarop de kantine verkoopt, maandag = 0 ("2,5" = woensdag en
    # zaterdag), zie voorspelling.lees_verkoopdagen. Afwijkende datums staan in
    # verkoop_uitzonderingen.
    ("instellingen", "verkoopdagen", "TEXT NOT NULL DEFAULT '2,5'"),
    ("instellingen", "kassalade_stand", "REAL NOT NULL DEFAULT 0"),
    ("instellingen", "kluis_stand", "REAL NOT NULL DEFAULT 0"),
    ("mutaties", "gebruiker_id", "INTEGER REFERENCES gebruikers(id)"),
    ("tellingen", "gebruiker_id", "INTEGER REFERENCES gebruikers(id)"),
    ("bestellingen", "besteld_door_id", "INTEGER REFERENCES gebruikers(id)"),
    ("bestellingen", "referentie", "TEXT"),
    ("kassa_tellingen", "goedgekeurd_door_id", "INTEGER REFERENCES gebruikers(id)"),
    ("kassa_tellingen", "goedgekeurd_door", "TEXT"),
    ("kassa_tellingen", "goedgekeurd_op", "TEXT"),
    ("kassa_tellingen", "goedkeuring_opmerking", "TEXT"),
    ("mededelingen", "urgent", "INTEGER NOT NULL DEFAULT 0"),
    ("mededelingen", "afgehandeld", "INTEGER NOT NULL DEFAULT 0"),
    ("mededelingen", "afgehandeld_door", "TEXT"),
    ("mededelingen", "afgehandeld_op", "TEXT"),
    ("stemopties", "afbeelding", "TEXT"),
    ("stemmen", "naam", "TEXT"),
    ("stemmen", "afgekeurd", "INTEGER NOT NULL DEFAULT 0"),
    ("stemvragen", "sluit_op", "TEXT"),
    ("stemvragen", "toon_uitslag", "INTEGER NOT NULL DEFAULT 1"),
    ("stemvragen", "opmerking_toegestaan", "INTEGER NOT NULL DEFAULT 0"),
    ("stemmen", "opmerking", "TEXT"),
    ("stemvragen", "aantal_keuzes", "INTEGER NOT NULL DEFAULT 1"),
    ("producten", "afbeelding", "TEXT"),
    ("bestelregels", "manco", "INTEGER NOT NULL DEFAULT 0"),
    ("categorieen", "verkoopprijs_verplicht", "INTEGER NOT NULL DEFAULT 1"),
    ("producten", "glazen_per_fust", "INTEGER NOT NULL DEFAULT 0"),
    ("producten", "prijs_per_glas", "REAL NOT NULL DEFAULT 0"),
    # Productkaart (1.45.0): het merk apart van de naam, en 'Niet tellen' voor bijv. een kassaknop zonder voorraad.
    ("producten", "merk", "TEXT"),
    ("producten", "niet_tellen", "INTEGER NOT NULL DEFAULT 0"),
    ("producten", "leverancier_id", "INTEGER REFERENCES leveranciers(id)"),
    # Archiveren (1.45.1): een oud product dat in tellingen staat (dus niet weg kan) uit alle lijsten halen.
    ("producten", "gearchiveerd", "INTEGER NOT NULL DEFAULT 0"),
    ("producten", "gearchiveerd_op", "TEXT"),
    # Eenvoudige weergave (1.45.0): alleen de eigen favorieten in het menu en als grote knoppen op het overzicht.
    ("gebruikers", "eenvoudig", "INTEGER NOT NULL DEFAULT 0"),
    ("gebruikers", "favorieten", "TEXT"),
    # Gebruiksstatistieken (1.45.0): hoe lang een pagina duurde, en of een bezoek van een programma kwam (zoekmachine)
    # of een doorverwijzing naar de inlogpagina was (zie log_paginabezoek in app.py).
    ("paginabezoeken", "duur_ms", "INTEGER"),
    ("paginabezoeken", "soort", "TEXT"),
    # Evenementen (1.45.2): 'druk' (toernooi, feest, verhuur) of 'rustig' (lunch, vergadering, teamactiviteit).
    ("evenementen", "soort", "TEXT NOT NULL DEFAULT 'druk'"),
    # Voor wie het evenement is (bijv. 'UC'): 'UC Lunch' en 'UC Activiteit' leren dan samen een eigen bijstelling.
    ("evenementen", "groep", "TEXT"),
    # Feesten (2.30.0, zie feesten.py): een druk evenement met alles erbij. De tijden ('20:00'; een einde vóór het begin is
    # na middernacht), de map met dia's, het feest waar het op lijkt, hoe druk het wordt (in % van dat feest), de notities
    # voor de volgende keer, wat dit feest niet nodig heeft ('dias,taken') en wanneer er besteld is.
    ("evenementen", "begin_tijd", "TEXT"),
    ("evenementen", "eind_tijd", "TEXT"),
    ("evenementen", "map_id", "INTEGER"),
    ("evenementen", "voorbeeld_id", "INTEGER"),
    ("evenementen", "drukte", "INTEGER NOT NULL DEFAULT 100"),
    ("evenementen", "notitie", "TEXT"),
    ("evenementen", "niet_nodig", "TEXT NOT NULL DEFAULT ''"),
    ("evenementen", "besteld_op", "TEXT"),
    # De agenda (2.34.0, zie evenementen.py): wat voor iets het is ('feest', 'toernooi', ...), voor hoeveel mensen, en wat je
    # erover moet weten. klaargezet: iemand is er bij Start > Feesten mee bezig; de tijden alleen zeggen dat niet meer, want
    # die vul je sinds 2.34.0 ook op de agenda in.
    ("evenementen", "type", "TEXT"),
    ("evenementen", "personen", "INTEGER"),
    ("evenementen", "bijzonderheden", "TEXT"),
    ("evenementen", "klaargezet", "INTEGER NOT NULL DEFAULT 0"),
    # Het affiche op de kantine-tv, dat aftelt tot het evenement (2.35.0, zie evenementen.op_tv). Per evenement vink je aan
    # of het erop mag: een verhuur of een verjaardag hoeft niet iedereen te zien.
    ("evenementen", "op_tv", "INTEGER NOT NULL DEFAULT 0"),
    ("taken", "evenement_id", "INTEGER"),
    # Een actie die bij een feest hoort, staat alleen tussen deze tijden op het prijzenscherm; zonder tijden altijd.
    ("kiosk_acties", "evenement_id", "INTEGER"),
    ("kiosk_acties", "vanaf", "TEXT"),
    ("kiosk_acties", "tot", "TEXT"),
    # Verkoopdagen (1.46.1): weekdagen waarop de kantine alleen open is als er een thuiswedstrijd is (bijv. zaterdag).
    ("instellingen", "verkoopdagen_wedstrijd", "TEXT NOT NULL DEFAULT ''"),
    # De noodstop (zie noodstop.py): de hele site en de schermen afsluiten. Alleen de eigenaar (gebruikers.eigenaar)
    # kan afsluiten en weer openen; openen vraagt ook de noodcode (alleen als hash bewaard).
    ("instellingen", "noodstop_actief", "INTEGER NOT NULL DEFAULT 0"),
    ("instellingen", "noodstop_sinds", "TEXT"),
    ("instellingen", "noodstop_door", "TEXT"),
    ("instellingen", "noodstop_reden", "TEXT"),
    ("instellingen", "noodstop_code_hash", "TEXT"),
    ("instellingen", "noodstop_pogingen", "INTEGER NOT NULL DEFAULT 0"),
    ("instellingen", "noodstop_geblokkeerd_tot", "TEXT"),
    ("gebruikers", "eigenaar", "INTEGER NOT NULL DEFAULT 0"),
    # Kassa tellen (1.45.0): de kaartbetalingen uit het PayPal-overzicht, naast het contante bedrag.
    ("kassa_tellingen", "kaart_omzet", "REAL NOT NULL DEFAULT 0"),
    # Hoeveel glazen er in een prijsoptie gaan (bijv. een pitcher), voor de kostprijs in het rapport Marge.
    ("product_prijsopties", "glazen", "REAL NOT NULL DEFAULT 0"),
    # Een geplande prijs die een actie beëindigt (de oude prijs komt terug), zie prijzen.py.
    ("prijs_wijzigingen_gepland", "opmerking", "TEXT"),
    # Prijsadvies in het rapport Marge: onder deze marge (in %) stelt de site een nieuwe prijs voor.
    ("instellingen", "doelmarge_pct", "INTEGER NOT NULL DEFAULT 30"),
    ("kassa_tellingen", "contante_omzet_voor_correctie", "REAL"),
    ("kassa_tellingen", "contante_omzet_gecorrigeerd_door_id", "INTEGER REFERENCES gebruikers(id)"),
    ("kassa_tellingen", "contante_omzet_gecorrigeerd_door", "TEXT"),
    ("kassa_tellingen", "contante_omzet_gecorrigeerd_op", "TEXT"),
    ("kassa_tellingen", "contante_omzet_correctie_opmerking", "TEXT"),
    ("kassa_tellingen", "geteld_bedrag_voor_correctie", "REAL"),
    ("kassa_tellingen", "geteld_bedrag_gecorrigeerd_door_id", "INTEGER REFERENCES gebruikers(id)"),
    ("kassa_tellingen", "geteld_bedrag_gecorrigeerd_door", "TEXT"),
    ("kassa_tellingen", "geteld_bedrag_gecorrigeerd_op", "TEXT"),
    ("kassa_tellingen", "geteld_bedrag_correctie_opmerking", "TEXT"),
    ("kassa_mutaties", "bedrag_voor_correctie", "REAL"),
    ("kassa_mutaties", "gecorrigeerd_door_id", "INTEGER REFERENCES gebruikers(id)"),
    ("kassa_mutaties", "gecorrigeerd_door", "TEXT"),
    ("kassa_mutaties", "gecorrigeerd_op", "TEXT"),
    ("kassa_mutaties", "correctie_opmerking", "TEXT"),
    ("telling_regels", "geteld_aantal_voor_correctie", "INTEGER"),
    ("telling_regels", "gecorrigeerd_door_id", "INTEGER REFERENCES gebruikers(id)"),
    ("telling_regels", "gecorrigeerd_door", "TEXT"),
    ("telling_regels", "gecorrigeerd_op", "TEXT"),
    ("telling_regels", "correctie_opmerking", "TEXT"),
    ("instellingen", "frituurvet_interval_dagen", "INTEGER NOT NULL DEFAULT 14"),
    # Default bewust "alles" i.p.v. leeg: bestaande vrijwilligers hadden tot nu
    # toe altijd volledige toegang tot Kassa/Keuken/Voorraad/Stemmen (er was
    # geen sectiebeperking), dus deze migratie mag niemand er bij de eerste
    # herstart na de update ineens uit gooien. Een beheerder kan het daarna
    # per account versmallen via Accounts.
    ("gebruikers", "secties", "TEXT NOT NULL DEFAULT 'voorraad,kassa,keuken,stemmen'"),
    ("producten", "auto_inactief_bij_nul", "INTEGER NOT NULL DEFAULT 0"),
    ("producten", "toon_op_kiosk", "INTEGER NOT NULL DEFAULT 0"),
    # Puur voor het prijzenscherm -- een snelle "even geen voorraad meer"
    # markering, los van de actief-status. Met de hand (zie
    # kiosk_product_uitverkocht_wisselen en de handterminal), en de site zet
    # hem ook zelf aan als een product op 0 komt en weer uit als er weer
    # voorraad is (2.29.0, zie helpers.producten.werk_uitverkocht_bij).
    ("producten", "kiosk_uitverkocht", "INTEGER NOT NULL DEFAULT 0"),
    ("club_van_20_leden", "status", "TEXT NOT NULL DEFAULT 'actief'"),
    # Losse kolommen i.p.v. alleen een looptijd, zodat een gewijzigde
    # standaard-looptijd (zie kiosk_scherm_instellingen) nooit met
    # terugwerkende kracht de einddatum van bestaande leden verschuift --
    # zie _migreer_club_van_20_datums hieronder voor het eenmalig vullen
    # van bestaande leden.
    ("club_van_20_leden", "startdatum", "TEXT"),
    ("club_van_20_leden", "einddatum", "TEXT"),
    ("kiosk_scherm_instellingen", "club_van_20_looptijd_maanden", "INTEGER NOT NULL DEFAULT 12"),
    # Voor namen die net wat meer aandacht verdienen op het kantine scherm
    # (zie kiosk_lid_bewerken) -- los van de sterren, die volgen automatisch
    # uit de looptijd.
    ("club_van_20_leden", "extra_groot", "INTEGER NOT NULL DEFAULT 0"),
    # Extra weergave-opties per sponsor-/mededelingslide (zie
    # _sponsor_uit_formulier in routes/kiosk.py). custom_sjabloon_id verwijst
    # naar kiosk_sjablonen_custom zodra sjabloon = 'aangepast'; bewust geen
    # FK-constraint (zie kiosk_sjabloon_verwijderen, die referenties zelf
    # opruimt vóór het verwijderen).
    ("kiosk_sponsoren", "overgang", "TEXT NOT NULL DEFAULT 'fade'"),
    ("kiosk_sponsoren", "tekst_grootte", "TEXT NOT NULL DEFAULT 'normaal'"),
    ("kiosk_sponsoren", "achtergrond_afbeelding", "TEXT"),
    ("kiosk_sponsoren", "custom_sjabloon_id", "INTEGER"),
    # Welk scherm het gedeelde /kiosk/tv-scherm nu toont (zie kiosk_tv in
    # routes/kiosk.py) -- 'prijzen' of 'dias'. Puur voor wie nog maar 1
    # fysiek scherm heeft en daarop wil kunnen wisselen met een knop i.p.v.
    # de Chromecast zelf aan te raken; de losse /kiosk/prijzen en
    # /kiosk/scherm blijven hierdoor ongewijzigd.
    ("kiosk_scherm_instellingen", "actief_tv_scherm", "TEXT NOT NULL DEFAULT 'prijzen'"),
    # Optionele override van de categorie-kop waaronder dit product op het
    # prijzenscherm valt -- handig voor een product met prijsopties (bijv.
    # een fust in categorie 'Telling') dat je liever onder een bestaande
    # verkoopcategorie toont (bijv. 'Bier'), zonder de echte categorie (die
    # telmethode/rapportage bepaalt) aan te passen. Leeg = gewoon de eigen
    # categorie, zoals voorheen. Zie _prijzen_categorieen in routes/kiosk.py.
    ("producten", "kiosk_categorie", "TEXT"),
    # Heeft geen eigen barcode (tapbier, een portie uit de keuken): staat dan niet meer in de koppelronde van de app.
    ("producten", "geen_barcode", "INTEGER NOT NULL DEFAULT 0"),
    # Aanvangstijd (Europe/Amsterdam, "UU:MM") uit de agenda-feed, voor zover
    # bekend -- een "hele dag"-event in de ICS-feed heeft geen tijd, dan
    # blijft dit NULL. Zie agenda.py (_parse_ics) en de
    # wedstrijddag-welkomstbanner in routes/kiosk.py.
    ("wedstrijden", "tijd", "TEXT"),
    # afgelast = 1: de wedstrijd gaat niet door. Een afgelaste thuiswedstrijd telt
    # nergens mee: niet in de prognose, de dia's, de welkomstmelding of de
    # kassa-herinnering. afgelast_bron zegt wie dat bepaalde: 'agenda' (de feed
    # meldt het, zie agenda.py) of 'handmatig' (iemand heeft het zelf gezet, ook
    # "toch spelen"); een handmatige keuze overschrijft de synchronisatie nooit.
    # 'weg' (2.37.2): stond meer dan twee weken vooruit niet meer in de feed, zoals
    # bij een club die uit de poule stapt. Zo'n wedstrijd staat ook niet meer als
    # afgelast in een lijst: wie de afgelaste wél laat zien, vraagt dus om
    # afgelast_bron IS NOT 'weg'.
    ("wedstrijden", "afgelast", "INTEGER NOT NULL DEFAULT 0"),
    ("wedstrijden", "afgelast_bron", "TEXT"),
    # handmatig = 1: zelf toegevoegd op de Wedstrijden-pagina, omdat de teamagenda 'm (nog) niet heeft. Zo'n wedstrijd
    # raakt de synchronisatie niet aan; zodra de agenda van hetzelfde team op die dag wel een thuiswedstrijd heeft,
    # vervangt die de handmatige (zie agenda.py).
    ("wedstrijden", "handmatig", "INTEGER NOT NULL DEFAULT 0"),
    # Waar een wedstrijd is, zoals de teamagenda het meegeeft (2.36.0): het adres bij een uitwedstrijd in je eigen agenda.
    ("wedstrijden", "locatie", "TEXT"),
    # Wat er bij een wedstrijd is aangevinkt (2.36.0, zie schema.sql). Tot dan was er één vinkje, "ik ben erbij", met de
    # tijden van een bardienst: wat er al stond, is dus een bardienst.
    ("wedstrijd_aanwezig", "bardienst", "INTEGER NOT NULL DEFAULT 1"),
    ("wedstrijd_aanwezig", "erbij", "INTEGER"),
    # Wanneer een agenda-app de eigen link het laatst ophaalde, zodat je ziet dat de koppeling werkt (2.36.0).
    ("wedstrijd_agenda_links", "opgehaald_op", "TEXT"),
    # Welke categorie-kop in welke van de 3 vaste kolommen van het
    # prijzenscherm staat, en in welke volgorde -- JSON {"1": [...namen],
    # "2": [...], "3": [...]}, versleept via de drag-and-drop-indeling op
    # kiosk_prijzen_instellingen.html. Zie _categorie_kolommen_indeling in
    # routes/kiosk.py.
    ("kiosk_prijzen_instellingen", "categorie_kolommen", "TEXT NOT NULL DEFAULT '{}'"),
    # Eén door de beheerder gekozen product dat groot en omlijnd uitgelicht
    # wordt op het prijzenscherm (bijv. "Snack van de week"), los van zijn
    # eigen categorie -- NULL = uitgeschakeld. Zie _uitgelicht_product in
    # routes/kiosk.py.
    ("kiosk_prijzen_instellingen", "uitgelicht_product_id", "INTEGER"),
    ("kiosk_prijzen_instellingen", "uitgelicht_titel", "TEXT NOT NULL DEFAULT 'Snack van de week'"),
    # Tijdelijk blokkeren van een account (inloggen geweigerd) zonder het te
    # verwijderen -- i.t.t. verwijderen kan dit altijd, ook als het account
    # nog in boekingen/tellingen/kassa- of kluisgeschiedenis staat. Zie
    # account_actief_wisselen in routes/accounts.py en de check in
    # vereis_login (app.py).
    ("gebruikers", "actief", "INTEGER NOT NULL DEFAULT 1"),
    # 6-cijferige code (gehasht, net als wachtwoord_hash) waarmee iemand
    # zichzelf kan aanmelden op de kiosk-tablet/tv-app (die los van deze
    # website wordt gebouwd) -- geen gebruikersnaam nodig, alleen de code.
    # NULL = nog niet ingesteld; iedereen moet 'm bij de eerste keer
    # inloggen kiezen, zie tablet_code_instellen in routes/auth.py.
    ("gebruikers", "tablet_code_hash", "TEXT"),
    # Oplopende teller: elke keer opgehoogd als iemand (vanuit de
    # kiosk-tablet-app) de wedstrijddag-welkomstmelding wil TESTEN op het
    # prijzenscherm, los van of er nu echt een thuiswedstrijd is. Het
    # scherm herkent een nieuwe waarde via zijn gewone 10s-versiepoll (zie
    # kiosk_prijzen_scherm.html) en toont de melding dan 1x, ongeacht het
    # tijdvak. Zie kiosk_wedstrijddag_welkom_testen in routes/kiosk.py.
    ("kiosk_prijzen_instellingen", "wedstrijddag_test_teller", "INTEGER NOT NULL DEFAULT 0"),
    # Weergaveduur (seconden) van het "komende thuiswedstrijden"-blok op het
    # kantine scherm -- was hardcoded op 10s, maar bij meerdere komende
    # wedstrijden is dat soms te kort om te lezen. Zie _bouw_slides in
    # routes/kiosk.py.
    ("kiosk_scherm_instellingen", "wedstrijden_duur_seconden", "INTEGER NOT NULL DEFAULT 10"),
    # Standen-dia's (zie kiosk_stand_teams hierboven in schema.sql) -- zelfde
    # aan/uit + volgorde + duur-opzet als de andere blokken hierboven.
    ("kiosk_scherm_instellingen", "toon_standen", "INTEGER NOT NULL DEFAULT 1"),
    ("kiosk_scherm_instellingen", "standen_volgorde", "INTEGER NOT NULL DEFAULT 4"),
    ("kiosk_scherm_instellingen", "standen_duur_seconden", "INTEGER NOT NULL DEFAULT 10"),
    # Wedstrijdstatistieken per team-rij, handmatig bijgewerkt (zie
    # kiosk_stand_volgorde_opslaan) -- Gespeeld/Punten staan er bewust niet
    # bij, die volgen rechtstreeks uit W/GL/V (3-1-0-systeem). club is de
    # sleutel naar kiosk_club_logos (zie club_van_team_naam in helpers.py);
    # NULL voor rijen van voor deze migratie, zie _migreer_stand_club_backfill.
    ("kiosk_stand_teams", "club", "TEXT"),
    ("kiosk_stand_teams", "gewonnen", "INTEGER NOT NULL DEFAULT 0"),
    ("kiosk_stand_teams", "gelijk", "INTEGER NOT NULL DEFAULT 0"),
    ("kiosk_stand_teams", "verloren", "INTEGER NOT NULL DEFAULT 0"),
    # Een stand plakken (2.30.0, zie standen_plakken.py): punten in mindering, de naam waaronder het team op voetbal.nl staat
    # (de naam op de tv mag korter zijn) en wanneer een poule voor het laatst is bijgewerkt.
    ("kiosk_stand_teams", "mindering", "INTEGER NOT NULL DEFAULT 0"),
    ("kiosk_stand_teams", "bron_naam", "TEXT"),
    ("kiosk_stand_poules", "bijgewerkt_op", "TEXT"),
    # Man of the Match-dia (zie kiosk_motm hierboven in schema.sql) -- zelfde
    # aan/uit + volgorde + duur-opzet als de andere blokken hierboven.
    ("kiosk_scherm_instellingen", "toon_motm", "INTEGER NOT NULL DEFAULT 1"),
    ("kiosk_scherm_instellingen", "motm_volgorde", "INTEGER NOT NULL DEFAULT 5"),
    ("kiosk_scherm_instellingen", "motm_duur_seconden", "INTEGER NOT NULL DEFAULT 10"),
    ("kiosk_scherm_instellingen", "motm_titel", "TEXT NOT NULL DEFAULT 'Man of de match van vorig weekend!'"),
    # Uitslag van de wedstrijd (bijv. "3-1"), los van de gekozen speler -- een
    # team toont nu op de dia zodra minstens 1 van de 2 is ingevuld (zie
    # _bouw_slides), dus een uitslag zonder gekozen speler is ook zichtbaar.
    ("kiosk_motm", "uitslag", "TEXT"),
    # Naam van de tegenstander (bijv. "Gruno 6") -- in de stijl van
    # voetbal.nl's wedstrijdpagina toont de dia hiermee ook het logo van de
    # tegenstander, via hetzelfde logo-register als de standen-dia's
    # (club_van_team_naam + kiosk_club_logos in routes/kiosk.py). Het eigen
    # team toont altijd het eigen clublogo (static/logo.png).
    ("kiosk_motm", "tegenstander", "TEXT"),
    # Of het eigen team gewonnen, gelijkgespeeld of verloren heeft ('gewonnen',
    # 'gelijk', 'verloren'). Met een gekozen resultaat zet de dia de uitslag zelf
    # in de juiste volgorde (eigen team links), ongeacht in welke volgorde je de
    # cijfers invoert, bijvoorbeeld zoals voetbal.nl ze noemt (thuisploeg eerst).
    ("kiosk_motm", "resultaat", "TEXT"),
    # Club van 20-module (zie club_van_20.py en routes/club_van_20.py): de
    # weergave op het kantine scherm en de publieke pagina. zichtbaar_seizoenen
    # = hoeveel seizoenen terug een betaling nog "telt" voor het scherm (1 =
    # alleen dit seizoen, 2 = dit of vorig seizoen, 0 = elk actief lid).
    ("kiosk_scherm_instellingen", "club_van_20_kolommen", "INTEGER NOT NULL DEFAULT 4"),
    ("kiosk_scherm_instellingen", "club_van_20_duur_seconden", "INTEGER NOT NULL DEFAULT 12"),
    ("kiosk_scherm_instellingen", "club_van_20_zichtbaar_seizoenen", "INTEGER NOT NULL DEFAULT 2"),
    ("kiosk_scherm_instellingen", "club_van_20_markeer_onbetaald", "INTEGER NOT NULL DEFAULT 0"),
    # Tijdelijke herinnering: t/m onbetaald_tot ("2026-10-18") staan ook leden
    # die dit seizoen nog niet betaald hebben lichtrood op het scherm, uit de
    # laatste onbetaald_seizoenen seizoenen (0 = elk actief lid). Daarna valt
    # het scherm vanzelf terug op zichtbaar_seizoenen. Zie onbetaald_actie().
    ("kiosk_scherm_instellingen", "club_van_20_onbetaald_tot", "TEXT"),
    ("kiosk_scherm_instellingen", "club_van_20_onbetaald_seizoenen", "INTEGER NOT NULL DEFAULT 3"),
    ("kiosk_scherm_instellingen", "club_van_20_lege_vakjes", "INTEGER NOT NULL DEFAULT 1"),
    # Standaard houden de bordjes op elke dia dezelfde grootte (die van een
    # volle dia), ook op een laatste dia met maar een paar namen. Aan = die
    # laatste dia vullen met minder, maar grotere bordjes (zie bouw_slides).
    ("kiosk_scherm_instellingen", "club_van_20_laatste_dia_vullen", "INTEGER NOT NULL DEFAULT 0"),
    # Hoeveel betaalde seizoenen een ster opleveren (3 = elke 3 seizoenen lid
    # 1 ster, zie sterren_voor in club_van_20.py). 1 = een ster per seizoen.
    ("kiosk_scherm_instellingen", "club_van_20_seizoenen_per_ster", "INTEGER NOT NULL DEFAULT 3"),
    # Vanaf hoeveel sterren een bordje glanzend metaalgoud is (met een lichtstreep
    # die af en toe over het bordje glijdt). Daaronder gewoon wit.
    ("kiosk_scherm_instellingen", "club_van_20_glans_vanaf_sterren", "INTEGER NOT NULL DEFAULT 2"),
    # Aankondiging met aftelklok bovenaan de publieke Club van 20-pagina (waar
    # de QR-code van de wervingsdia heen wijst), bijv. "Vanaf woensdag kun
    # je verlengen!". aftellen_tot is een lokale Amsterdamse tijd
    # ("2026-10-05T00:00"); na dat moment verschijnt na_tekst, of verdwijnt
    # de aankondiging als die leeg is. Zie aankondiging() in club_van_20.py.
    ("kiosk_scherm_instellingen", "club_van_20_aankondiging_tekst", "TEXT"),
    ("kiosk_scherm_instellingen", "club_van_20_aankondiging_aftellen_tot", "TEXT"),
    ("kiosk_scherm_instellingen", "club_van_20_aankondiging_na_tekst", "TEXT"),
    # De aftelklok van de aankondiging hierboven ook op de wervingsdia van
    # het kantine scherm tonen (zie bouw_slides in club_van_20.py).
    ("kiosk_scherm_instellingen", "club_van_20_aankondiging_op_dia", "INTEGER NOT NULL DEFAULT 1"),
    # Sponsoren met logo (kiosk_sponsorlogos): hoe ze tussen de dia's van het
    # kantine scherm en over de prijzenlijst heen komen. Zie sponsoren.py.
    ("kiosk_scherm_instellingen", "sponsors_kop", "TEXT NOT NULL DEFAULT 'Mede mogelijk gemaakt door'"),
    ("kiosk_scherm_instellingen", "sponsors_kop_meervoud", "TEXT NOT NULL DEFAULT ''"),
    ("kiosk_scherm_instellingen", "club_van_20_aanmelden_aan", "INTEGER NOT NULL DEFAULT 1"),
    # Video op een dia (sjabloon 'video_volledig'): bestandsnaam in static/kiosk_videos, de lengte in seconden
    # (als die te lezen was), of de dia zo lang blijft staan als de video duurt, en of het geluid aan staat.
    # Hoe vaak een dia per ronde van de diashow in beeld komt (gelijkmatig verspreid).
    ("kiosk_sponsoren", "herhalingen", "INTEGER NOT NULL DEFAULT 1"),
    ("kiosk_sponsoren", "video", "TEXT"),
    ("kiosk_sponsoren", "video_duur", "REAL"),
    ("kiosk_sponsoren", "video_hele_duur", "INTEGER NOT NULL DEFAULT 1"),
    ("kiosk_sponsoren", "video_geluid", "INTEGER NOT NULL DEFAULT 0"),
    # Melding op alle schermen bij een nieuw lid of verlenging, en hoe lang elke melding in beeld blijft (seconden).
    ("kiosk_scherm_instellingen", "club_van_20_toon_welkom", "INTEGER NOT NULL DEFAULT 1"),
    ("kiosk_scherm_instellingen", "club_van_20_welkom_duur", "INTEGER NOT NULL DEFAULT 12"),
    # Naambordjes (de ledenlijst) op de publieke pagina; uit = alleen aantallen, doel en teamstand.
    ("kiosk_scherm_instellingen", "club_van_20_publiek_namen", "INTEGER NOT NULL DEFAULT 1"),
    ("kiosk_scherm_instellingen", "club_van_20_voorbeeldcode", "TEXT"),
    ("club_van_20_aanmeldingen", "verlengt_lid_id", "INTEGER REFERENCES club_van_20_leden(id) ON DELETE SET NULL"),
    ("kiosk_scherm_instellingen", "club_van_20_bordje_max_tekens", "INTEGER NOT NULL DEFAULT 24"),
    ("kiosk_scherm_instellingen", "sponsors_toon_groepsnaam", "INTEGER NOT NULL DEFAULT 0"),
    ("kiosk_scherm_instellingen", "sponsors_achtergrond", "TEXT"),
    ("kiosk_scherm_instellingen", "sponsors_logos_per_dia", "INTEGER NOT NULL DEFAULT 4"),
    ("kiosk_scherm_instellingen", "sponsors_toon_dias", "INTEGER NOT NULL DEFAULT 1"),
    ("kiosk_scherm_instellingen", "sponsors_elke_dias", "INTEGER NOT NULL DEFAULT 2"),
    ("kiosk_scherm_instellingen", "sponsors_duur_seconden", "INTEGER NOT NULL DEFAULT 8"),
    ("kiosk_scherm_instellingen", "sponsors_toon_prijzen", "INTEGER NOT NULL DEFAULT 1"),
    ("kiosk_scherm_instellingen", "sponsors_prijzen_interval", "INTEGER NOT NULL DEFAULT 60"),
    ("kiosk_scherm_instellingen", "sponsors_prijzen_duur", "INTEGER NOT NULL DEFAULT 8"),
    # Wanneer een lid gearchiveerd is (status 'inactief': niet meer op het
    # scherm, betaalhistorie blijft bewaard), zie club_van_20_lid_archiveren.
    ("club_van_20_leden", "gearchiveerd_op", "TEXT"),
    ("kiosk_scherm_instellingen", "club_van_20_bedrag", "REAL NOT NULL DEFAULT 20"),
    ("kiosk_scherm_instellingen", "club_van_20_achtergrond", "TEXT"),
    ("kiosk_scherm_instellingen", "club_van_20_toon_teller", "INTEGER NOT NULL DEFAULT 1"),
    ("kiosk_scherm_instellingen", "club_van_20_toon_teams", "INTEGER NOT NULL DEFAULT 1"),
    ("kiosk_scherm_instellingen", "club_van_20_toon_nieuw", "INTEGER NOT NULL DEFAULT 1"),
    ("kiosk_scherm_instellingen", "club_van_20_toon_werving", "INTEGER NOT NULL DEFAULT 1"),
    # "Leden? Steun de club!": dia met de leden die dit seizoen nog niet betaald hebben maar eerder wel.
    ("kiosk_scherm_instellingen", "club_van_20_toon_onbetaald", "INTEGER NOT NULL DEFAULT 1"),
    ("kiosk_scherm_instellingen", "club_van_20_onbetaald_per_slide", "INTEGER NOT NULL DEFAULT 24"),
    # Wie op die dia telt als "nog niet betaald": betaald in een van de laatste N seizoenen (0 = ooit), los van wie
    # er op de naammuur staat. Zo blijft de dia ook als de muur alleen de betaalde leden toont.
    ("kiosk_scherm_instellingen", "club_van_20_steun_seizoenen", "INTEGER NOT NULL DEFAULT 3"),
    # Kleine teksten onder de "Steun de club!"-dia, elke regel een eigen tekst (max. 3); leeg = geen tekst.
    (
        "kiosk_scherm_instellingen",
        "club_van_20_onbetaald_tekst",
        "TEXT NOT NULL DEFAULT 'Wel drinken bestellen maar niet die 20 euro betalen?\n"
        "Elke week de kantine tot de laatste cent leeg kopen, maar de club van 20 is te veel?\n"
        "Scan de QR of regel de betaling bij de bar'",
    ),
    (
        "kiosk_scherm_instellingen",
        "club_van_20_werving_tekst",
        "TEXT NOT NULL DEFAULT 'Vraag naar de mogelijkheden bij de bar'",
    ),
    ("kiosk_scherm_instellingen", "club_van_20_betaallink", "TEXT"),
    (
        "kiosk_scherm_instellingen",
        "club_van_20_verzoek_tekst",
        "TEXT NOT NULL DEFAULT 'Hoi {voornaam}! Het nieuwe seizoen ({seizoen}) van de Club van 20 is begonnen. "
        "Doe je weer mee voor €{bedrag}? Dan komt \"{naambordje}\" weer op het scherm in de kantine. {betaallink}'",
    ),
    # Welke looplijst dit is (1.58.0): breek je hem op het ene toestel af (of begin je opnieuw), dan merkt een ander
    # toestel of de handterminal-app dat aan een ander of ontbrekend loop_id (zie routes/tellen/looplijst_opslag.py).
    ("loop_voortgang", "loop_id", "TEXT"),
    # Bij welk product iemand is met de looplijst (2.33.0): met een looproute verschilt de volgorde per plek, en de route
    # kan tussendoor veranderen. indx blijft de plaats in de lijst, voor als het product er niet meer in staat.
    ("loop_voortgang", "product_id", "INTEGER"),
    # Een foto bij een mededeling op het prikbord (2.33.0): de bestandsnaam, zie prikbord_fotos.py.
    ("mededelingen", "afbeelding", "TEXT"),
    # Een begintelling van de keuken (1.64.0) zet alleen de voorraad goed: het verschil is geen verkoop (zie
    # keukenbeheer.verwerk_keuken_telling).
    ("keuken_tellingen", "begintelling", "INTEGER NOT NULL DEFAULT 0"),
    # Manco opgevolgd (1.67.0): het product staat weer op een bestelling, of het hoefde niet meer (zie manco.py).
    ("bestelregels", "manco_afgehandeld", "INTEGER NOT NULL DEFAULT 0"),
    # De prijs van een scan aangepast naar wat er op de factuur staat (1.67.0): bij het afronden wordt dat de
    # inkoopprijs van het artikel (zie facturen.afronden).
    ("inboekronde_regels", "prijs_aangepast", "INTEGER NOT NULL DEFAULT 0"),
    # Zelf gekozen aantal colli om te bestellen (1.69.0), zie bestelvoorstel.zet_bestelaantal.
    ("bestel_bijstellingen", "eenheden", "INTEGER"),
    # Een bestelling per leverancier (1.70.0), zie bestellen.maak_bestellingen.
    ("bestellingen", "leverancier_id", "INTEGER REFERENCES leveranciers(id) ON DELETE SET NULL"),
    # Gecontroleerd op de bestellijst in de app (1.73.0), zie bestelvoorstel.zet_bestelaantal.
    ("bestel_bijstellingen", "gecontroleerd", "INTEGER NOT NULL DEFAULT 0"),
    # Een thema over alle kantine-tv-schermen (1.74.0, bijvoorbeeld Halloween), zie routes/kiosk/gedeeld.py.
    ("kiosk_scherm_instellingen", "thema", "TEXT"),
    # De stijl van de kantine-tv (2.13.0): leeg is de gewone, "club" de clubstijl (static/kiosk_clubstijl.css).
    ("kiosk_scherm_instellingen", "stijl", "TEXT"),
    # Welke getallen van Seizoen in cijfers NIET op de tv staan (2.14.0), zie seizoen_in_cijfers.ONDERDELEN.
    ("kiosk_scherm_instellingen", "seizoen_verborgen", "TEXT"),
    # Mappen en momenten voor de dia's (1.76.0), zie kiosk_momenten.py: de map van een dia, zijn tijdslot, hoe lang hij
    # dan alle tv's overneemt (de schijnwerper), het effect over de afbeelding, de balk op het prijzenscherm en het
    # label van een griezeldia. Op het scherm: een schijnwerper die met de hand is gestart of gestopt.
    ("kiosk_sponsoren", "map_id", "INTEGER"),
    ("kiosk_sponsoren", "moment", "TEXT"),
    ("kiosk_sponsoren", "moment_tot", "TEXT"),
    ("kiosk_sponsoren", "schijnwerper_minuten", "INTEGER NOT NULL DEFAULT 5"),
    ("kiosk_sponsoren", "effect", "TEXT"),
    ("kiosk_sponsoren", "effect_opties", "TEXT"),
    ("kiosk_sponsoren", "balk_tekst", "TEXT"),
    ("kiosk_sponsoren", "label", "TEXT"),
    ("kiosk_scherm_instellingen", "schijnwerper_dia_id", "INTEGER"),
    ("kiosk_scherm_instellingen", "schijnwerper_tot", "TEXT"),
    ("kiosk_scherm_instellingen", "schijnwerper_stop_id", "INTEGER"),
    ("kiosk_scherm_instellingen", "schijnwerper_stop_tot", "TEXT"),
    # 's Avonds (1.80.0), zie _overdag in routes/kiosk/dia_gegevens.py: vanaf deze tijd ('16:00') draaien alleen nog
    # de dia's en de onderdelen die ook 's avonds mogen. Zonder tijd draait alles de hele dag, zoals voorheen.
    ("kiosk_scherm_instellingen", "avond_vanaf", "TEXT"),
    ("kiosk_scherm_instellingen", "avond_club_van_20", "INTEGER NOT NULL DEFAULT 1"),
    ("kiosk_scherm_instellingen", "avond_wedstrijden", "INTEGER NOT NULL DEFAULT 1"),
    ("kiosk_scherm_instellingen", "avond_standen", "INTEGER NOT NULL DEFAULT 1"),
    ("kiosk_scherm_instellingen", "avond_motm", "INTEGER NOT NULL DEFAULT 1"),
    ("kiosk_scherm_instellingen", "avond_sponsorlogos", "INTEGER NOT NULL DEFAULT 1"),
    # Een webpagina als dia (1.81.0), zoals de tussenstand van Shout-out!: het adres (zie KIOSK_WEBPAGINA_SITES).
    ("kiosk_sponsoren", "webpagina_url", "TEXT"),
    # Seizoen in cijfers op de tv (2.6.0, zie seizoen_in_cijfers.py). Staat eerst uit: bekijk de pagina bij
    # Rapporten, en zet hem dan aan bij Kantine-tv > Diashow. 's Avonds niet, net als de meeste onderdelen.
    ("kiosk_scherm_instellingen", "toon_seizoen", "INTEGER NOT NULL DEFAULT 0"),
    ("kiosk_scherm_instellingen", "seizoen_volgorde", "INTEGER NOT NULL DEFAULT 6"),
    ("kiosk_scherm_instellingen", "seizoen_duur_seconden", "INTEGER NOT NULL DEFAULT 15"),
    ("kiosk_scherm_instellingen", "avond_seizoen", "INTEGER NOT NULL DEFAULT 0"),
    # Een dag die met de hand dicht is gezet, op de agenda of bij het nalopen vóór het tellen (2.31.0): er is die dag echt
    # niets verkocht, dus ook een evenement maakt hem niet open (zie voorspelling.basis.lees_kalender). Een gewone
    # uitzondering 'dicht', zoals de winterstop, laat een evenement wel meetellen.
    ("verkoop_uitzonderingen", "bevestigd", "INTEGER NOT NULL DEFAULT 0"),
    # Wanneer de dagen sinds de laatste telling voor het laatst zijn nagelopen (zie activiteiten.moet_nalopen).
    ("instellingen", "dagen_nagelopen_op", "TEXT"),
    # De affiches van de feesten die eraan komen, als onderdeel van de diashow (2.35.0). Staat meteen aan: er komt pas iets
    # op de tv als je bij een feest het vinkje zet.
    ("kiosk_scherm_instellingen", "toon_feesten", "INTEGER NOT NULL DEFAULT 1"),
    ("kiosk_scherm_instellingen", "feesten_volgorde", "INTEGER NOT NULL DEFAULT 7"),
    ("kiosk_scherm_instellingen", "feesten_duur_seconden", "INTEGER NOT NULL DEFAULT 12"),
    ("kiosk_scherm_instellingen", "avond_feesten", "INTEGER NOT NULL DEFAULT 1"),
]


def _migreer_kolommen(db):
    for tabel, kolom, definitie in KOLOM_MIGRATIES:
        bestaande = {row["name"] for row in db.execute(f"PRAGMA table_info({tabel})")}
        if kolom not in bestaande:
            db.execute(f"ALTER TABLE {tabel} ADD COLUMN {kolom} {definitie}")


def _migreer_telling_verkoopprijs(db):
    """telling_regels.verkoopprijs bestaat pas sinds de prijs-per-telling
    functie. Dit is bewust GEEN gewone kolom-migratie: die zou de kolom
    steeds op 0 laten staan voor bestaande tellingen, waardoor oude
    omzetcijfers ineens op nul zouden komen. In plaats daarvan vullen we 'm,
    precies op het moment dat de kolom voor het eerst wordt aangemaakt,
    eenmalig met de dan geldende (huidige) verkoopprijs -- zodat bestaande
    rapportages ongewijzigd blijven. Bestaat de kolom al, dan raken we niets
    meer aan: nieuwe tellingen zetten hun eigen prijs vast bij verwerking,
    en die mag nooit meer worden overschreven."""
    bestaande = {row["name"] for row in db.execute("PRAGMA table_info(telling_regels)")}
    if "verkoopprijs" in bestaande:
        return
    db.execute("ALTER TABLE telling_regels ADD COLUMN verkoopprijs REAL NOT NULL DEFAULT 0")
    db.execute(
        """UPDATE telling_regels
           SET verkoopprijs = (
               SELECT verkoopprijs FROM producten WHERE producten.id = telling_regels.product_id
           )"""
    )


def _migreer_categorieen(db):
    """De categorieen-tabel is nieuw: als hij leeg is (nieuwe kolom op een
    bestaande database, of een gloednieuwe installatie), vullen we 'm met de
    categorieen die al in gebruik zijn bij bestaande producten, zodat er
    niets verandert aan wat er al stond. Bij een lege producten-tabel (verse
    installatie, vlak voordat SEED_PRODUCTEN is ingeladen) vallen we terug
    op de categorieen uit SEED_PRODUCTEN zelf, zodat de volgorde waarin
    init_db() dingen inlaadt er niet toe doet."""
    aantal = db.execute("SELECT COUNT(*) AS n FROM categorieen").fetchone()["n"]
    if aantal > 0:
        return
    bestaande = db.execute(
        "SELECT DISTINCT categorie FROM producten WHERE categorie IS NOT NULL AND categorie != ''"
    ).fetchall()
    namen = [row["categorie"] for row in bestaande]
    if not namen:
        namen = sorted({rij[2] for rij in SEED_PRODUCTEN})
    for naam in namen:
        db.execute("INSERT OR IGNORE INTO categorieen (naam) VALUES (?)", (naam,))


def _migreer_keuken_categorie(db):
    """Keuken is een eigen navigatie-onderdeel geworden (voorraad +
    instellingen), dus die categorie moet altijd bestaan -- anders is
    'm/producten/nieuw?categorie=Keuken' vanuit /keuken kapot voor een
    verse installatie. Idempotent (OR IGNORE), dus dit doet niets meer
    zodra de categorie er eenmaal staat."""
    db.execute("INSERT OR IGNORE INTO categorieen (naam, verkoopprijs_verplicht) VALUES ('Keuken', 1)")
    db.execute("INSERT OR IGNORE INTO subcategorieen (categorie, naam) VALUES ('Keuken', 'Frituursnacks')")
    db.execute("INSERT OR IGNORE INTO subcategorieen (categorie, naam) VALUES ('Keuken', 'Gehaktballen')")


def _migreer_kassa_afgesloten(db):
    """De kolom afgesloten is nieuw: kassa-tellingen werden voorheen meteen
    definitief verwerkt (direct verrekend in instellingen.kassa_stand).
    Bij het toevoegen van deze kolom markeren we alle op dat moment
    bestaande tellingen daarom in één keer als afgesloten, zodat hun invloed
    op de kassa-stand niet per ongeluk dubbel telt (of verdwijnt) doordat ze
    er ineens als 'nog open' uitzien. Tellingen die hierna worden
    aangemaakt starten gewoon standaard op open (0)."""
    bestaande = {row["name"] for row in db.execute("PRAGMA table_info(kassa_tellingen)")}
    if "afgesloten" in bestaande:
        return
    db.execute("ALTER TABLE kassa_tellingen ADD COLUMN afgesloten INTEGER NOT NULL DEFAULT 0")
    db.execute("UPDATE kassa_tellingen SET afgesloten = 1")


def _migreer_kluis_kassalade(db):
    """instellingen.kassa_stand wordt hernoemd naar kassalade_stand nu de
    kluis een eigen, gescheiden stand krijgt -- kassa_stand was tot nu toe de
    enige pot en die naam dekt de lading niet meer zodra er twee zijn.
    RENAME COLUMN behoudt de bestaande waarde vanzelf (in tegenstelling tot
    een gewone kolom-migratie via KOLOM_MIGRATIES, die 'm terug op de
    default 0 zou zetten). Moet daarom vóór _migreer_kolommen draaien: die
    zou anders zelf al een lege kassalade_stand-kolom aanmaken voordat deze
    functie de kans krijgt om 'm van de oude kolom te voorzien."""
    bestaande = {row["name"] for row in db.execute("PRAGMA table_info(instellingen)")}
    if "kassa_stand" in bestaande and "kassalade_stand" not in bestaande:
        db.execute("ALTER TABLE instellingen RENAME COLUMN kassa_stand TO kassalade_stand")


def _migreer_stemmen_meerdere_keuzes(db):
    """De UNIQUE-constraint op stemmen stond oorspronkelijk op
    (stemvraag_id, kiezer_sleutel): goed voor precies 1 keuze per stemmer.
    Met stemvragen.aantal_keuzes kan een stemmer nu meerdere opties
    tegelijk aanvinken, dus moet stemoptie_id in de constraint mee -- anders
    blokkeert de 2e keuze van dezelfde stemmer zichzelf. SQLite kent geen
    ALTER TABLE voor constraints, dus de tabel wordt eenmalig herbouwd."""
    ddl = db.execute(
        "SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'stemmen'"
    ).fetchone()
    if ddl is None or "kiezer_sleutel, stemoptie_id" in ddl["sql"]:
        return
    db.execute("ALTER TABLE stemmen RENAME TO stemmen_oud")
    db.execute(
        """CREATE TABLE stemmen (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            stemvraag_id INTEGER NOT NULL REFERENCES stemvragen(id) ON DELETE CASCADE,
            stemoptie_id INTEGER NOT NULL REFERENCES stemopties(id) ON DELETE CASCADE,
            kiezer_sleutel TEXT NOT NULL,
            naam TEXT,
            opmerking TEXT,
            afgekeurd INTEGER NOT NULL DEFAULT 0,
            datum TEXT NOT NULL,
            UNIQUE(stemvraag_id, kiezer_sleutel, stemoptie_id)
        )"""
    )
    db.execute(
        """INSERT INTO stemmen
               (id, stemvraag_id, stemoptie_id, kiezer_sleutel, naam, opmerking, afgekeurd, datum)
           SELECT id, stemvraag_id, stemoptie_id, kiezer_sleutel, naam, opmerking, afgekeurd, datum
           FROM stemmen_oud"""
    )
    db.execute("DROP TABLE stemmen_oud")
    db.execute("CREATE INDEX IF NOT EXISTS idx_stemmen_vraag ON stemmen(stemvraag_id)")


def _migreer_bieren_backfill(db):
    """De bieren-bibliotheek is nieuw: vul 'm eenmalig met de stemopties die
    al een foto hadden (uit stemmingen die al bestonden voordat deze
    bibliotheek er was), zodat dat werk niet verloren gaat."""
    aantal = db.execute("SELECT COUNT(*) AS n FROM bieren").fetchone()["n"]
    if aantal > 0:
        return
    regels = db.execute(
        """SELECT tekst, afbeelding FROM stemopties
           WHERE afbeelding IS NOT NULL AND afbeelding != ''
           ORDER BY id"""
    ).fetchall()
    for regel in regels:
        db.execute(
            "INSERT OR IGNORE INTO bieren (naam, afbeelding, aangemaakt_op) VALUES (?, ?, ?)",
            (regel["tekst"], regel["afbeelding"], datetime.now().strftime("%Y-%m-%d %H:%M")),
        )


def _migreer_stand_club_backfill(db):
    """club is nieuw op kiosk_stand_teams (voor de koppeling met het
    logo-register kiosk_club_logos) -- vul 'm eenmalig in voor rijen die er
    al stonden voordat dat veld bestond. Nieuwe rijen krijgen 'm al meteen
    bij het toevoegen (zie kiosk_stand_team_nieuw), dus die komen hier nooit
    doorheen."""
    for regel in db.execute("SELECT id, naam FROM kiosk_stand_teams WHERE club IS NULL").fetchall():
        db.execute(
            "UPDATE kiosk_stand_teams SET club = ? WHERE id = ?",
            (club_van_team_naam(regel["naam"]), regel["id"]),
        )


def _migreer_stand_poules_backfill(db):
    """kiosk_stand_poules is nieuw: poules waren hiervoor een hardcoded lijst
    van precies 3 (za2/za3/o23, zie STAND_POULES in routes/kiosk.py) --
    zolang de tabel nog leeg is (dus alleen de allereerste keer na deze
    migratie) worden die 3 er eenmalig in gezet. sleutel blijft gelijk aan
    de oude poule-waarden op kiosk_stand_teams, dus bestaande teams/rijen
    hoeven zelf niet aangepast te worden."""
    if db.execute("SELECT COUNT(*) AS n FROM kiosk_stand_poules").fetchone()["n"]:
        return
    for i, (sleutel, titel) in enumerate([("za2", "ZA 2"), ("za3", "ZA 3"), ("o23", "O23")]):
        db.execute(
            "INSERT INTO kiosk_stand_poules (sleutel, titel, volgorde) VALUES (?, ?, ?)",
            (sleutel, titel, i),
        )


def _migreer_club_van_20_datums(db):
    """startdatum/einddatum zijn nieuw: vul ze eenmalig voor bestaande leden
    (van vóór deze functie) met hun aanmaakdatum als startdatum en de op
    dat moment ingestelde standaard-looptijd, zodat ze niet met een lege
    looptijd in de lijst komen te staan. Nieuwe leden krijgen hun datums al
    meteen bij aanmaken (zie kiosk_lid_nieuw), dus die komen hier nooit
    doorheen."""
    te_vullen = db.execute(
        "SELECT id, aangemaakt_op FROM club_van_20_leden WHERE startdatum IS NULL"
    ).fetchall()
    if not te_vullen:
        return
    looptijd_rij = db.execute(
        "SELECT club_van_20_looptijd_maanden FROM kiosk_scherm_instellingen WHERE id = 1"
    ).fetchone()
    maanden = looptijd_rij["club_van_20_looptijd_maanden"] if looptijd_rij else 12
    for lid in te_vullen:
        start = lid["aangemaakt_op"][:10] if lid["aangemaakt_op"] else date.today().isoformat()
        db.execute(
            "UPDATE club_van_20_leden SET startdatum = ?, einddatum = ? WHERE id = ?",
            (start, voeg_maanden_toe(start, maanden), lid["id"]),
        )


def _migreer_club_van_20_administratie(db):
    """De Club van 20 kreeg een echte administratie: per lid voornaam/
    achternaam/team los van het naambordje (club_van_20_leden.naam), en de
    betalingen per seizoen in club_van_20_bijdragen i.p.v. 1 status + start/
    einddatum. Bewust GEEN gewone kolom-migratie: precies op het moment dat
    de nieuwe kolommen voor het eerst worden aangemaakt, zetten we eenmalig
    de oude gegevens om -- een 'actief' lid krijgt een betaalde bijdrage in
    het seizoen van zijn startdatum, een 'niet betaald'-lid een openstaand
    verzoek ('gevraagd') voor het huidige seizoen en weer status 'actief'
    (niet betaald is nu een eigenschap van het seizoen, niet van het lid).
    Draait daarna nooit meer, ook niet als iemand alle bijdragen wist."""
    from club_van_20 import seizoen_van_datum, huidig_seizoen

    bestaande = {row["name"] for row in db.execute("PRAGMA table_info(club_van_20_leden)")}
    if "voornaam" in bestaande:
        return
    for kolom, definitie in [
        ("voornaam", "TEXT"),
        ("achternaam", "TEXT"),
        ("team", "TEXT"),
        ("telefoon", "TEXT"),
        ("email", "TEXT"),
        ("notitie", "TEXT"),
        ("eerdere_seizoenen", "INTEGER NOT NULL DEFAULT 0"),
    ]:
        db.execute(f"ALTER TABLE club_van_20_leden ADD COLUMN {kolom} {definitie}")
    nu = datetime.now().strftime("%Y-%m-%d %H:%M")
    for lid in db.execute("SELECT * FROM club_van_20_leden").fetchall():
        if lid["status"] == "actief":
            seizoen = seizoen_van_datum(lid["startdatum"] or (lid["aangemaakt_op"] or "")[:10] or None)
            db.execute(
                """INSERT OR IGNORE INTO club_van_20_bijdragen
                   (lid_id, seizoen, status, bedrag, betaald_op, bijgewerkt_door, bijgewerkt_op)
                   VALUES (?, ?, 'betaald', 20, ?, 'omzetting', ?)""",
                (lid["id"], seizoen, lid["startdatum"], nu),
            )
        elif lid["status"] == "niet_betaald":
            db.execute(
                """INSERT OR IGNORE INTO club_van_20_bijdragen
                   (lid_id, seizoen, status, bedrag, bijgewerkt_door, bijgewerkt_op)
                   VALUES (?, ?, 'gevraagd', 0, 'omzetting', ?)""",
                (lid["id"], huidig_seizoen(), nu),
            )
    db.execute("UPDATE club_van_20_leden SET status = 'actief' WHERE status = 'niet_betaald'")


def _migreer_welkom_polls_uit_statistiek(db):
    """De kiosk-schermen vragen elke 5 seconden of er een nieuw lid is te verwelkomen (/kiosk/welkom). Tot versie 1.44.2
    telde dat als paginabezoek: 9.000 regels op 1 wedstrijddag, en de gebruiksstatistiek bestond voor 64% uit dit verkeer.
    Die regels zijn geen bezoek en gaan weg (zie GEBRUIK_NIET_LOGGEN in rechten.py)."""
    db.execute("DELETE FROM paginabezoeken WHERE endpoint = 'kiosk_welkom'")


def _migreer_dia_miniaturen_uit_statistiek(db):
    """Bij Dia's laadt elke tegel een miniatuur van de dia (/kiosk/dias/<id>/miniatuur). Tot 2.28.0 telde elk plaatje
    als paginabezoek: in 30 dagen 1090 keer, een vijfde van alle bezoeken. Die regels gaan weg (GEBRUIK_NIET_LOGGEN)."""
    db.execute("DELETE FROM paginabezoeken WHERE endpoint = 'kiosk_dia_miniatuur'")


# ---------- Genummerde migraties ----------
# De stappen hierboven zijn zelfhelend en draaien bij elke start. Wat precies één keer mag gebeuren (vooral gegevens
# omzetten) staat hieronder met een nummer: de database onthoudt tot welk nummer hij is (PRAGMA user_version). Voeg
# alleen achteraan toe en verander nooit een stap die al live is gegaan.


def _m1_tapbier_in_de_omzet(db):
    """Een weggeteld fust telt voortaan als 60 glazen (33 cl) van € 2,00. Tot nu toe stond 'glazen per fust' nergens
    ingevuld, waardoor het tapbier in geen enkele omzet meetelde. Ook de eerdere tellingen krijgen die € 120 per fust,
    zodat de weekomzet, de trend en de prognose niet ineens verspringen."""
    fusten = [
        r["id"]
        for r in db.execute(
            "SELECT id FROM producten WHERE LOWER(TRIM(eenheid)) = 'fust' AND COALESCE(glazen_per_fust, 0) = 0"
        ).fetchall()
    ]
    for product_id in fusten:
        db.execute(
            """UPDATE producten
               SET glazen_per_fust = 60,
                   prijs_per_glas = CASE WHEN COALESCE(prijs_per_glas, 0) > 0 THEN prijs_per_glas ELSE 2.0 END
               WHERE id = ?""",
            (product_id,),
        )
        db.execute(
            """UPDATE telling_regels
               SET verkoopprijs = (SELECT glazen_per_fust * prijs_per_glas FROM producten WHERE id = ?)
               WHERE product_id = ? AND COALESCE(verkoopprijs, 0) = 0""",
            (product_id, product_id),
        )


def _m2_opmerking_none_leegmaken(db):
    """Het bewerkformulier van een product zette een lege opmerking in het veld als het woord 'None', en bij opslaan
    werd dat de opmerking. Die worden weer leeg."""
    db.execute("UPDATE producten SET opmerking = NULL WHERE TRIM(opmerking) IN ('None', '')")


def _m3_eigenaar_aanwijzen(db):
    """De noodstop (noodstop.py) mag alleen door de eigenaar worden bediend. Dat wordt het beheerdersaccount 'Luuk'
    (wie de site beheert), of als dat er niet is het oudste actieve beheerdersaccount. Veranderen kan daarna alleen op
    de server: python3 noodstop.py eigenaar NAAM."""
    if db.execute("SELECT 1 FROM gebruikers WHERE eigenaar = 1").fetchone():
        return
    rij = db.execute(
        """SELECT id FROM gebruikers WHERE rol = 'beheerder' AND actief = 1
           ORDER BY (naam = 'Luuk' COLLATE NOCASE) DESC, id LIMIT 1"""
    ).fetchone()
    if rij:
        db.execute("UPDATE gebruikers SET eigenaar = 1 WHERE id = ?", (rij[0],))


def _m4_codeblokkades_opheffen(db):
    """Bij de overstap naar 10 pogingen en 10 minuten (1.65.1): wie nu op slot zit (na de oude grens van 5), kan meteen
    weer inloggen met de code."""
    db.execute("DELETE FROM tablet_code_pogingen")


def _m5_oud_manco_afgehandeld(db):
    """Manco opvolgen begint bij 1.67.0: wat daarvoor al niet geleverd was, komt niet ineens terug op de bestellijst."""
    db.execute("UPDATE bestelregels SET manco_afgehandeld = 1")


def _m6_bijstelling_in_stuks_weg(db):
    """De bijstelling van de prognose in stuks (1.68.0) bestaat niet meer (1.72.0): je kiest het aantal colli. Wat er
    nog van stond, vervalt; een gekozen aantal colli blijft."""
    db.execute("DELETE FROM bestel_bijstellingen WHERE eenheden IS NULL")
    db.execute("UPDATE bestel_bijstellingen SET stuks = 0")


def _m7_bereikbaarheid_is_geen_bezoek(db):
    """De controle die elk uur kijkt of de site werkt (uptime_check.py, om 5 over) opent de inlogpagina. Tot 2.28.0
    telde dat als een mens die zelf naar de inlogpagina ging: zo'n 700 keer per 30 dagen, de helft van alle 'inlog'-
    bezoeken. Die regels worden een bezoek van een programma (soort 'bot'): zonder account, rechtstreeks naar de
    inlogpagina, in de minuut van de controle (of een van de twee herkansingen erna)."""
    db.execute(
        """UPDATE paginabezoeken SET soort = 'bot'
           WHERE endpoint = 'login' AND gebruiker_id IS NULL AND soort = 'direct'
             AND substr(datum, 15, 2) IN ('05', '06', '07')"""
    )


def _m8_wat_op_is_staat_op_de_tv_als_uitverkocht(db):
    """Sinds 2.29.0 komt een product vanzelf als uitverkocht op de tv zodra het op 0 geteld of geboekt is, en weer te koop
    zodra er weer voorraad is (helpers.producten.werk_uitverkocht_bij). Wat op dat moment al op is, wordt hier één keer
    bijgewerkt: anders staat het op de tv nog te koop tot de volgende telling. Alleen wat ooit geteld is (van de rest is 0
    niet meer dan 'nog niets ingevuld'), en net als daar niet wat per glas gaat en niets van de keuken."""
    db.execute(
        """UPDATE producten SET kiosk_uitverkocht = 1
           WHERE voorraad <= 0 AND actief = 1 AND COALESCE(niet_tellen, 0) = 0 AND categorie != 'Keuken'
             AND COALESCE(glazen_per_fust, 0) = 0
             AND id IN (SELECT product_id FROM telling_regels)"""
    )


def _m9_eenheden_in_de_vaste_schrijfwijze(db):
    """Eenheden die nog van voor de vaste lijst (productkaart.EENHEDEN, 1.45.0) zijn, of uit het snel aanpassen van de
    besteleenheid komen, staan soms anders geschreven: 'stuks' naast 'Stuks', 'krat' naast 'Krat'. Een eenheid die
    (hoofdletters en spaties niet meegeteld) in de lijst staat, krijgt de schrijfwijze van de lijst (2.31.0). Wat er
    niet in staat, blijft zoals het is: dat meldt de gegevenscontrole."""
    from productkaart import BESTELEENHEDEN, EENHEDEN

    for kolom, lijst in (("eenheid", EENHEDEN), ("besteleenheid", BESTELEENHEDEN)):
        for naam in lijst:
            db.execute(
                f"UPDATE producten SET {kolom} = ? WHERE lower(trim({kolom})) = lower(?) AND {kolom} != ?",
                (naam, naam, naam),
            )


def _m10_feesten_met_tijden_zijn_klaargezet(db):
    """Tot 2.34.0 vulde je de tijden van een evenement alleen in bij Start > Feesten, en was een evenement met een begintijd
    dus een feest waar iemand mee bezig was. Nu kan dat ook op de agenda en staat het apart (klaargezet)."""
    db.execute("UPDATE evenementen SET klaargezet = 1 WHERE begin_tijd IS NOT NULL")


GENUMMERDE_MIGRATIES = [
    (1, _m1_tapbier_in_de_omzet),
    (2, _m2_opmerking_none_leegmaken),
    (3, _m3_eigenaar_aanwijzen),
    (4, _m4_codeblokkades_opheffen),
    (5, _m5_oud_manco_afgehandeld),
    (6, _m6_bijstelling_in_stuks_weg),
    (7, _m7_bereikbaarheid_is_geen_bezoek),
    (8, _m8_wat_op_is_staat_op_de_tv_als_uitverkocht),
    (9, _m9_eenheden_in_de_vaste_schrijfwijze),
    (10, _m10_feesten_met_tijden_zijn_klaargezet),
]


def migreer_genummerd(db):
    """Voert de genummerde stappen uit die deze database nog niet heeft gehad, in één schrijftransactie: starten twee
    serverprocessen tegelijk, dan wacht de tweede en ziet daarna dat het al gebeurd is."""
    laatste = GENUMMERDE_MIGRATIES[-1][0]
    if db.execute("PRAGMA user_version").fetchone()[0] >= laatste:
        return
    db.commit()
    db.execute("BEGIN IMMEDIATE")
    try:
        huidig = db.execute("PRAGMA user_version").fetchone()[0]
        for nummer, stap in GENUMMERDE_MIGRATIES:
            if nummer > huidig:
                stap(db)
                db.execute(f"PRAGMA user_version = {int(nummer)}")
        db.commit()
    except Exception:
        db.rollback()
        raise


def _migreer_taakstatus(db):
    """De systeemstatus (taakstatus.py): de tabel met een rij per geplande taak. De tabel staat bewust daar en niet in
    schema.sql: de taken zelf (die buiten de app draaien) maken hem ook aan als hij er nog niet is."""
    taakstatus.zorg_voor_tabel(db)


def migreer_alles(db):
    """Past alle migraties toe, in de volgorde waarin ze zijn ontstaan (alle zijn
    zelfhelend: ze doen niets als het al gebeurd is)."""
    _migreer_kluis_kassalade(db)
    _migreer_kolommen(db)
    _migreer_stemmen_meerdere_keuzes(db)
    _migreer_categorieen(db)
    _migreer_keuken_categorie(db)
    _migreer_telling_verkoopprijs(db)
    _migreer_kassa_afgesloten(db)
    _migreer_bieren_backfill(db)
    _migreer_club_van_20_datums(db)
    _migreer_club_van_20_administratie(db)
    _migreer_stand_club_backfill(db)
    _migreer_stand_poules_backfill(db)
    _migreer_welkom_polls_uit_statistiek(db)
    _migreer_dia_miniaturen_uit_statistiek(db)
    _migreer_taakstatus(db)
    migreer_genummerd(db)
