package nl.kantineblauwgeel.handterminal

import android.content.Context
import android.os.SystemClock
import android.widget.Toast
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.launch
import kotlinx.coroutines.withTimeoutOrNull
import org.json.JSONObject

/** Uitverkocht op de tv zetten zonder te wachten (3.3.0). Een tik staat meteen op het scherm en gaat op de achtergrond naar
 * de site, ook als je intussen in een ander scherm verder gaat. Tik je er een paar achter elkaar aan, dan gaat alles wat
 * klaarstaat in één keer mee (POST /api/app/uitverkocht), nooit twee verzoeken door elkaar.
 *
 * Zonder verbinding blijft een tik klaarstaan en probeert de app het vanzelf opnieuw; het scherm zegt dan dat het nog niet
 * op de tv staat. Na een half uur vervalt hij: wat je toen zag, klopt dan vaak al niet meer. Alles op de hoofdthread. */
object Uitverkocht {

    interface Luisteraar {
        /** Er is iets aangetikt of doorgegeven. [antwoord]: het hele prijzenscherm zoals de site het nu heeft, na het doorgeven. */
        fun uitverkochtGewijzigd(antwoord: JSONObject?)

        /** Dit neemt de site niet aan (geen toegang, of uitgelogd). */
        fun uitverkochtMislukt(fout: Api.Fout)
    }

    private class Tik(val uit: Boolean, val om: Long)

    private const val VERVALT_NA_MS = 30 * 60_000L
    private const val HOOGSTE_PAUZE_MS = 30_000L

    private val ruimte = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    private val tikken = LinkedHashMap<Int, Tik>()
    private val luisteraars = mutableSetOf<Luisteraar>()
    private val wekker = Channel<Unit>(Channel.CONFLATED)
    private var versturen: Job? = null

    /** Er staat iets klaar dat door een storing nog niet is aangekomen. */
    var wacht = false
        private set

    /** Telt op zodra de site iets heeft aangenomen: wie daarvóór begon met ophalen, heeft een oude stand in handen. */
    var ronde = 0
        private set

    /** Wat er voor dit product is aangetikt en nog onderweg is (true = uitverkocht), of null als er niets klaarstaat. */
    fun onderweg(productId: Int): Boolean? = tikken[productId]?.uit

    /** Hoeveel er nog klaarstaat. */
    val aantal get() = tikken.size

    fun luister(wie: Luisteraar) {
        luisteraars += wie
    }

    fun stopLuisteren(wie: Luisteraar) {
        luisteraars -= wie
    }

    fun zet(context: Context, productId: Int, uit: Boolean) {
        tikken[productId] = Tik(uit, SystemClock.elapsedRealtime())
        luisteraars.toList().forEach { it.uitverkochtGewijzigd(null) }
        verstuur(context.applicationContext)
    }

    /** Weer verbinding, of weer ingelogd: wat er nog klaarstaat nu doorgeven in plaats van na de pauze. */
    fun probeer(context: Context) {
        if (tikken.isEmpty()) return
        wekker.trySend(Unit)
        verstuur(context.applicationContext)
    }

    private fun verstuur(context: Context) {
        if (versturen?.isActive == true) return
        versturen = ruimte.launch {
            var mislukt = 0
            while (true) {
                val grens = SystemClock.elapsedRealtime() - VERVALT_NA_MS
                tikken.values.removeAll { it.om < grens }
                val mee = tikken.toMap()
                if (mee.isEmpty()) break
                val producten = JSONObject()
                mee.forEach { (id, tik) -> producten.put(id.toString(), tik.uit) }
                try {
                    val antwoord = Api.post(context, "/api/app/uitverkocht", JSONObject().put("producten", producten))
                    klaar(mee)
                    mislukt = 0
                    wacht = false
                    ronde++
                    luisteraars.toList().forEach { it.uitverkochtGewijzigd(antwoord) }
                } catch (f: Api.Fout) {
                    if (f.tijdelijk) {
                        wacht = true
                        luisteraars.toList().forEach { it.uitverkochtGewijzigd(null) }
                        mislukt++
                        withTimeoutOrNull(minOf(HOOGSTE_PAUZE_MS, 1_500L * mislukt)) { wekker.receive() }
                        continue
                    }
                    // Uitgelogd of de noodstop: het blijft klaarstaan tot er weer iemand is ingelogd. Al het andere vervalt.
                    val later = f.soort == Api.Soort.NIET_INGELOGD || f.soort == Api.Soort.NOODSTOP
                    wacht = later
                    if (!later) klaar(mee)
                    if (luisteraars.isEmpty() && !later) Toast.makeText(context, f.message, Toast.LENGTH_LONG).show()
                    luisteraars.toList().forEach {
                        it.uitverkochtGewijzigd(null)
                        it.uitverkochtMislukt(f)
                    }
                    if (later) break
                }
            }
            if (tikken.isEmpty() && wacht) {
                wacht = false
                luisteraars.toList().forEach { it.uitverkochtGewijzigd(null) }
            }
        }
    }

    /** Doorgegeven, behalve wat intussen weer anders is aangetikt: dat gaat de volgende ronde mee. */
    private fun klaar(mee: Map<Int, Tik>) = mee.forEach { (id, tik) -> if (tikken[id] === tik) tikken.remove(id) }
}
