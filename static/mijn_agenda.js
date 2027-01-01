// Je eigen agenda (2.36.0, zie routes/wedstrijd_agenda.py): de vinkjes bij de wedstrijden op de Agenda en op Agenda koppelen, en de
// teams die je volgt. Een vinkje wordt meteen bewaard. Het antwoord is een stukje pagina met alles wat erdoor verandert; elk stuk
// komt op de plek van het element met hetzelfde id. Zonder JavaScript zijn het gewone formulieren met een knop Opslaan.
(function () {
    "use strict";
    // Eén verzoek tegelijk, op volgorde: zo kloppen ook een paar vinkjes vlak na elkaar.
    var rij = [], bezig = false;

    // Wat er hardop gezegd wordt als er iets is bewaard, voor wie het scherm niet ziet.
    var stem = document.createElement("p");
    stem.className = "visueel-verborgen";
    stem.setAttribute("role", "status");
    document.body.appendChild(stem);

    function formulierVan(el) {
        var form = el.form;
        return form && form.hasAttribute("data-mijn") ? form : null;
    }

    // De verborgen velden van het formulier, zonder die van de andere vinkjes: alleen wat je aanraakt, gaat mee.
    function basis(form) {
        var velden = new FormData();
        Array.prototype.forEach.call(form.elements, function (el) {
            if (el.type === "hidden" && el.name !== "getoond") velden.append(el.name, el.value);
        });
        return velden;
    }

    function zetNeer(html, sleutel) {
        var stuk = document.createElement("div");
        stuk.innerHTML = html;
        var doos = stuk.firstElementChild;
        if (!doos || !doos.hasAttribute("data-melding")) throw new Error("geen antwoord");
        Array.prototype.slice.call(doos.children).forEach(function (nieuw) {
            var oud = nieuw.id && document.getElementById(nieuw.id);
            if (oud) oud.replaceWith(nieuw);
        });
        // Op de kalender, in de lijsten en bovenaan de Agenda: of je die dag bardienst hebt.
        if (doos.dataset.dag) {
            document.querySelectorAll('[data-dienst-op="' + doos.dataset.dag + '"]').forEach(function (el) {
                var tijd = el.querySelector("[data-dienst-tijd]");
                el.hidden = !doos.dataset.bardienst;
                if (tijd) tijd.textContent = doos.dataset.tijd;
            });
        }
        stem.textContent = doos.dataset.melding;
        // De cursor weer op hetzelfde vinkje, want dat is een nieuw element geworden.
        if (sleutel && (document.activeElement === document.body || !document.activeElement)) {
            var weer = Array.prototype.find.call(document.querySelectorAll("[data-vink]"), function (el) {
                return el.dataset.vink === sleutel.vink && el.form && el.form.id === sleutel.form;
            });
            if (weer) weer.focus({ preventScroll: true });
        }
    }

    function volgende() {
        if (bezig || !rij.length) return;
        bezig = true;
        var werk = rij.shift();
        fetch(werk.adres, { method: "POST", headers: { "X-Requested-With": "fetch" }, body: werk.velden, credentials: "same-origin" })
            .then(function (antwoord) {
                if (!antwoord.ok || antwoord.redirected) throw new Error("niet gelukt");
                return antwoord.text();
            })
            .then(function (html) {
                bezig = false;
                // Wacht er nog een vinkje van dezelfde dag, dan komt het antwoord daarvan: anders springt wat je net aanklikte
                // even terug.
                if (!rij.some(function (w) { return w.sleutel.form === werk.sleutel.form; })) zetNeer(html, werk.sleutel);
                volgende();
            })
            .catch(function (fout) {
                bezig = false;
                var terug = [werk].concat(rij).reverse();
                rij = [];
                if (fout instanceof TypeError) {  // geen verbinding: de vinkjes terug zoals ze waren
                    terug.forEach(function (w) { if (w.el.type === "checkbox") w.el.checked = !w.el.checked; });
                    toonToast("Niet opgeslagen: er is geen verbinding. Probeer het zo nog eens.");
                    return;
                }
                location.reload();  // uitgelogd, of de pagina stond te lang open
            });
    }

    function stuur(form, el, velden) {
        rij.push({ adres: form.getAttribute("action"), velden: velden, el: el, sleutel: { vink: el.dataset.vink, form: form.id } });
        volgende();
    }

    document.addEventListener("change", function (e) {
        var el = e.target, form = el.matches("input[type=checkbox][data-vink]") && formulierVan(el), vak = form && el.closest("[data-item]");
        if (!vak) return;
        var velden = basis(form);
        velden.append("getoond", vak.dataset.item);
        vak.querySelectorAll("input[type=checkbox][data-vink]:checked").forEach(function (v) { velden.append(v.name, v.value); });
        stuur(form, el, velden);
    });

    document.addEventListener("submit", function (e) {
        var form = e.target, knop = e.submitter;
        if (!form.hasAttribute("data-mijn") || !knop || knop.name !== "hele_dag") return;
        e.preventDefault();
        var velden = basis(form);
        velden.append("hele_dag", knop.value);
        stuur(form, knop, velden);
    });

    // ---------- De link kopiëren (Agenda koppelen) ----------
    document.querySelectorAll("[data-kopieer]").forEach(function (knop) {
        var veld = document.getElementById(knop.dataset.kopieer), tekst = knop.textContent;
        var klaar = function () {
            knop.textContent = "Gekopieerd";
            stem.textContent = "De link is gekopieerd.";
            setTimeout(function () { knop.textContent = tekst; }, 2000);
        };
        var oudeManier = function () {
            veld.select();
            try { document.execCommand("copy"); } catch (fout) { /* de link staat dan in elk geval geselecteerd */ }
            klaar();
        };
        knop.addEventListener("click", function () {
            if (navigator.clipboard && window.isSecureContext) navigator.clipboard.writeText(veld.value).then(klaar, oudeManier);
            else oudeManier();
        });
        veld.addEventListener("focus", function () { veld.select(); });
    });
})();
