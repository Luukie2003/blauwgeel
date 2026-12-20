package nl.kantineblauwgeel.handterminal

import android.app.Activity
import android.graphics.Typeface
import android.os.Bundle
import android.text.InputFilter
import android.text.InputType
import android.text.SpannableStringBuilder
import android.text.Spanned
import android.text.style.ForegroundColorSpan
import android.text.style.StyleSpan
import android.view.View
import android.widget.ArrayAdapter
import android.widget.LinearLayout
import android.widget.RadioGroup
import android.widget.Spinner
import android.widget.TextView
import androidx.appcompat.widget.AppCompatAutoCompleteTextView
import androidx.appcompat.widget.AppCompatCheckBox
import androidx.appcompat.widget.AppCompatEditText
import androidx.appcompat.widget.AppCompatRadioButton
import androidx.appcompat.widget.AppCompatTextView
import androidx.core.view.isVisible
import nl.kantineblauwgeel.handterminal.databinding.ActivityLijstBinding
import org.json.JSONObject

/** Vóór het tellen (3.4.0): op welke dagen is er sinds de vorige telling verkocht? Hetzelfde als op de site (Voorraad
 * tellen): wat er volgens de agenda open was, staat aangevinkt; uitvinken zet die dag dicht, en een dag met verkoop die
 * er niet bij staat (een feest in de winterstop) zet je erbij. Dan leert de prognose van de juiste dagen. TellenActivity
 * opent dit scherm vóór een nieuwe telling als de site zegt dat het nodig is; terug betekent: (nog) niet tellen. */
class NalopenActivity : BasisActivity() {

