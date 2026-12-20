package nl.kantineblauwgeel.handterminal

import android.app.PendingIntent
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.pm.PackageInstaller
import android.net.Uri
import android.os.Build
import android.provider.Settings
import android.widget.Toast
import androidx.core.content.IntentCompat
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.withContext
import org.json.JSONObject
import java.io.File
import java.io.IOException
import java.net.HttpURLConnection
import java.security.MessageDigest

/** De app werkt zichzelf bij (3.4.0). Bij het live zetten van de site gaat de nieuwste versie van de app mee naar de
 * server (app_updates.py daar); het startscherm toont dan "Tik om bij te werken". Een tik haalt hem op met de eigen
 * inlog, controleert de grootte en de sha256 en geeft hem aan Android, dat zelf nog vraagt of hij geïnstalleerd mag
 * worden. Daarna start de app vanzelf weer ([herstart]). Alleen op de handterminal: de tablet krijgt geen download. */
object Bijwerken {

    class Download(val versie: String, val code: Int, val grootte: Long, val sha256: String)

    private const val VOORKEUREN = "bijwerken"
    private const val HERSTART_SINDS = "herstart_sinds"
    private const val HERSTART_HOOGUIT_MS = 30 * 60_000L

    /** De download uit /api/app/start ("app_download"), als die nieuwer is dan deze app; anders null. */
    fun nieuwer(json: JSONObject?): Download? {
        if (json == null || App.isTablet) return null
        val d = Download(json.optString("versie"), json.optInt("code"), json.optLong("grootte"), json.optString("sha256"))
        return d.takeIf { it.code > BuildConfig.VERSION_CODE && it.grootte > 0 && it.sha256.length == 64 }
    }

    /** Vanaf Android 8 moet deze app eerst apps mogen installeren (één keer, in de instellingen van het toestel). */
    fun magInstalleren(context: Context) = Build.VERSION.SDK_INT < 26 || context.packageManager.canRequestPackageInstalls()

    fun naarToestemming(context: Context) {
        context.startActivity(Intent(Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES, Uri.parse("package:${context.packageName}")))
    }

    /** Haalt de nieuwe versie op in de cache van de app en controleert hem; [voortgang] krijgt het percentage (op de
     * hoofdthread). Gooit een [Api.Fout] als het niet lukt. */
    suspend fun haalOp(context: Context, d: Download, voortgang: (Int) -> Unit): File = withContext(Dispatchers.IO) {
        val map = File(context.cacheDir, VOORKEUREN).apply { mkdirs() }
        map.listFiles()?.forEach { it.delete() }  // een vorige poging
        val apk = File(map, "handterminal-${d.versie}.apk")
        Sessie.laad(context)
        val verbinding = try {
            Beveiliging.open(context, Instellingen(context).basisUrl + "/api/app/download/handterminal.apk")
        } catch (e: IOException) {
            throw geenVerbinding()
        }
        try {
            verbinding.connectTimeout = 10_000
            verbinding.readTimeout = 30_000
            verbinding.instanceFollowRedirects = false
            verbinding.setRequestProperty("User-Agent", Api.userAgent)
            Sessie.cookieKop().takeIf { it.isNotEmpty() }?.let { verbinding.setRequestProperty("Cookie", it) }
            when (val status = verbinding.responseCode) {
                HttpURLConnection.HTTP_OK -> {}
                HttpURLConnection.HTTP_UNAUTHORIZED -> throw Api.Fout(Api.Soort.NIET_INGELOGD, context.getString(R.string.uitgelogd_sessie))
                HttpURLConnection.HTTP_NOT_FOUND -> throw Api.Fout(Api.Soort.NIET_GEVONDEN, context.getString(R.string.bijwerken_weg))
                else -> throw Api.Fout(Api.Soort.SERVER, context.getString(R.string.bijwerken_mislukt, "fout $status"))
            }
            val sha = MessageDigest.getInstance("SHA-256")
            var binnen = 0L
            var getoond = -1
            verbinding.inputStream.use { invoer ->
                apk.outputStream().use { uitvoer ->
                    val buffer = ByteArray(64 * 1024)
                    while (true) {
                        ensureActive()  // Annuleren in het venster
                        val n = invoer.read(buffer)
                        if (n < 0) break
                        uitvoer.write(buffer, 0, n)
                        sha.update(buffer, 0, n)
                        binnen += n
                        if (binnen > d.grootte) break
                        val procent = (binnen * 100 / d.grootte).toInt()
                        if (procent != getoond) {
                            getoond = procent
                            withContext(Dispatchers.Main) { voortgang(procent) }
                        }
                    }
                }
            }
            val hex = sha.digest().joinToString("") { "%02x".format(it) }
            if (binnen != d.grootte || hex != d.sha256) {
                apk.delete()
                throw Api.Fout(Api.Soort.SERVER, context.getString(R.string.bijwerken_kapot))
            }
            apk
        } catch (e: IOException) {
            apk.delete()
            throw geenVerbinding()
        } finally {
            verbinding.disconnect()
        }
    }

