// Start > Agenda (2.34.0, templates/agenda.html). Een dag aanwijzen opent hem in het paneel naast de kalender (op een telefoon
// schuift dat van onderen omhoog), een andere maand komt erbij zonder de pagina te herladen, "Voor wie" wordt bewaard zodra je
// een naam kiest, en het formulier in hetzelfde paneel zet iets op de agenda of wijzigt een evenement.
(function () {
    "use strict";
    var kalender = document.getElementById("ag-kalender");
    var paneel = document.getElementById("ag-paneel");
    var dagen = document.getElementById("ag-dagen");
    var toevoegen = document.getElementById("toevoegen");  // niet voor wie de voorraad niet doet
    var achtergrond = document.getElementById("ag-achtergrond");
    if (!kalender || !paneel || !dagen) return;
    var smal = window.matchMedia("(max-width: 1200px)");
    var rustig = window.matchMedia("(prefers-reduced-motion: reduce)");
    var DAG = /^\d{4}-\d\d-\d\d$/;

    function alle(kiezer, binnen) { return Array.prototype.slice.call((binnen || document).querySelectorAll(kiezer)); }
    function blad() { return kalender.querySelector(".ag-blad"); }
    function cel(iso) { return kalender.querySelector('.ag-cel[data-dag="' + iso + '"]'); }
    function vandaag() {
        var nu = new Date();
        return nu.getFullYear() + "-" + ("0" + (nu.getMonth() + 1)).slice(-2) + "-" + ("0" + nu.getDate()).slice(-2);
    }
    function dagErbij(iso, aantal) {
        var d = new Date(iso + "T12:00:00Z");
        d.setUTCDate(d.getUTCDate() + aantal);
        return d.toISOString().slice(0, 10);
    }

    // ---------- Het paneel ----------
    var terugNaar = null;  // waar de cursor stond toen het paneel op een telefoon omhoog schoof
    function openPaneel() {
        paneel.scrollTop = 0;
        if (!smal.matches) {
            // Vanaf de strook bovenaan of de lijst onderaan: de kalender met het paneel in beeld halen.
            var plek = paneel.getBoundingClientRect();
            if (plek.bottom < 160 || plek.top > window.innerHeight - 260) {
                kalender.scrollIntoView({ block: "start", behavior: rustig.matches ? "auto" : "smooth" });
            }
            return;
        }
        if (paneel.classList.contains("open")) return;
        terugNaar = document.activeElement;
        paneel.classList.add("open");
        achtergrond.classList.add("open");
        document.documentElement.classList.add("ag-vast");
        paneel.focus({ preventScroll: true });
    }
    function sluitPaneel() {
        if (!paneel.classList.contains("open")) return;
        paneel.classList.remove("open");
        achtergrond.classList.remove("open");
        document.documentElement.classList.remove("ag-vast");
        if (terugNaar && document.contains(terugNaar)) terugNaar.focus({ preventScroll: true });
        sluitFormulier();
    }
    document.getElementById("ag-sluit").addEventListener("click", sluitPaneel);
    achtergrond.addEventListener("click", sluitPaneel);
    document.addEventListener("keydown", function (e) {
        if (e.key !== "Escape" || document.querySelector(".modal-overlay.open")) return;
        if (paneel.classList.contains("open")) sluitPaneel();
        else if (formulierOpen()) sluitFormulier();
    });
    smal.addEventListener("change", sluitPaneel);

    // ---------- Een dag kiezen ----------
    var gekozen = blad().dataset.gekozen;

    // De gekozen dag in de kalender en in de lijsten; met Tab kom je op die ene dag, met de pijltjes op de andere.
    function markeer(iso) {
        alle(".ag-cel, .ag-rij").forEach(function (el) {
            var ditIsHem = el.dataset.dag === iso;
            el.classList.toggle("gekozen", ditIsHem);
            if (ditIsHem) el.setAttribute("aria-current", "true"); else el.removeAttribute("aria-current");
        });
        var cellen = alle(".ag-cel", kalender), hier = cel(iso) || cellen[0];
        cellen.forEach(function (c) { c.tabIndex = c === hier ? 0 : -1; });
    }

    function zetAdres() {
        var zoek = new URLSearchParams(location.search);
        zoek.delete("dag");
        if (blad().dataset.blad === vandaag().slice(0, 7)) zoek.delete("maand"); else zoek.set("maand", blad().dataset.blad);
        var tekst = zoek.toString();
        history.replaceState(null, "", location.pathname + (tekst ? "?" + tekst : "") + "#dag-" + gekozen);
    }

    // Laat een dag zien; staat hij niet op dit kalenderblad, dan komt zijn maand erbij. Met opties.open schuift het paneel op een
    // telefoon omhoog, met opties.stil blijft het adres van de pagina zoals het is.
    function toonDag(iso, opties) {
        opties = opties || {};
        var klaar = cel(iso) ? Promise.resolve(true) : laadMaand(iso.slice(0, 7));
        return klaar.then(function (gelukt) {
            var dag = document.getElementById("dag-" + iso);
            if (!gelukt || !dag) return;
            gekozen = iso;
            alle(":scope > article", dagen).forEach(function (a) { a.hidden = a !== dag; });
            if (formulierOpen()) sluitFormulier();
            markeer(iso);
            if (!opties.stil) zetAdres();
            if (opties.open) openPaneel();
        });
    }

    // ---------- Een andere maand ----------
    var laatsteVerzoek = 0;
    function laadMaand(maand) {
        var verzoek = ++laatsteVerzoek;
        var zoek = new URLSearchParams(location.search);
        zoek.delete("dag");
        zoek.set("maand", maand);
        var adres = location.pathname + "?" + zoek.toString();
        kalender.classList.add("laadt");
        return fetch(adres + "&deel=maand", { credentials: "same-origin" }).then(function (antwoord) {
            if (!antwoord.ok || antwoord.redirected) throw new Error("niet gelukt");
            return antwoord.text();
        }).then(function (html) {
            if (verzoek !== laatsteVerzoek) return false;  // er is intussen al verder gebladerd
            var stuk = document.createElement("div");
            stuk.innerHTML = html;
            var nieuw = stuk.querySelector("#ag-kalender");
            kalender.textContent = "";
            while (nieuw.firstChild) kalender.appendChild(nieuw.firstChild);
            alle("#ag-dagen > article", stuk).forEach(function (dag) {
                var oud = document.getElementById(dag.id);
                dag.hidden = oud ? oud.hidden : true;
                if (oud) oud.replaceWith(dag); else dagen.appendChild(dag);
            });
            voorbereiden();
            zetBedragen();
            kalender.classList.remove("laadt");
            return true;
        }).catch(function () {
            if (verzoek === laatsteVerzoek) location.href = adres;  // dan maar gewoon als pagina
            return false;
        });
    }

    function blader(maand, focus) {
        laadMaand(maand).then(function (gelukt) {
            if (!gelukt) return;
            var knop = focus && kalender.querySelector('[data-focus="' + focus + '"]');
            if (formulierOpen()) markeer(datumveld() ? datumveld().value : gekozen);
            else toonDag(blad().dataset.gekozen);
            if (knop) knop.focus({ preventScroll: true });
        });
    }

    kalender.addEventListener("keydown", function (e) {
        var hier = e.target.closest(".ag-cel");
        if (!hier || e.altKey || e.ctrlKey || e.metaKey) return;
        var stap = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7, PageUp: -28, PageDown: 28 }[e.key];
        if (!stap && e.key !== " ") return;
        e.preventDefault();
        if (e.key === " ") { hier.click(); return; }
        var doel = dagErbij(hier.dataset.dag, stap);
        var erheen = function () {
            var c = cel(doel);
            if (!c) return;
            alle(".ag-cel", kalender).forEach(function (x) { x.tabIndex = x === c ? 0 : -1; });
            c.focus();
        };
        if (cel(doel)) erheen(); else laadMaand(doel.slice(0, 7)).then(function (gelukt) { if (gelukt) erheen(); });
    });

    // ---------- De bedragen ----------
    // De verwachting en wat er verkocht is, komen na het laden (het voorspelmodel rekent soms enkele seconden).
    var bedragen = null;
    function euro(bedrag, decimalen) {
        return "€ " + Number(bedrag).toLocaleString("nl-NL", { minimumFractionDigits: decimalen || 0, maximumFractionDigits: decimalen || 0 });
    }
    function schrijf(el, tekst, klein) {
        el.textContent = tekst;
        if (!klein) return;
        var s = document.createElement("small");
        s.textContent = klein;
        el.appendChild(s);
    }
    // Was er die dag nog iets anders (data-samen), dan zegt het bedrag niets over wat er per persoon verkocht is.
    function erbij(bedrag, el) {
        if (el.dataset.samen) return el.dataset.samen;
        return Number(el.dataset.personen) > 0 ? euro(bedrag / Number(el.dataset.personen), 2) + " per persoon" : "";
    }
    function zetBedragen() {
        if (!bedragen) return;
        var nu = vandaag();
        alle("[data-omzet-dag]").forEach(function (el) {
            var dag = el.dataset.omzetDag, bedrag = (dag < nu ? bedragen.geweest : bedragen.omzet)[dag];
            if (!bedrag) return;
            var ongeveer = el.dataset.achter || (dag >= nu && el.closest(".ag-rij")) ? "± " : "";
            schrijf(el, ongeveer + euro(bedrag), el.dataset.achter);
        });
        alle("[data-omzet-rij]").forEach(function (el) {
            var bedrag = bedragen.evenementen[el.dataset.omzetRij];
            if (!bedrag) return;
            var klein = erbij(bedrag, el);
            schrijf(el.querySelector("dd"), "± " + euro(bedrag), klein && ", " + klein);
            el.hidden = false;
        });
        alle("[data-omzet-evenement]").forEach(function (el) {
            var bedrag = bedragen.evenementen[el.dataset.omzetEvenement];
            if (bedrag) schrijf(el, euro(bedrag), erbij(bedrag, el));
        });
        alle("[data-omzet-naam]").forEach(function (el) {
            var lijst = alle("[data-evenement-rij]").filter(function (rij) { return rij.dataset.naam === el.dataset.omzetNaam; })
                .map(function (rij) { return bedragen.evenementen[rij.dataset.evenementRij]; }).filter(Boolean);
            if (!lijst.length) { el.textContent = ""; return; }
            schrijf(el, euro(lijst.reduce(function (a, b) { return a + b; }, 0) / lijst.length), lijst.length > 1 ? "gemiddeld die dag" : "die dag");
        });
    }
    document.addEventListener("lazy-klaar", function () {
        var bron = document.getElementById("agenda-omzet");
        if (!bron) return;
        try {
            bedragen = {
                omzet: JSON.parse(bron.dataset.omzet), geweest: JSON.parse(bron.dataset.geweest),
                evenementen: JSON.parse(bron.dataset.evenementen)
            };
        } catch (e) { return; }
        zetBedragen();
    });

    // ---------- Voor wie: bewaren zodra je een naam kiest ----------
    function voorbereiden() {
        alle(".ag-wie-vraag").forEach(function (f) { f.classList.add("direct"); });
    }
    document.addEventListener("change", function (e) {
        var form = e.target.tagName === "SELECT" && e.target.closest(".ag-wie-vraag");
        if (form && e.target.value && e.target.value !== NIEUWE_NAAM) form.requestSubmit();
    });
    function ingevuld(kiezer, melding) {  // een vraag uit "Nog even invullen" is beantwoord
        alle(kiezer).forEach(function (rij) {
            rij.textContent = melding;
            rij.classList.add("ingevuld");
        });
    }
    function werkGegevensBij(nummer, sleutel, waarde) {  // wat er in het formulier komt als je het evenement wijzigt
        alle("[data-evenement]").forEach(function (vak) {
            var gegevens = JSON.parse(vak.dataset.evenement);
            if (String(gegevens.id) !== nummer) return;
            gegevens[sleutel] = waarde;
            vak.dataset.evenement = JSON.stringify(gegevens);
        });
    }
    document.addEventListener("ajax-form:success", function (e) {
        var nummer = e.target.dataset.mensenVan, aantal = e.detail.personen;
        if (!nummer) return;
        ingevuld('[data-mensen-vraag="' + nummer + '"]', e.detail.melding);
        alle('[data-mensen-rij="' + nummer + '"]').forEach(function (rij) { rij.querySelector("dd").textContent = aantal || "niet bekend"; });
        alle('[data-mensen-cel="' + nummer + '"]').forEach(function (cel) { cel.textContent = aantal || ""; });
        alle('[data-omzet-rij="' + nummer + '"], [data-omzet-evenement="' + nummer + '"]').forEach(function (el) { el.dataset.personen = aantal || ""; });
        werkGegevensBij(nummer, "personen", aantal);
        zetBedragen();
    });
    document.addEventListener("ajax-form:success", function (e) {
        var nummer = e.target.dataset.voorWieVan, naam = e.detail.naam;
        if (!nummer || !naam) return;
        ingevuld('[data-wie-vraag="' + nummer + '"]', e.detail.melding);
        alle('[data-wie-rij="' + nummer + '"] dd, [data-wie-cel="' + nummer + '"]').forEach(function (vak) { vak.textContent = naam; });
        alle('[data-evenement-rij="' + nummer + '"]').forEach(function (rij) { rij.dataset.naam = naam; });
        werkGegevensBij(nummer, "groep", naam);
        // Een nieuwe naam staat meteen in alle lijsten op deze pagina.
        alle("[data-voor-wie] select").forEach(function (lijst) {
            if (Array.prototype.some.call(lijst.options, function (o) { return o.value === naam; })) return;
            var groep = lijst.querySelector("[data-eerder]");
            groep.hidden = false;
            groep.appendChild(new Option(naam, naam));
        });
        zetBedragen();
    });

    // ---------- Iets op de agenda zetten, of een evenement wijzigen ----------
    var evForm = document.getElementById("evenement-formulier");
    var nieuwAdres = evForm && evForm.getAttribute("action");
    var bezigMet = null;  // het evenement dat je wijzigt, anders null

    function formulierOpen() { return !!toevoegen && !toevoegen.hidden; }
    function open() { return toevoegen.querySelector("[data-tab-vak]:not([hidden])"); }
    function datumveld() { return formulierOpen() ? open().querySelector('input[name="datum"]') : null; }
    function radio(naam, waarde) {
        alle('input[name="' + naam + '"]', evForm).forEach(function (r) { r.checked = r.value === waarde; });
    }

    function kiesTab(naam) {
        alle("[data-tab]", toevoegen).forEach(function (knop) {
            var aan = knop.dataset.tab === naam;
            knop.classList.toggle("actief", aan);
            knop.setAttribute("aria-pressed", aan ? "true" : "false");
        });
        var vorige = datumveld() ? datumveld().value : "";
        alle("[data-tab-vak]", toevoegen).forEach(function (vak) { vak.hidden = vak.dataset.tabVak !== naam; });
        if (datumveld() && !datumveld().value && vorige) {
            datumveld().value = vorige;
            hulpBijwerken(open(), "datum");
        }
    }

    // De vragen in de goede tijd: "Voor wie is het?" of, voor een dag die geweest is, "Voor wie was het?".
    function zetTijd() {
        var datum = evForm.elements.datum.value, geweest = datum && datum < vandaag();
        alle("[data-straks]", evForm).forEach(function (el) { el.textContent = geweest ? el.dataset.geweest : el.dataset.straks; });
        alle("[data-alleen-straks]", evForm).forEach(function (el) { el.hidden = !!geweest; });
    }

    // opties: datum, evenement (invullen wat daar staat) en wijzig (dat evenement zelf veranderen, anders is het een nieuw).
    function openFormulier(opties) {
        if (!toevoegen) return;
        var e = opties.evenement || {}, wijzig = !!opties.wijzig;
        bezigMet = wijzig ? e : null;
        alle("form[data-tab-vak]", toevoegen).forEach(function (f) { f.reset(); });
        dagen.hidden = true;
        toevoegen.hidden = false;
        kiesTab("evenement");
        toevoegen.querySelector(".ag-tabs").hidden = wijzig || !!opties.evenement;
        document.getElementById("ag-formulier-titel").textContent = wijzig ? e.naam + " wijzigen" : opties.evenement ? e.naam + ", nog een keer" : "Iets op de agenda zetten";
        evForm.action = wijzig ? evForm.dataset.wijzigUrl.replace(/0$/, e.id) : nieuwAdres;
        var v = evForm.elements;
        v.naam.value = e.naam || "";
        v.datum.value = opties.datum || (wijzig ? e.datum : "");
        v.begin.value = e.begin || "";
        v.einde.value = e.einde || "";
        v.personen.value = e.personen || "";
        v.bijzonderheden.value = e.bijzonderheden || "";
        if (v.op_tv) v.op_tv.checked = wijzig && !!e.op_tv;  // bij "nog een keer" kies je opnieuw of het op de tv mag
        radio("type", e.type || "");
        radio("soort", e.soort || "druk");
        evForm.dataset.typeZelf = e.type ? "1" : "";
        evForm.dataset.soortZelf = e.soort ? "1" : "";
        var wie = evForm.querySelector("[data-voor-wie]");
        wie.querySelector("select").value = e.groep || "";
        if (wijzig || e.groep) wie.dataset.zelf = "1"; else delete wie.dataset.zelf;
        voorWieBijwerken(wie, false);
        var knop = evForm.querySelector('button[type="submit"]');
        knop.textContent = wijzig ? knop.dataset.opslaan : knop.dataset.nieuw;
        alle("[data-alleen-nieuw]", evForm).forEach(function (el) { el.hidden = wijzig; });
        alle("[data-hulp]", evForm).forEach(function (vak) { vak.dataset.hulpBehalve = wijzig ? e.id : ""; });
        alle("form[data-tab-vak]", toevoegen).forEach(function (f) { hulpBijwerken(f); });
        zetTijd();
        openPaneel();
        // Op een telefoon komt anders meteen het toetsenbord over het formulier.
        if (!smal.matches) (e.naam ? v.datum : v.naam).focus({ preventScroll: true });
    }
    function sluitFormulier() {
        if (!formulierOpen()) return;
        toevoegen.hidden = true;
        dagen.hidden = false;
        bezigMet = null;
        markeer(gekozen);
    }

    if (evForm) {
        // De soort volgt uit de naam ("Kerstborrel" is een borrel), en hoe druk uit de soort, tot je het zelf kiest.
        var soorten = alle("input[data-patroon]", evForm).map(function (r) {
            return { waarde: r.value, volgorde: Number(r.dataset.volgorde), patroon: new RegExp(r.dataset.patroon, "i") };
        }).sort(function (a, b) { return a.volgorde - b.volgorde; });
        var telt = function () {
            var type = evForm.querySelector('input[name="type"]:checked');
            if (!evForm.dataset.soortZelf) radio("soort", type ? type.dataset.telt : "druk");
        };
        evForm.elements.naam.addEventListener("input", function () {
            if (evForm.dataset.typeZelf) return;
            var gevonden = soorten.filter(function (s) { return s.patroon.test(evForm.elements.naam.value); })[0];
            radio("type", gevonden ? gevonden.waarde : "");
            telt();
        });
        evForm.addEventListener("change", function (e) {
            if (e.target.name === "type") { evForm.dataset.typeZelf = "1"; telt(); }
            if (e.target.name === "soort") evForm.dataset.soortZelf = "1";
        });
        toevoegen.addEventListener("change", function (e) {
            if (e.target.name !== "datum") return;
            zetTijd();
            if (DAG.test(e.target.value)) markeer(e.target.value);
        });
    }

    // ---------- Klikken ----------
    function gegevensVan(el) { return JSON.parse(el.closest("[data-evenement]").dataset.evenement); }
    document.addEventListener("click", function (e) {
        if (e.defaultPrevented || e.button || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
        var el = e.target.closest("[data-toevoegen], [data-maand], [data-dag], [data-wijzig], [data-nog-een-keer], [data-formulier-sluiten], [data-tab]");
        if (!el) return;
        var d = el.dataset;
        if ("tab" in d) { kiesTab(d.tab); return; }
        if ("wijzig" in d) { openFormulier({ evenement: gegevensVan(el), wijzig: true }); return; }
        if ("nogEenKeer" in d) { openFormulier({ evenement: gegevensVan(el) }); return; }
        e.preventDefault();
        if ("formulierSluiten" in d) { sluitFormulier(); sluitPaneel(); }
        else if ("toevoegen" in d) openFormulier({ datum: d.toevoegen });
        else if ("maand" in d) blader(d.maand, d.focus);
        // Staat het formulier open, dan is de dag die je op de kalender aanwijst de dag van het evenement.
        else if (datumveld() && el.closest("#ag-kalender")) {
            datumveld().value = d.dag;
            datumveld().dispatchEvent(new Event("change", { bubbles: true }));
        }
        else toonDag(d.dag, { open: true });
    });

    // Twee namen samenvoegen draai je niet zomaar terug: eerst vragen.
    document.addEventListener("submit", function (e) {
        var oud = e.target.elements.oud, nieuw = e.target.elements.nieuw;
        if (!oud || !nieuw || !e.target.closest(".ag-namen")) return;
        var getypt = nieuw.value.trim().toLowerCase();
        var bestaat = alle('.ag-namen input[name="oud"]').map(function (v) { return v.value; }).filter(function (naam) {
            return naam !== oud.value && naam.toLowerCase() === getypt;
        })[0];
        if (!bestaat) return;
        e.preventDefault();
        bevestigEnVerstuur(e.target, oud.value + " bestaat dan niet meer: alles van " + oud.value + " komt bij " + bestaat + ".",
            { ja: "Samenvoegen", nee: "Annuleren" });
    });

    // ---------- Alle evenementen: filteren op naam, en eerst alleen de laatste ----------
    var EERST = 10;
    var tabel = document.getElementById("ag-tabel");
    if (tabel) {
        var filter = document.getElementById("ag-filter"), meer = document.getElementById("ag-meer"), alles = false;
        var toonRijen = function () {
            var naam = filter ? filter.value : "", aantal = 0, weg = 0;
            alle("tbody", tabel).forEach(function (groep) {
                var zichtbaar = 0;
                alle("[data-evenement-rij]", groep).forEach(function (rij) {
                    var past = !naam || rij.dataset.naam === naam;
                    var tonen = past && (alles || naam || !("geweest" in groep.dataset) || zichtbaar < EERST);
                    rij.hidden = !tonen;
                    if (past) aantal += 1;
                    if (past && !tonen) weg += 1;
                    if (tonen) zichtbaar += 1;
                });
                groep.hidden = !zichtbaar;
            });
            meer.hidden = !weg;
            document.getElementById("ag-aantal").textContent = aantal;
        };
        if (filter) filter.addEventListener("change", toonRijen);
        meer.addEventListener("click", function () { alles = true; toonRijen(); });
        alle("[data-filter-naam]").forEach(function (knop) {
            knop.addEventListener("click", function () {
                filter.value = knop.dataset.filterNaam;
                toonRijen();
                document.getElementById("evenementen").scrollIntoView({ block: "start", behavior: rustig.matches ? "auto" : "smooth" });
            });
        });
        toonRijen();
    }

    // ---------- Bij het openen van de pagina ----------
    // Kom je terug bij een dag (na wijzigen), dan staat die open. De melding staat bovenaan en dus soms buiten beeld: ook als toast.
    function naarAnker() {
        var anker = location.hash.slice(1);
        if (anker === "toevoegen") { openFormulier({}); return; }
        if (anker === "verkoopdagen") { document.getElementById("verkoopdagen").open = true; return; }
        if (anker.indexOf("dag-") !== 0 || !DAG.test(anker.slice(4))) return;
        toonDag(anker.slice(4), { stil: true }).then(function () {
            if (smal.matches) kalender.scrollIntoView({ block: "start" });
        });
    }
    voorbereiden();
    markeer(gekozen);
    naarAnker();
    window.addEventListener("hashchange", naarAnker);
    window.addEventListener("load", function () {
        if (!location.hash) return;
        requestAnimationFrame(function () {
            if (window.scrollY > 80) alle(".flashes .flash").forEach(function (f) { toonToast(f.textContent.trim()); });
        });
    });
})();
