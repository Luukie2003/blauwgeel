package nl.kantineblauwgeel.handterminal

import android.annotation.SuppressLint
import android.content.Context
import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Matrix
import android.graphics.Paint
import android.graphics.Rect
import android.view.GestureDetector
import android.view.MotionEvent
import android.view.ScaleGestureDetector
import android.view.View
import kotlin.math.ceil
import kotlin.math.floor

/** Een foto die je met twee vingers groter maakt en met één vinger verschuift; twee keer tikken zoomt in op die plek, en
 * de volgende keer weer uit. [uitsnede] is het stuk dat je ziet: zo snijd je een productfoto op maat ([vierkant]). */
@SuppressLint("ViewConstructor") // wordt alleen vanuit de code gemaakt
class ZoomFoto(context: Context, private val foto: Bitmap, private val vierkant: Boolean = false) : View(context) {

    private val verf = Paint(Paint.FILTER_BITMAP_FLAG)
    private val plaatsing = Matrix()
    private var zoom = 1f // 1: de hele foto past er net in
    private var links = 0f
    private var boven = 0f

    private val schaal get() = minOf(width / foto.width.toFloat(), height / foto.height.toFloat()) * zoom

    override fun onMeasure(breedte: Int, hoogte: Int) {
        if (!vierkant) return super.onMeasure(breedte, hoogte)
        val zijde = minOf(MeasureSpec.getSize(breedte), (resources.displayMetrics.heightPixels * 0.55f).toInt())
        setMeasuredDimension(zijde, zijde)
    }

    override fun onSizeChanged(w: Int, h: Int, oudW: Int, oudH: Int) = begrens()

    override fun onDraw(canvas: Canvas) {
        plaatsing.setScale(schaal, schaal)
        plaatsing.postTranslate(links, boven)
        canvas.drawBitmap(foto, plaatsing, verf)
    }

    /** Het stuk van de foto dat je nu ziet. */
    fun uitsnede() = Rect(
        floor(-links / schaal).toInt(), floor(-boven / schaal).toInt(),
        ceil((width - links) / schaal).toInt(), ceil((height - boven) / schaal).toInt(),
    ).apply { intersect(0, 0, foto.width, foto.height) }

    /** Nooit een lege rand terwijl er nog foto is; past hij er helemaal in, dan staat hij in het midden. */
    private fun begrens() {
        fun plek(nu: Float, vak: Int, maat: Float) = if (maat <= vak) (vak - maat) / 2 else nu.coerceIn(vak - maat, 0f)
        links = plek(links, width, foto.width * schaal)
        boven = plek(boven, height, foto.height * schaal)
        invalidate()
    }

    /** Naar [nieuw] keer zo groot als het hele beeld, met wat er onder ([x], [y]) ligt op zijn plek. */
    private fun zoomNaar(nieuw: Float, x: Float, y: Float) {
        val oud = schaal
        zoom = nieuw.coerceIn(1f, 5f)
        val factor = schaal / oud
        links = x - (x - links) * factor
        boven = y - (y - boven) * factor
        begrens()
    }

    private val knijpen = ScaleGestureDetector(context, object : ScaleGestureDetector.SimpleOnScaleGestureListener() {
        override fun onScale(d: ScaleGestureDetector): Boolean {
            zoomNaar(zoom * d.scaleFactor, d.focusX, d.focusY)
            return true
        }
    }).apply { isQuickScaleEnabled = false }

    private val vegen = GestureDetector(context, object : GestureDetector.SimpleOnGestureListener() {
        override fun onDown(e: MotionEvent) = true

        override fun onScroll(e1: MotionEvent?, e2: MotionEvent, dx: Float, dy: Float): Boolean {
            links -= dx
            boven -= dy
            begrens()
            return true
        }

        override fun onDoubleTap(e: MotionEvent): Boolean {
            zoomNaar(if (zoom > 1.1f) 1f else 2f, e.x, e.y)
            return true
        }
    })

    @SuppressLint("ClickableViewAccessibility") // zoomen is een extra: de foto staat er al helemaal
    override fun onTouchEvent(e: MotionEvent): Boolean {
        parent?.requestDisallowInterceptTouchEvent(true)
        knijpen.onTouchEvent(e)
        vegen.onTouchEvent(e)
        return true
    }
}