    private fun geenVerbinding() = Api.Fout(Api.Soort.GEEN_VERBINDING, "Geen verbinding met de website. Controleer de wifi.")

    /** Geeft de nieuwe versie aan Android. Android vraagt daarna zelf of hij geïnstalleerd mag worden (zie
     * [BijwerkenOntvanger]); na het installeren start de app weer. Gooit een [Api.Fout] als het niet lukt. */
    suspend fun installeer(context: Context, apk: File) = withContext(Dispatchers.IO) {
        val installer = context.packageManager.packageInstaller
        // Een vorige poging die bleef hangen (bijvoorbeeld 'Installatie geblokkeerd' weggetikt op Android 6): weg ermee.
        for (oud in installer.mySessions) {
            try {
                installer.abandonSession(oud.sessionId)
            } catch (_: Exception) {
            }
        }
        val sessieId = try {
            installer.createSession(PackageInstaller.SessionParams(PackageInstaller.SessionParams.MODE_FULL_INSTALL).apply {
                setAppPackageName(context.packageName)
            })
        } catch (e: Exception) {
            throw Api.Fout(Api.Soort.SERVER, context.getString(R.string.bijwerken_mislukt, e.message ?: e.javaClass.simpleName))
        }
        try {
            installer.openSession(sessieId).use { sessie ->
                sessie.openWrite("app.apk", 0, apk.length()).use { uitvoer ->
                    apk.inputStream().use { it.copyTo(uitvoer) }
                    sessie.fsync(uitvoer)
                }
                voorkeuren(context).edit().putLong(HERSTART_SINDS, System.currentTimeMillis()).commit()
                val terug = Intent(context, BijwerkenOntvanger::class.java)
                // Android vult de uitkomst in: vanaf Android 12 moet dat er expliciet bij (bij een expliciete intent mag het).
                val vlaggen = PendingIntent.FLAG_UPDATE_CURRENT or (if (Build.VERSION.SDK_INT >= 31) PendingIntent.FLAG_MUTABLE else 0)
                sessie.commit(PendingIntent.getBroadcast(context, sessieId, terug, vlaggen).intentSender)
            }
        } catch (e: Exception) {
            try {
                installer.abandonSession(sessieId)
            } catch (_: Exception) {
            }
            wisHerstart(context)
            throw Api.Fout(Api.Soort.SERVER, context.getString(R.string.bijwerken_mislukt, e.message ?: e.javaClass.simpleName))
        }
    }

    private fun voorkeuren(context: Context) = context.getSharedPreferences(VOORKEUREN, Context.MODE_PRIVATE)

    fun wisHerstart(context: Context) {
        voorkeuren(context).edit().remove(HERSTART_SINDS).commit()
    }

    /** Na het bijwerken (de nieuwe versie draait al): de app weer openen, als hij zichzelf net heeft bijgewerkt. Zowel
     * de uitkomst van de installatie als MY_PACKAGE_REPLACED komen hier; alleen de eerste opent de app. */
    fun herstart(context: Context) {
        val sinds = voorkeuren(context).getLong(HERSTART_SINDS, 0L)
        if (sinds == 0L) return
        wisHerstart(context)
        File(context.cacheDir, VOORKEUREN).listFiles()?.forEach { it.delete() }
        if (System.currentTimeMillis() - sinds > HERSTART_HOOGUIT_MS) return
        context.packageManager.getLaunchIntentForPackage(context.packageName)?.let {
            context.startActivity(it.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TASK))
        }
    }
}

/** De uitkomst van het installeren (zie [Bijwerken.installeer]). Niet exported: alleen Android, namens deze app. */
class BijwerkenOntvanger : BroadcastReceiver() {
    override fun onReceive(context: Context, intent: Intent) {
        when (intent.getIntExtra(PackageInstaller.EXTRA_STATUS, PackageInstaller.STATUS_FAILURE)) {
            PackageInstaller.STATUS_PENDING_USER_ACTION ->
                IntentCompat.getParcelableExtra(intent, Intent.EXTRA_INTENT, Intent::class.java)?.let {
                    context.startActivity(it.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK))
                }
            PackageInstaller.STATUS_SUCCESS -> Bijwerken.herstart(context)
            PackageInstaller.STATUS_FAILURE_ABORTED -> {
                Bijwerken.wisHerstart(context)
                Toast.makeText(context, R.string.bijwerken_afgebroken, Toast.LENGTH_LONG).show()
            }
            else -> {
                Bijwerken.wisHerstart(context)
                val reden = intent.getStringExtra(PackageInstaller.EXTRA_STATUS_MESSAGE) ?: "?"
                Toast.makeText(context, context.getString(R.string.bijwerken_mislukt, reden), Toast.LENGTH_LONG).show()
            }
        }
    }
}