    private lateinit var b: ActivityLijstBinding
    private val vinkjes = LinkedHashMap<String, AppCompatCheckBox>()
    private var keuzedagen = emptyList<JSONObject>()
    private var dagKeuze: Spinner? = null
    private var naamVeld: AppCompatEditText? = null
    private var groepVeld: AppCompatAutoCompleteTextView? = null
    private var rustig: AppCompatRadioButton? = null
    private val verzoekId = Api.nieuwVerzoekId()

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        b = ActivityLijstBinding.inflate(layoutInflater)
        setContentView(b.root)
        richtBalkIn(b.balk, getString(R.string.titel_nalopen))
        b.verversen.isEnabled = false
        b.onderKnop.setText(R.string.nalopen_klopt)
        b.onderKnop.setOnClickListener { opslaan() }
        laad()
    }

    private fun laad() {
        bezig {
            val data = try {
                Api.getJson(this, "/api/app/tellen/dagen")
            } catch (f: Api.Fout) {
                if (f.soort == Api.Soort.NIET_INGELOGD) throw f
                // Het nalopen mag het tellen nooit tegenhouden: dan zonder.
                melding(getString(R.string.nalopen_lukt_niet), lang = true)
                verder()
                return@bezig
            }
            if (!data.optBoolean("nodig")) return@bezig verder()  // net al gedaan, bijvoorbeeld op de site
            toon(data)
        }
    }

    private fun verder() {
        setResult(Activity.RESULT_OK)
        finish()
    }

    private fun toon(data: JSONObject) {
        val inhoud = b.inhoud
        inhoud.removeAllViews()
        vinkjes.clear()
        b.onderKnop.isVisible = true
        val zacht = getColor(R.color.tekst_zacht)
        Lijst.kop(inhoud, getString(R.string.nalopen_vraag))
        val kaart = Lijst.kaart(inhoud)
        Lijst.tekst(kaart, getString(R.string.nalopen_uitleg, data.optString("geteld_tekst")))
        val dagen = data.optJSONArray("dagen")?.objecten().orEmpty()
        if (dagen.isEmpty()) Lijst.tekst(kaart, getString(R.string.nalopen_dicht), kleur = R.color.tekst)
        for (d in dagen) {
            val tekst = SpannableStringBuilder()
                .append(d.optString("label"), StyleSpan(Typeface.BOLD), Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
            if (d.optBoolean("eerste")) tekst.append(" ").append(getString(R.string.nalopen_na_tellen), ForegroundColorSpan(zacht), Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
            tekst.append("\n").append(d.tekstOfNull("wat") ?: getString(R.string.nalopen_gewone_dag), ForegroundColorSpan(zacht), Spanned.SPAN_EXCLUSIVE_EXCLUSIVE)
            val vinkje = AppCompatCheckBox(this).apply {
                text = tekst
                textSize = 15f
                isChecked = d.optBoolean("open")
                minHeight = dp(context, 52)
                setPadding(dp(context, 6), dp(context, 6), dp(context, 6), dp(context, 6))
            }
            kaart.addView(vinkje, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, LinearLayout.LayoutParams.WRAP_CONTENT).apply {
                marginStart = dp(this@NalopenActivity, 6)
                marginEnd = dp(this@NalopenActivity, 6)
            })
            vinkjes[d.optString("iso")] = vinkje
        }

        keuzedagen = data.optJSONArray("keuzedagen")?.objecten().orEmpty()
        if (keuzedagen.isEmpty()) return
        Lijst.kop(inhoud, getString(R.string.nalopen_erbij_kop))
        val erbij = Lijst.kaart(inhoud)
        Lijst.tekst(erbij, getString(R.string.nalopen_erbij_uitleg))
        val velden = LinearLayout(this).apply {
            orientation = LinearLayout.VERTICAL
            setPadding(dp(context, 12), 0, dp(context, 12), dp(context, 10))
            isVisible = dagen.isEmpty()  // zoals op de site: open als er verder niets staat
        }
        fun label(tekst: Int) = AppCompatTextView(this).apply {
            setText(tekst)
            textSize = 12f
            setTextColor(zacht)
            setPadding(0, dp(context, 8), 0, 0)
        }
        velden.addView(label(R.string.nalopen_welke_dag))
        dagKeuze = Spinner(this).apply {
            adapter = ArrayAdapter(this@NalopenActivity, android.R.layout.simple_spinner_dropdown_item, keuzedagen.map { it.optString("label") })
        }.also { velden.addView(it, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, dp(this, 44))) }
        velden.addView(label(R.string.nalopen_wat))
        naamVeld = AppCompatEditText(this).apply {
            setHint(R.string.nalopen_wat_hint)
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_CAP_SENTENCES
            filters = arrayOf(InputFilter.LengthFilter(80))
            isSingleLine = true
        }.also { velden.addView(it) }
        velden.addView(label(R.string.nalopen_voor_wie))
        groepVeld = AppCompatAutoCompleteTextView(this).apply {
            setHint(R.string.nalopen_voor_wie_hint)
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_CAP_CHARACTERS
            isSingleLine = true
            threshold = 1
            val groepen = data.optJSONArray("groepen")
            val namen = if (groepen == null) emptyList() else (0 until groepen.length()).map { groepen.optString(it) }
            setAdapter(ArrayAdapter(this@NalopenActivity, android.R.layout.simple_dropdown_item_1line, namen))
        }.also { velden.addView(it) }
        velden.addView(label(R.string.nalopen_hoe_druk))
        // Met een eigen id vóór het toevoegen: anders vinkt de RadioGroup 'druk' niet uit bij een tik op 'rustig'.
        val druk = AppCompatRadioButton(this).apply { setText(R.string.nalopen_druk); id = View.generateViewId(); isChecked = true }
        rustig = AppCompatRadioButton(this).apply { setText(R.string.nalopen_rustig); id = View.generateViewId() }
        velden.addView(RadioGroup(this).apply {
            orientation = RadioGroup.VERTICAL
            addView(druk)
            addView(rustig)
        })
        erbij.addView(velden)
        if (!velden.isVisible) {
            lateinit var knop: TextView
            knop = Lijst.knop(erbij, getString(R.string.nalopen_erbij_knop)) {
                velden.isVisible = true
                knop.isVisible = false
                naamVeld?.requestFocus()
            }
        }
    }

    private fun opslaan() {
        val dagen = JSONObject().apply { vinkjes.forEach { (iso, vinkje) -> put(iso, vinkje.isChecked) } }
        val body = JSONObject().put("dagen", dagen)
        val naam = naamVeld?.text?.toString()?.trim().orEmpty()
        if (naam.isNotEmpty() && keuzedagen.isNotEmpty()) {
            body.put("nieuw", JSONObject()
                .put("datum", keuzedagen[(dagKeuze?.selectedItemPosition ?: 0).coerceIn(0, keuzedagen.lastIndex)].optString("iso"))
                .put("naam", naam)
                .put("groep", groepVeld?.text?.toString()?.trim().orEmpty())
                .put("soort", if (rustig?.isChecked == true) "rustig" else "druk"))
        }
        b.onderKnop.isEnabled = false
        bezig {
            try {
                val antwoord = Api.post(this, "/api/app/tellen/dagen", body, verzoekId)
                antwoord.tekstOfNull("melding")?.let { melding(it, lang = true) }
                verder()
            } finally {
                b.onderKnop.isEnabled = true
            }
        }
    }
}
