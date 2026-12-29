package nl.kantineblauwgeel.handterminal

import android.app.Dialog
import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Typeface
import android.util.LruCache
import android.view.Gravity
import android.widget.ImageView
import android.widget.LinearLayout
import androidx.appcompat.widget.AppCompatTextView
import androidx.core.view.isVisible
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File

/** Productfoto's: één keer downloaden, daarna van het toestel (en de laatst gebruikte uit het geheugen). Zo staan
 * ze er bij het tellen meteen, ook bij een slechte verbinding. De site geeft verkleinde foto's (zie _foto in
 * routes/app_api.py); een foto met een nieuwe naam is een nieuwe foto, dus verversen hoeft nooit.
 *
 * Ook de foto's bij de mededelingen op het prikbord. Die staan op de site achter het inloggen, dus daar gaat de sessie
 * mee; op het toestel blijven ze niet langer staan dan op het prikbord ([ruimPrikbordOp]). */
object Fotos {

    private val geheugen = object : LruCache<String, Bitmap>(8 * 1024 * 1024) {
        override fun sizeOf(key: String, value: Bitmap) = value.byteCount
    }
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)

    /** Zo groot leest de app een foto hooguit in voor in een lijst (een productfoto is al kleiner). */
    private const val IN_LIJST = 600

    /** Productfoto's kan iedereen op de site openen, foto's van het prikbord niet. */
    private fun isOpen(pad: String) = pad.startsWith("/static/")

    private fun prikbordMap(context: Context) = File(context.cacheDir, "fotos-prikbord")

    private fun bestand(context: Context, pad: String) =
        File((if (isOpen(pad)) File(context.cacheDir, "fotos") else prikbordMap(context)).apply { mkdirs() }, pad.substringAfterLast('/'))

    /** De foto in [beeld] zetten; zonder foto (of als hij niet te laden is) wordt [beeld] verborgen. */
    fun toon(beeld: ImageView, pad: String?, verbergZonder: Boolean = true) {
        beeld.tag = pad
        if (pad == null) {
            beeld.setImageDrawable(null)
            if (verbergZonder) beeld.isVisible = false
            return
        }
        geheugen.get(pad)?.let {
            beeld.setImageBitmap(it)
            beeld.isVisible = true
            return
        }
        beeld.setImageDrawable(null)
        val context = beeld.context.applicationContext
        scope.launch {
            val bitmap = laad(context, pad)
            if (beeld.tag != pad) return@launch // de regel is intussen hergebruikt voor een ander product
            if (bitmap != null) {
                beeld.setImageBitmap(bitmap)
                beeld.isVisible = true
            } else if (verbergZonder) {
                beeld.isVisible = false
            }
        }
    }

    /** Alvast ophalen (bijvoorbeeld de foto's van de volgende producten bij het tellen). */
    fun haalAlvast(context: Context, paden: List<String?>) {
        val app = context.applicationContext
        scope.launch { for (pad in paden.filterNotNull()) if (geheugen.get(pad) == null) laad(app, pad) }
    }

    /** Alle foto's op het toestel zetten (zonder ze al in het geheugen te laden), bijvoorbeeld van de hele looplijst
     * bij het begin van een telling. [voortgang] krijgt (klaar, totaal) van de foto's die nog niet op het toestel
     * stonden; staan ze er al allemaal, dan wordt hij niet aangeroepen. */
    fun zetOpToestel(context: Context, paden: List<String?>, voortgang: (Int, Int) -> Unit) {
        val app = context.applicationContext
        scope.launch {
            val nodig = paden.filterNotNull().distinct().filter { val f = bestand(app, it); !f.exists() || f.length() == 0L }
            nodig.forEachIndexed { i, pad ->
                voortgang(i, nodig.size)
                withContext(Dispatchers.IO) { download(app, pad) }
            }
            if (nodig.isNotEmpty()) voortgang(nodig.size, nodig.size)
        }
    }

    /** De foto op het toestel zetten als hij er nog niet staat; false als dat niet lukt. Draait op een achtergronddraad. */
    private fun download(context: Context, pad: String): Boolean {
        val f = bestand(context, pad)
        if (f.exists() && f.length() > 0L) return true
        return try {
            val verbinding = Beveiliging.open(context, Instellingen(context).basisUrl + pad)
            try {
                verbinding.connectTimeout = 8_000
                verbinding.readTimeout = 15_000
                if (!isOpen(pad)) {
                    verbinding.setRequestProperty("Cookie", Sessie.cookieKop())
                    verbinding.instanceFollowRedirects = false // niet meer ingelogd: dan is het antwoord geen foto
                }
                if (verbinding.responseCode !in 200..299) return false
                val tijdelijk = File(f.parentFile, f.name + ".tmp")
                verbinding.inputStream.use { invoer -> tijdelijk.outputStream().use { invoer.copyTo(it) } }
                tijdelijk.renameTo(f)
            } finally {
                verbinding.disconnect()
            }
        } catch (e: Exception) {
            false
        }
    }

    private suspend fun laad(context: Context, pad: String): Bitmap? = withContext(Dispatchers.IO) {
        try {
            if (!download(context, pad)) return@withContext null
            lees(bestand(context, pad), IN_LIJST)?.also { geheugen.put(pad, it) }
        } catch (e: Exception) {
            null
        }
    }

    /** Een foto inlezen, niet groter dan nodig om [grens] px te halen: een hele camerafoto kost te veel geheugen. */
    fun lees(bestand: File, grens: Int): Bitmap? {
        val opties = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeFile(bestand.path, opties)
        val langste = maxOf(opties.outWidth, opties.outHeight)
        opties.inJustDecodeBounds = false
        opties.inSampleSize = 1
        while (langste / (opties.inSampleSize * 2) >= grens) opties.inSampleSize *= 2
        return BitmapFactory.decodeFile(bestand.path, opties)
    }

    /** Een foto van het prikbord over het hele scherm, om op in te zoomen. */
    fun groot(scherm: BasisActivity, pad: String) {
        scherm.bezig {
            val foto = withContext(Dispatchers.IO) { if (download(scherm, pad)) lees(bestand(scherm, pad), 1000) else null }
                ?: return@bezig scherm.melding(scherm.getString(R.string.foto_niet_geladen), lang = true)
            val dialoog = Dialog(scherm, android.R.style.Theme_Black_NoTitleBar)
            dialoog.setContentView(LinearLayout(scherm).apply {
                orientation = LinearLayout.VERTICAL
                addView(ZoomFoto(context, foto), LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, 0, 1f))
                addView(AppCompatTextView(context).apply {
                    setText(R.string.sluiten)
                    textSize = 16f
                    setTextColor(context.getColor(R.color.wit))
                    setTypeface(Letters.tekst(context), Typeface.BOLD)
                    gravity = Gravity.CENTER
                    setOnClickListener { dialoog.dismiss() }
                }, LinearLayout.LayoutParams(LinearLayout.LayoutParams.MATCH_PARENT, BasisActivity.dp(context, 56)))
            })
            dialoog.show()
        }
    }

    /** Alleen wat er nu op het prikbord hangt ([paden]), blijft op het toestel staan. */
    fun ruimPrikbordOp(context: Context, paden: List<String?>) {
        val namen = paden.filterNotNull().map { it.substringAfterLast('/') }.toSet()
        val map = prikbordMap(context)
        scope.launch(Dispatchers.IO) { map.listFiles()?.filter { it.name.removeSuffix(".tmp") !in namen }?.forEach { it.delete() } }
    }
}
