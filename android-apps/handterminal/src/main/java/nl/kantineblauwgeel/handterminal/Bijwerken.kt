package nl.kantineblauwgeel.handterminal

import android.content.ActivityNotFoundException
import android.content.Context
import android.content.Intent
import android.net.Uri
import org.json.JSONObject

/** Bijwerken zonder de Drive (3.4.1). Bij het live zetten van de site gaat de nieuwste versie van de app mee naar de
 * server (app_updates.py daar); het startscherm toont dan "Tik hier om bij te werken". Een tik vraagt de site om een
 * downloadlink die een half uur werkt en opent die in de browser. Die downloadt de nieuwe versie; een tik op de download
 * en Android vraagt zelf of hij geïnstalleerd mag worden.
 *
 * Niet zelf installeren: 3.4.0 deed dat (met de toestemming REQUEST_INSTALL_PACKAGES) en Google Play Protect blokkeerde
 * die versie op de Zebra als schadelijk. Een app van buiten de Play Store die zelf apps installeert, lijkt voor Google op
 * malware. Alleen op de handterminal: de tablet krijgt geen download. */
object Bijwerken {

    class Download(val versie: String, val code: Int)

    /** De download uit /api/app/start ("app_download"), als die nieuwer is dan deze app; anders null. */
    fun nieuwer(json: JSONObject?): Download? {
        if (json == null || App.isTablet) return null
        val d = Download(json.optString("versie"), json.optInt("code"))
        return d.takeIf { it.code > BuildConfig.VERSION_CODE && it.versie.isNotEmpty() }
    }

    /** Een downloadlink van de site (een half uur geldig), voor de browser. Gooit een [Api.Fout] als het niet lukt. */
    suspend fun link(context: Context): String {
        val pad = Api.getJson(context, "/api/app/download/handterminal/link").optString("pad")
        if (!pad.startsWith("/")) throw Api.Fout(Api.Soort.SERVER, context.getString(R.string.bijwerken_weg))
        return Instellingen(context).basisUrl + pad
    }

    /** Opent [url] in de browser van het toestel; false als er geen browser is. */
    fun inDeBrowser(context: Context, url: String): Boolean = try {
        context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)).addCategory(Intent.CATEGORY_BROWSABLE))
        true
    } catch (e: ActivityNotFoundException) {
        false
    }
}
