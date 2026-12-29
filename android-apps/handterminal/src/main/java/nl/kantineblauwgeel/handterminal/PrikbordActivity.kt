package nl.kantineblauwgeel.handterminal

import android.content.Context
import android.content.Intent
import android.os.Bundle
import android.text.InputType
import android.widget.ImageView
import android.widget.LinearLayout
import android.widget.ScrollView
import androidx.appcompat.app.AlertDialog
import androidx.appcompat.widget.AppCompatCheckBox
import androidx.appcompat.widget.AppCompatEditText
import androidx.appcompat.widget.AppCompatImageView
import androidx.appcompat.widget.AppCompatTextView
import androidx.core.os.bundleOf
import androidx.core.view.isVisible
import androidx.core.widget.TextViewCompat
import nl.kantineblauwgeel.handterminal.databinding.ActivityLijstBinding
import org.json.JSONObject

/** Het prikbord (Bijzonderheden op de site): wat er openstaat (urgent bovenaan), een nieuwe mededeling plaatsen (met een
 * foto erbij, bijvoorbeeld van iets wat kapot is), reageren en afhandelen. Hetzelfde prikbord als op de site. */
class PrikbordActivity : BasisActivity() {

    private lateinit var b: ActivityLijstBinding
    private val camera = Camera(this, "prikbord") { schrijven?.toonFoto() }
    private var schrijven: Schrijven? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        b = ActivityLijstBinding.inflate(layoutInflater)
        setContentView(b.root)
        richtBalkIn(b.balk, getString(R.string.prikbord))
        b.verversen.setColorSchemeResources(R.color.blauw_donker)
        b.verversen.setOnRefreshListener { laad() }
        b.onderKnop.isVisible = true
        b.onderKnop.setText(R.string.nieuwe_mededeling)
        b.onderKnop.setOnClickListener { schrijven = Schrijven(getString(R.string.nieuwe_mededeling), "/api/app/prikbord", nieuw = true) }
        savedInstanceState?.getBundle(SCHRIJVEN)?.let {
            schrijven = Schrijven(it.getString(TITEL, ""), it.getString(PAD, ""), it.getBoolean(NIEUW), bewaard = it)
        }
    }

    override fun onSaveInstanceState(outState: Bundle) {
        super.onSaveInstanceState(outState)
        schrijven?.let { outState.putBundle(SCHRIJVEN, it.bewaar()) }
    }

    override fun onResume() {
        super.onResume()
        if (Sessie.isIngelogd(this)) laad()
    }

    override fun weerVerbonden() = laad()

    private fun laad() {
        bezig {
            try {
                toon(Api.getJson(this, "/api/app/prikbord"))
            } finally {
                b.verversen.isRefreshing = false
            }
        }
    }

    private fun toon(data: JSONObject) {
        val inhoud = b.inhoud
        inhoud.removeAllViews()
        val alle = data.getJSONArray("mededelingen").objecten()
        val open = alle.filter { !it.optBoolean("afgehandeld") }
        val klaar = alle.filter { it.optBoolean("afgehandeld") }
        Lijst.kop(inhoud, getString(R.string.n_open_kop, open.size))
        if (open.isEmpty()) Lijst.leeg(inhoud, getString(R.string.prikbord_leeg))
        open.forEach { mededeling(inhoud, it) }
        if (klaar.isNotEmpty()) {
            Lijst.kop(inhoud, getString(R.string.afgehandeld))
            klaar.forEach { mededeling(inhoud, it) }
        }
        Fotos.ruimPrikbordOp(this, alle.map { it.tekstOfNull("foto") })
    }

    private fun mededeling(inhoud: LinearLayout, m: JSONObject) {
        val afgehandeld = m.optBoolean("afgehandeld")
        val kaart = Lijst.kaart(inhoud, if (m.optBoolean("urgent") && !afgehandeld) R.drawable.rand_links_rood else R.drawable.kaart)
        kaart.setPadding(dp(this, 14), dp(this, 10), dp(this, 12), dp(this, 6))
        kaart.alpha = if (afgehandeld) 0.6f else 1f
        if (m.optBoolean("urgent") && !afgehandeld) kaart.addView(tekst(getString(R.string.urgent), 11f, R.color.rood, vet = true))
        kaart.addView(tekst(m.optString("tekst"), 15f, R.color.tekst))
        m.tekstOfNull("foto")?.let { foto ->
            kaart.addView(fotoVak(170).apply {
                contentDescription = getString(R.string.foto_bekijken)
                setOnClickListener { Fotos.groot(this@PrikbordActivity, foto) }
                Fotos.toon(this, foto)
            })
        }
        val wie = listOfNotNull(m.tekstOfNull("naam"), Lijst.datum(m.tekstOfNull("datum"))).joinToString(" · ")
        kaart.addView(tekst(if (afgehandeld) "$wie · " + getString(R.string.afgehandeld_door, m.tekstOfNull("afgehandeld_door") ?: "?") else wie, 12f, R.color.tekst_zacht))
        m.optJSONArray("reacties")?.objecten()?.forEach { r ->
            kaart.addView(tekst("↳ ${r.optString("tekst")}  (${r.optString("naam")}, ${Lijst.datum(r.tekstOfNull("datum"))})", 13f, R.color.tekst).apply {
                setPadding(dp(context, 10), dp(context, 4), 0, 0)
            })
        }
        if (afgehandeld) return
        val knoppen = LinearLayout(this).apply { orientation = LinearLayout.HORIZONTAL }
        knoppen.addView(knop(getString(R.string.reageren)) {
            schrijven = Schrijven(getString(R.string.reageren), "/api/app/prikbord/${m.getInt("id")}/reactie", nieuw = false)
        })
        knoppen.addView(knop(getString(R.string.afhandelen)) {
            AlertDialog.Builder(this)
                .setMessage(R.string.afhandelen_vraag)
                .setPositiveButton(R.string.afhandelen) { _, _ ->
                    bezig { toon(Api.post(this, "/api/app/prikbord/${m.getInt("id")}/afhandelen", herhaalbaar = true)) }
                }
                .setNegativeButton(R.string.annuleren, null)
                .show()
        })
        kaart.addView(knoppen)
    }

    private fun tekst(waarde: String, grootte: Float, kleur: Int, vet: Boolean = false) = AppCompatTextView(this).apply {
        text = waarde
        textSize = grootte
        setTextColor(getColor(kleur))
        if (vet) setTypeface(typeface, android.graphics.Typeface.BOLD)
        setPadding(0, dp(context, 2), 0, dp(context, 2))
    }

    private fun knop(tekst: String, actie: () -> Unit) = AppCompatTextView(this).apply {
        text = tekst
        textSize = 14f
        setTextColor(getColor(R.color.blauw_donker))
        setTypeface(typeface, android.graphics.Typeface.BOLD)
        setBackgroundResource(R.drawable.regel_klik_kaart)
        setPadding(dp(context, 4), dp(context, 10), dp(context, 18), dp(context, 8))
        setOnClickListener { actie() }
    }

    /** Een foto over de breedte van de kaart (of het venster), met ronde hoeken. */
    private fun fotoVak(hoogte: Int) = AppCompatImageView(this).apply {
        scaleType = ImageView.ScaleType.CENTER_CROP
        setBackgroundResource(R.drawable.foto_kader)
        clipToOutline = true
        layoutParams = LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, dp(context, hoogte)).apply {
            topMargin = dp(context, 6)
            bottomMargin = dp(context, 6)
        }
    }

    /** Het venster waarin je schrijft: een [nieuw]e mededeling (met "urgent" en een foto erbij) of een reactie. Met @naam
     * tag je iemand, net als op de site. Het gaat pas dicht als de site het heeft: valt de verbinding weg, dan is er niets
     * weg. [bewaard]: Android gooide dit scherm weg terwijl de camera open was; dan staat alles er zo weer. */
    private inner class Schrijven(private val titel: String, private val pad: String, private val nieuw: Boolean, bewaard: Bundle? = null) {

        private val scherm = this@PrikbordActivity
        private val verzoek = Api.Verzoek()
        private val veld = AppCompatEditText(scherm).apply {
            hint = getString(R.string.mededeling_hint)
            inputType = InputType.TYPE_CLASS_TEXT or InputType.TYPE_TEXT_FLAG_MULTI_LINE or InputType.TYPE_TEXT_FLAG_CAP_SENTENCES
            minLines = 3
            maxLines = 6
            setText(bewaard?.getString(TEKST))
        }
        private val urgent = AppCompatCheckBox(scherm).apply {
            text = getString(R.string.urgent_vraag)
            isVisible = nieuw
            isChecked = bewaard?.getBoolean(URGENT) == true
        }
        private val foto = LinearLayout(scherm).apply {
            orientation = LinearLayout.VERTICAL
            isVisible = nieuw
        }
        private val venster = AlertDialog.Builder(scherm)
            .setTitle(titel)
            .setView(ScrollView(scherm).apply {
                addView(LinearLayout(scherm).apply {
                    orientation = LinearLayout.VERTICAL
                    setPadding(dp(context, 20), dp(context, 6), dp(context, 20), 0)
                    addView(veld)
                    addView(urgent)
                    addView(foto)
                })
            })
            .setNegativeButton(R.string.annuleren, null)
            .setPositiveButton(R.string.plaatsen, null)
            .create()

        init {
            if (bewaard == null) camera.wis() // na het herstellen niet: de foto die de camera net maakte, staat er dan al
            toonFoto()
            venster.setCanceledOnTouchOutside(false)
            venster.setOnDismissListener {
                schrijven = null
                camera.wis()
            }
            venster.show()
            venster.getButton(AlertDialog.BUTTON_POSITIVE).setOnClickListener { verstuur() }
            veld.requestFocus()
            veld.setSelection(veld.length())
        }

        fun bewaar() = bundleOf(TITEL to titel, PAD to pad, NIEUW to nieuw, TEKST to veld.text.toString(),
            URGENT to urgent.isChecked)

        /** De foto die erbij gaat, of de knop om er een te maken. */
        fun toonFoto() {
            foto.removeAllViews()
            if (!camera.heeftFoto) {
                foto.addView(knop(getString(R.string.foto_erbij)) { camera.open() }.apply {
                    setCompoundDrawablesRelativeWithIntrinsicBounds(R.drawable.ic_camera, 0, 0, 0)
                    TextViewCompat.setCompoundDrawableTintList(this, textColors)
                    compoundDrawablePadding = dp(context, 10)
                })
                return
            }
            val beeld = fotoVak(150)
            foto.addView(beeld)
            foto.addView(LinearLayout(scherm).apply {
                addView(knop(getString(R.string.andere_foto)) { camera.open() })
                addView(knop(getString(R.string.weghalen)) { haalFotoWeg() })
            })
            bezig { camera.lees(600)?.let(beeld::setImageBitmap) ?: onleesbaar() }
        }

        private fun haalFotoWeg() {
            camera.wis()
            toonFoto()
        }

        private fun onleesbaar() {
            melding(getString(R.string.foto_onleesbaar), lang = true)
            haalFotoWeg()
        }

        private fun verstuur() {
            val tekst = veld.text.toString().trim()
            if (tekst.isEmpty()) {
                veld.error = getString(R.string.mededeling_leeg)
                return
            }
            onderweg(true)
            bezig {
                try {
                    val body = JSONObject().put("tekst", tekst)
                    if (nieuw) body.put("urgent", urgent.isChecked)
                    if (nieuw && camera.heeftFoto) {
                        val beeld = camera.lees(FOTO_GRENS) ?: return@bezig onleesbaar()
                        body.put("foto", Camera.base64(beeld, FOTO_GRENS))
                    }
                    val bord = Api.post(scherm, pad, body, verzoekId = verzoek.id(body.toString()))
                    venster.dismiss()
                    toon(bord)
                } finally {
                    onderweg(false)
                }
            }
        }

        private fun onderweg(ja: Boolean) {
            veld.isEnabled = !ja
            venster.getButton(AlertDialog.BUTTON_POSITIVE).apply {
                isEnabled = !ja
                setText(if (ja) R.string.bezig_kort else R.string.plaatsen)
            }
        }
    }

    companion object {
        private const val FOTO_GRENS = 1280 // px, zoals op de site (prikbord_fotos.GRENS)

        // Wat er van het venster bewaard blijft als Android dit scherm weggooit (Schrijven.bewaar).
        private const val SCHRIJVEN = "schrijven"
        private const val TITEL = "titel"
        private const val PAD = "pad"
        private const val NIEUW = "nieuw"
        private const val TEKST = "tekst"
        private const val URGENT = "urgent"

        fun open(context: Context) = context.startActivity(Intent(context, PrikbordActivity::class.java))
    }
}
