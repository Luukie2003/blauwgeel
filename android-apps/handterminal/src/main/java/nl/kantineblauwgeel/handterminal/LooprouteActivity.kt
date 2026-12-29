package nl.kantineblauwgeel.handterminal

import android.content.Context
import android.content.Intent
import android.graphics.Typeface
import android.os.Bundle
import android.view.Gravity
import android.view.View
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ScrollView
import androidx.activity.OnBackPressedCallback
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.widget.AppCompatTextView
import androidx.core.view.isVisible
import nl.kantineblauwgeel.handterminal.databinding.ActivityLijstBinding
import org.json.JSONArray
import org.json.JSONObject

/** De looproute vastleggen: loop je ronde één keer en scan alles in de volgorde waarin je telt. Daarna volgt de looplijst
 * die (op de Zebra en op de site), en slaat hij over wat op die plek niet staat. De bar en het voorraadhok hebben elk hun
 * eigen route. Scannen kan met de barcode of het schaplabel; wat geen van beide heeft kies je uit de lijst. Zie
 * looproute.py en api_app_looproute op de site.
 *
 * Alles wat je scant staat meteen op het toestel ([bewaarConcept]): gaat het scherm dicht of is de wifi weg, dan ga je
 * later verder waar je was. Pas bij Route opslaan verandert de looplijst. */
class LooprouteActivity : BasisActivity() {

    private class Product(val id: Int, val naam: String, val categorie: String, val foto: String?)

    private lateinit var b: ActivityLijstBinding
    private var producten: Map<Int, Product> = emptyMap()
    private var plekken = JSONObject()

    /** De plek waarvan je de route bekijkt of loopt; null op het keuzescherm. */
    private var plek: String? = null
    private val route = mutableListOf<Int>()

    /** De volgende scan komt na dit product; null: achteraan. */
    private var na: Int? = null

    /** Net gescand of verplaatst: geel in de lijst. */
    private var laatste: Int? = null
    private var opslaanId: String? = null

