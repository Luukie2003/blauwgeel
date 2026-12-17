package nl.kantineblauwgeel.handterminal

import android.content.Context
import android.content.Intent
import android.graphics.Paint
import android.os.Bundle
import android.widget.LinearLayout
import android.widget.TextView
import nl.kantineblauwgeel.handterminal.databinding.ActivityLijstBinding
import org.json.JSONObject

/** Uitverkocht op de tv: de producten op het prijzenscherm, per groep zoals op de tv. Tik een product aan en het staat
 * op de tv als uitverkocht (doorgestreept, met de melding "Uitverkocht" over het scherm); nog een keer tikken en het is
 * weer te koop. Het scherm wacht niet op de site: een tik staat er meteen en gaat op de achtergrond mee (zie Uitverkocht).
 * Raakt de voorraad niet, net als de knop op de site (routes/app_api_meer.py). */
class UitverkochtActivity : BasisActivity(), Uitverkocht.Luisteraar {

    private lateinit var b: ActivityLijstBinding
    private var data: JSONObject? = null

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        b = ActivityLijstBinding.inflate(layoutInflater)
        setContentView(b.root)
        richtBalkIn(b.balk, getString(R.string.uitverkocht_titel))
        b.verversen.setColorSchemeResources(R.color.blauw_donker)
        b.verversen.setOnRefreshListener { laad() }
    }

    override fun onResume() {
        super.onResume()
        Uitverkocht.luister(this)
        if (Sessie.isIngelogd(this)) ververs()
    }

    override fun onPause() {
        Uitverkocht.stopLuisteren(this)
        super.onPause()
    }

    override fun weerVerbonden() = ververs()

    private fun ververs() {
        Uitverkocht.probeer(this)
        laad()
    }

    private fun laad() {
        val begonnen = Uitverkocht.ronde
        bezig {
            try {
                val antwoord = Api.getJson(this, "/api/app/prijzenscherm")
                // Is er intussen iets doorgegeven, dan staat er al een nieuwere stand.
                if (begonnen == Uitverkocht.ronde || data == null) {
                    data = antwoord
                    toon()
                }
            } finally {
                b.verversen.isRefreshing = false
            }
        }
    }

    override fun uitverkochtGewijzigd(antwoord: JSONObject?) {
        if (antwoord != null) data = antwoord
        toon()
    }

    override fun uitverkochtMislukt(fout: Api.Fout) = toonFout(fout)

    /** Zo staat het product er straks op: wat je net aantikte, en anders wat de site weet. */
    private fun staatUit(p: JSONObject) = Uitverkocht.onderweg(p.getInt("id")) ?: p.optBoolean("uitverkocht")

    private fun toon() {
        val groepen = (data ?: return).optJSONArray("groepen")?.objecten().orEmpty()
        val inhoud = b.inhoud
        inhoud.removeAllViews()
        val uitverkocht = groepen.sumOf { g -> g.optJSONArray("producten")?.objecten().orEmpty().count { staatUit(it) } }
        zetBalkSub(if (uitverkocht > 0) resources.getQuantityString(R.plurals.n_uitverkocht, uitverkocht, uitverkocht) else null)
        // Altijd even hoog, net als de regels hieronder: zo verspringt er niets onder je vinger als je snel doortikt.
        Lijst.tekst(inhoud, getString(if (Uitverkocht.wacht) R.string.uitverkocht_wacht else R.string.uitverkocht_uitleg), grootte = 12f).apply {
            minLines = 3
            if (Uitverkocht.wacht) setTextColor(getColor(R.color.rood))
            setPadding(dp(context, 4), dp(context, 10), dp(context, 4), 0)
        }
        if (groepen.isEmpty()) return Lijst.leeg(inhoud, getString(R.string.uitverkocht_leeg))
        for (groep in groepen) {
            Lijst.kop(inhoud, groep.optString("naam"))
            val kaart = Lijst.kaart(inhoud)
            groep.optJSONArray("producten")?.objecten()?.forEach { p -> regel(kaart, p) }
        }
    }

    private fun regel(kaart: LinearLayout, p: JSONObject) {
        val id = p.getInt("id")
        val uit = staatUit(p)
        val onderweg = Uitverkocht.onderweg(id) != null  // grijs met puntjes tot de site het heeft
        val stand = getString(if (uit) R.string.uitverkocht_kort else R.string.te_koop)
        val regel = Lijst.regel(
            kaart, p.optString("naam"),
            rechts = if (onderweg) "$stand…" else stand,
            rechtsKleur = if (onderweg) R.color.tekst_zacht else if (uit) R.color.rood else R.color.groen,
        ) {
            tril(60)
            Uitverkocht.zet(this, id, !uit)
        }
        if (uit) ((regel.getChildAt(0) as LinearLayout).getChildAt(0) as TextView).paintFlags = Paint.STRIKE_THRU_TEXT_FLAG
    }

    companion object {
        fun open(context: Context) = context.startActivity(Intent(context, UitverkochtActivity::class.java))
    }
}
