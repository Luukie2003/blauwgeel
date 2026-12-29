package nl.kantineblauwgeel.handterminal

import android.content.ActivityNotFoundException
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import android.graphics.Matrix
import android.graphics.Rect
import android.media.ExifInterface
import android.util.Base64
import androidx.activity.result.contract.ActivityResultContracts
import androidx.core.content.FileProvider
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import java.io.ByteArrayOutputStream
import java.io.File

/** Een foto maken met de camera-app van het toestel; zelf heeft deze app geen cameratoestemming nodig. Maak hem aan als
 * eigenschap van het scherm: Android kan het scherm weggooien zolang de camera open is, en geeft de foto dan aan het
 * nieuwe scherm ([gemaakt] komt na onCreate). De foto blijft op het toestel staan tot [wis]. */
class Camera(private val scherm: BasisActivity, naam: String, private val gemaakt: () -> Unit) {

    private val map by lazy { File(scherm.cacheDir, "camera").apply { mkdirs() } }
    private val bestand by lazy { File(map, "$naam.jpg") }
    /** Hier schrijft de camera-app in: ga je terug zonder foto, dan is de vorige er nog. */
    private val nieuw by lazy { File(map, "$naam-nieuw.jpg") }

    private val camera = scherm.registerForActivityResult(ActivityResultContracts.TakePicture()) { gelukt ->
        if (gelukt && nieuw.length() > 0 && nieuw.renameTo(bestand)) gemaakt() else nieuw.delete()
    }

    val heeftFoto: Boolean get() = bestand.length() > 0

    fun open() {
        scherm.activiteit(direct = true) // vanaf nu telt de tijd voor het automatisch uitloggen
        nieuw.delete()
        try {
            camera.launch(FileProvider.getUriForFile(scherm, "${scherm.packageName}.camera", nieuw))
        } catch (e: ActivityNotFoundException) {
            scherm.melding(scherm.getString(R.string.geen_camera), lang = true)
        }
    }

    fun wis() {
        bestand.delete()
        nieuw.delete()
    }

    /** De foto rechtop, niet groter ingelezen dan nodig om [grens] px te halen. Null als hij niet te lezen is. */
    suspend fun lees(grens: Int): Bitmap? = withContext(Dispatchers.IO) {
        try {
            val foto = Fotos.lees(bestand, grens) ?: return@withContext null
            val graden = when (ExifInterface(bestand.path).getAttributeInt(ExifInterface.TAG_ORIENTATION, 0)) {
                ExifInterface.ORIENTATION_ROTATE_90 -> 90f
                ExifInterface.ORIENTATION_ROTATE_180 -> 180f
                ExifInterface.ORIENTATION_ROTATE_270 -> 270f
                else -> return@withContext foto
            }
            Bitmap.createBitmap(foto, 0, 0, foto.width, foto.height, Matrix().apply { setRotate(graden) }, true)
        } catch (e: Exception) {
            null
        }
    }

    companion object {
        /** [foto], of alleen het stuk [uitsnede], als JPEG van hooguit [grens] px: zo gaat hij mee naar de site. */
        suspend fun base64(foto: Bitmap, grens: Int, uitsnede: Rect = Rect(0, 0, foto.width, foto.height)): String =
            withContext(Dispatchers.Default) {
                val schaal = minOf(1f, grens / maxOf(uitsnede.width(), uitsnede.height()).toFloat())
                val stuk = Bitmap.createBitmap(foto, uitsnede.left, uitsnede.top, uitsnede.width(), uitsnede.height(),
                    Matrix().apply { setScale(schaal, schaal) }, true)
                val jpeg = ByteArrayOutputStream()
                stuk.compress(Bitmap.CompressFormat.JPEG, 85, jpeg)
                Base64.encodeToString(jpeg.toByteArray(), Base64.NO_WRAP)
            }
    }
}