    private val concepten by lazy { getSharedPreferences("looproute", Context.MODE_PRIVATE) }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        b = ActivityLijstBinding.inflate(layoutInflater)
        setContentView(b.root)
        richtBalkIn(b.balk, getString(R.string.looproute))
        b.verversen.setColorSchemeResources(R.color.blauw_donker)
        b.verversen.setOnRefreshListener { laad() }
        b.onderKnop.setOnClickListener { vraagOpslaan() }
        onBackPressedDispatcher.addCallback(this, object : OnBackPressedCallback(true) {
            override fun handleOnBackPressed() {
                if (plek == null) finish() else toonKeuze()
            }
        })
        laad()
    }

    override fun weerVerbonden() {
        if (producten.isEmpty()) laad()
    }

    private fun laad() {
        bezig {
            try {
                neem(Api.getJson(this, "/api/app/looproute"))
                if (plek == null) toonKeuze() else toonRoute()
            } finally {
                b.verversen.isRefreshing = false
            }
        }
    }

    private fun neem(data: JSONObject) {
        producten = data.getJSONArray("producten").objecten().associate {
            it.getInt("id") to Product(it.getInt("id"), it.getString("naam"), it.optString("categorie"), it.tekstOfNull("foto"))
        }
        plekken = data.getJSONObject("plekken")
        route.retainAll(producten.keys)
    }

    private fun isVastgelegd(plek: String) = plekken.optJSONObject(plek)?.optBoolean("vastgelegd") == true

    private fun ids(rij: JSONArray?) = (0 until (rij?.length() ?: 0)).map { rij!!.optInt(it) }.filter { it in producten }

    private fun namen(ids: List<Int>, hooguit: Int = 12): String =
        ids.take(hooguit).joinToString("\n") { producten.getValue(it).naam } +
            if (ids.size > hooguit) "\n" + getString(R.string.en_nog_n, ids.size - hooguit) else ""

    // ---------------------------------------------------------------- het concept op het toestel

    private fun concept(plek: String): List<Int> =
        concepten.getString(plek, null)?.let { ids(JSONArray(it)) } ?: emptyList()

    /** Na elke scan of verschuiving. Een andere route is ook een ander verzoek aan de site. */
    private fun bewaarConcept() {
        opslaanId = null
        val plek = plek ?: return
        if (route.isEmpty()) wisConcept(plek) else concepten.edit().putString(plek, JSONArray(route as List<*>).toString()).apply()
    }

    private fun wisConcept(plek: String) = concepten.edit().remove(plek).apply()

    // ---------------------------------------------------------------- bar of voorraadhok

    private fun toonKeuze() {
        plek = null
        na = null
        laatste = null
        zetBalkTitel(getString(R.string.looproute))
        zetBalkSub(null)
        b.onderKnop.isVisible = false
        val inhoud = b.inhoud
        inhoud.removeAllViews()
        Lijst.kop(inhoud, getString(R.string.looproute_welke))
        val kaart = Lijst.kaart(inhoud)
        for (p in TellenActivity.PLEKKEN) {
            val bezig = concept(p).size
            val aantal = ids(plekken.optJSONObject(p)?.optJSONArray("route")).size
            Lijst.regel(kaart, getString(if (p == "bar") R.string.fase_bar else R.string.fase_hok),
                when {
                    bezig > 0 -> resources.getQuantityString(R.plurals.looproute_bezig, bezig, bezig)
                    isVastgelegd(p) -> resources.getQuantityString(R.plurals.looproute_vastgelegd, aantal, aantal)
                    else -> getString(R.string.looproute_geen)
                },
                getString(if (bezig > 0) R.string.verder else if (isVastgelegd(p)) R.string.looproute_aanpassen else R.string.beginnen),
                R.color.blauw_donker) { kies(p) }
        }
        // Een product dat er na het vastleggen bij kwam, staat achteraan tot het een plek krijgt.
        for (p in TellenActivity.PLEKKEN) {
            val nieuw = ids(plekken.optJSONObject(p)?.optJSONArray("nieuw"))
            if (nieuw.isEmpty()) continue
            Lijst.kop(inhoud, getString(if (p == "bar") R.string.looproute_nieuw_bar else R.string.looproute_nieuw_hok))
            Lijst.tekst(Lijst.kaart(inhoud), namen(nieuw), grootte = 14f, kleur = R.color.tekst)
        }
        Lijst.tekst(inhoud, getString(R.string.looproute_uitleg))
        (inhoud.parent as? ScrollView)?.scrollTo(0, 0)
    }

    /** Een plek kiezen: verder met wat je al had gescand, de bestaande route aanpassen, of (opnieuw) lopen. */
    private fun kies(gekozen: String) {
        val concept = concept(gekozen)
        val vast = ids(plekken.optJSONObject(gekozen)?.optJSONArray("route"))
        when {
            concept.isNotEmpty() -> AlertDialog.Builder(this)
                .setCustomTitle(dialoogTitel(getString(R.string.looproute_verder_titel)))
                .setMessage(resources.getQuantityString(R.plurals.looproute_bezig, concept.size, concept.size))
                .setPositiveButton(R.string.verder) { _, _ -> begin(gekozen, concept) }
                .setNegativeButton(R.string.looproute_weggooien) { _, _ ->
                    wisConcept(gekozen)
                    toonKeuze()
                }
                .show()
            isVastgelegd(gekozen) -> AlertDialog.Builder(this)
                .setCustomTitle(dialoogTitel(getString(if (gekozen == "bar") R.string.looproute_bar else R.string.looproute_hok)))
                .setMessage(resources.getQuantityString(R.plurals.looproute_vastgelegd, vast.size, vast.size))
                .setPositiveButton(R.string.looproute_aanpassen) { _, _ ->
                    begin(gekozen, vast + ids(plekken.optJSONObject(gekozen)?.optJSONArray("nieuw")))
                }
                .setNegativeButton(R.string.opnieuw_lopen) { _, _ -> begin(gekozen, emptyList()) }
                .show()
            else -> begin(gekozen, emptyList())
        }
    }

    private fun begin(gekozen: String, ids: List<Int>) {
        plek = gekozen
        route.clear()
        route += ids
        na = null
        laatste = null
        opslaanId = null
        toonRoute()
    }

    // ---------------------------------------------------------------- de route

    private fun toonRoute() {
        val plek = plek ?: return toonKeuze()
        zetBalkTitel(getString(if (plek == "bar") R.string.looproute_bar else R.string.looproute_hok))
        zetBalkSub(if (route.isEmpty()) null else resources.getQuantityString(R.plurals.n_producten, route.size, route.size) +
            if (concept(plek).isNotEmpty()) " · " + getString(R.string.nog_niet_opgeslagen) else "")
        val inhoud = b.inhoud
        inhoud.removeAllViews()
        var naar: View? = null
        if (route.isEmpty()) {
            Lijst.kop(inhoud, getString(R.string.looproute_scan_eerste))
            Lijst.leeg(inhoud, getString(R.string.looproute_scan_uitleg))
        } else {
            Lijst.ruimte(inhoud)
            val kaart = Lijst.kaart(inhoud)
            route.forEachIndexed { i, id ->
                val rij = productRij(kaart, i + 1, producten.getValue(id))
                if (id == laatste) naar = rij
                if (id == na) naar = hierKomtHij(kaart)
            }
        }
        val kaart = Lijst.kaart(inhoud)
        Lijst.knop(kaart, getString(R.string.looproute_uit_lijst)) { kiesUitLijst() }
        b.onderKnop.isVisible = route.isNotEmpty()
        b.onderKnop.text = getString(R.string.looproute_opslaan)
        scrollNaar(naar)
    }

    /** Een regel van de route: het nummer, de foto en de naam. */
    private fun productRij(kaart: LinearLayout, nummer: Int, p: Product): LinearLayout {
        val rij = Lijst.regel(kaart, p.naam, p.categorie) { opties(p) }
        rij.addView(AppCompatTextView(this).apply {
            text = nummer.toString()
            textSize = 20f
            gravity = Gravity.CENTER
            setTypeface(Letters.koppen(context), Typeface.BOLD)
            setTextColor(getColor(R.color.blauw_donker))
        }, 0, LinearLayout.LayoutParams(dp(this, 30), LinearLayout.LayoutParams.WRAP_CONTENT))
        if (p.foto != null) {
            val foto = ImageView(this).apply { scaleType = ImageView.ScaleType.FIT_CENTER }
            rij.addView(foto, 1, LinearLayout.LayoutParams(dp(this, 34), dp(this, 34)).apply { marginStart = dp(this@LooprouteActivity, 6) })
            Fotos.toon(foto, p.foto, verbergZonder = false)
        }
        // Alle namen even ver van links, ook als dit product geen foto heeft.
        val naam = rij.getChildAt(rij.childCount - 1).layoutParams as LinearLayout.LayoutParams
        naam.marginStart = dp(this, if (p.foto == null && producten.values.any { it.foto != null }) 50 else 10)
        if (p.id == laatste) rij.setBackgroundColor(getColor(R.color.ingedrukt))
        return rij
    }

    /** Bij Hierna invoegen: de plek in de lijst waar de volgende scan komt. */
    private fun hierKomtHij(kaart: LinearLayout): View =
        Lijst.regel(kaart, getString(R.string.looproute_hier), null, getString(R.string.looproute_klaar), R.color.blauw_donker) {
            na = null
            toonRoute()
        }.apply { setBackgroundColor(getColor(R.color.rand_licht)) }

    /** De regel in beeld houden, ongeveer in het midden. */
    private fun scrollNaar(rij: View?) {
        val scroll = b.inhoud.parent as? ScrollView ?: return
        rij ?: return
        scroll.post {
            val midden = (rij.parent as View).top + rij.top - (scroll.height - rij.height) / 2
            scroll.smoothScrollTo(0, midden.coerceAtLeast(0))
        }
    }

    private fun opties(p: Product) {
        val nummer = route.indexOf(p.id) + 1
        Blad.toon(this, p.naam, getString(R.string.looproute_plek_van, nummer, route.size), R.drawable.ic_looproute) { inhoud, blad ->
            fun optie(titel: Int, uitleg: String, actie: () -> Unit) = Lijst.regel(inhoud, getString(titel), uitleg) {
                blad.sluit()
                actie()
            }
            optie(R.string.looproute_hierna, getString(R.string.looproute_hierna_uitleg, p.naam)) {
                na = p.id
                laatste = null
                toonRoute()
            }
            optie(R.string.looproute_andere_plek, getString(R.string.looproute_andere_plek_uitleg)) {
                Cijferpad.vraag(this, getString(R.string.looproute_welk_nummer, p.naam), max = 3) { tekst ->
                    val plaats = tekst.toIntOrNull() ?: return@vraag
                    route.remove(p.id)
                    route.add((plaats - 1).coerceIn(0, route.size), p.id)
                    gewijzigd(p.id)
                }
            }
            optie(R.string.looproute_weghalen, getString(if (plek == "bar") R.string.looproute_weg_bar else R.string.looproute_weg_hok)) {
                // Wie na dit product aan het invoegen was, gaat verder na het product ervoor.
                if (na == p.id) na = route.getOrNull(route.indexOf(p.id) - 1)
                route.remove(p.id)
                gewijzigd(null)
            }
        }
    }

    private fun gewijzigd(id: Int?) {
        laatste = id
        bewaarConcept()
        toonRoute()
    }

    /** Wat geen barcode en geen schaplabel heeft, zoals een fust. */
    private fun kiesUitLijst() {
        val over = producten.values.filter { it.id !in route }
        if (over.isEmpty()) return melding(getString(R.string.looproute_alles_erin))
        AlertDialog.Builder(this)
            .setTitle(R.string.looproute_kies_titel)
            .setItems(over.map { it.naam }.toTypedArray()) { _, i -> voegToe(over[i]) }
            .show()
    }

    private fun voegToe(p: Product) {
        val eerst = na
        if (eerst == null) {
            route += p.id
        } else {
            route.remove(p.id)
            route.add(route.indexOf(eerst) + 1, p.id)
            na = p.id
        }
        gewijzigd(p.id)
    }

    // ---------------------------------------------------------------- scannen

    override fun bijScan(code: String) {
        if (plek == null) {
            tril(150)
            return melding(getString(R.string.looproute_eerst_kiezen))
        }
        val id = productVanScan(code)
        if (id != null) return gescand(id)
        // Onbekend op het toestel: misschien is hij net ergens anders gekoppeld.
        bezig {
            try {
                Catalogus.ververs(this)
            } catch (f: Api.Fout) {
                // Geen verbinding: dan met wat het toestel kent.
            }
            val nu = productVanScan(code)
            if (nu != null) {
                gescand(nu)
            } else {
                tril(150)
                melding(getString(R.string.looproute_onbekend), lang = true)
            }
        }
    }

    private fun gescand(id: Int) {
        val p = producten[id]
        if (p == null) {
            tril(150)
            return melding(getString(R.string.scan_telt_niet_mee), lang = true)
        }
        val al = route.indexOf(id)
        if (al >= 0 && (na == null || na == id)) {
            // Twee keer gescand: hij houdt zijn plek, en je ziet waar hij staat.
            tril(150)
            melding(getString(R.string.looproute_staat_al, p.naam, al + 1), lang = true)
            laatste = id
            return toonRoute()
        }
        tril(60)
        voegToe(p)
    }

    // ---------------------------------------------------------------- opslaan

    /** Eerst laten zien wat er niet in de route staat: dat slaat de looplijst op deze plek voortaan over. */
    private fun vraagOpslaan() {
        val over = producten.keys.filter { it !in route }
        if (over.isEmpty()) return opslaan()
        AlertDialog.Builder(this)
            .setCustomTitle(dialoogTitel(resources.getQuantityString(R.plurals.looproute_niet_gescand, over.size, over.size)))
            .setMessage(namen(over) + "\n\n" + getString(if (plek == "bar") R.string.looproute_over_bar else R.string.looproute_over_hok))
            .setPositiveButton(R.string.klopt_opslaan) { _, _ -> opslaan() }
            .setNegativeButton(R.string.terug, null)
            .show()
    }

    private fun opslaan() {
        val plek = plek ?: return
        val id = opslaanId ?: Api.nieuwVerzoekId().also { opslaanId = it }
        b.onderKnop.isEnabled = false
        bezig {
            try {
                val body = JSONObject().put("plek", plek).put("producten", JSONArray(route as List<*>))
                val antwoord = Api.post(this, "/api/app/looproute", body, verzoekId = id)
                wisConcept(plek)
                opslaanId = null
                setResult(RESULT_OK)
                neem(antwoord)
                tril(80)
                melding(antwoord.optString("melding"), lang = true)
                toonKeuze()
            } finally {
                b.onderKnop.isEnabled = true
            }
        }
    }

    companion object {
        fun open(context: Context) = context.startActivity(Intent(context, LooprouteActivity::class.java))
    }
}
