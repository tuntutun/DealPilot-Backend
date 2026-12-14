package com.dealpilot.mobile

import android.content.Context
import android.graphics.Bitmap
import android.graphics.BitmapFactory
import com.google.android.gms.tasks.Tasks
import com.google.mlkit.vision.common.InputImage
import com.google.mlkit.vision.text.TextRecognition
import com.google.mlkit.vision.text.chinese.ChineseTextRecognizerOptions
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.runBlocking
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject
import java.util.concurrent.TimeUnit

/**
 * The phone's eyes and hands. The kernel runs on the DealPilot server and sends
 * these requests through [RemotePhoneLink]; model calls and their keys stay on the
 * server and never reach this class.
 */
class NativeBridge(private val context: Context) {
    private val recognizer by lazy { TextRecognition.getClient(ChineseTextRecognizerOptions.Builder().build()) }
    private val paddleOcr by lazy { PaddleOcrRuntime(context) }
    /** Engine of the last [imageText] call, reported with "ocr" results. */
    @Volatile var lastOcrEngine = "ppocr_v6_tiny"
    @Volatile var owner = "NONE"
    @Volatile var ownerTask: String? = null
    fun request(method: String, payload: String): String = try {
        val input = JSONObject(payload)
        when (method) {
            "phone_info", "info" -> phoneInfo()
            "owner" -> {
                owner = input.getString("owner"); ownerTask = input.optString("task_id").takeIf { it != "null" && it.isNotBlank() }
                JSONObject().put("ok", true)
            }
            // Model calls are cancelled on the server; nothing is in flight here.
            "cancel" -> JSONObject().put("ok", true)
            "quick_shopping" -> runBlocking { withContext(Dispatchers.Main) {
                PhoneAccessibilityService.instance?.quick?.request(input)
                    ?: JSONObject().put("protocol", 1).put("ok", false).put("error", "accessibility")
                        .put("message", "请先开启 DealPilot 手机端屏幕辅助")
            } }
            "state" -> runBlocking { withContext(Dispatchers.Main) { phone().state(input.optBoolean("window_only", false)) } }
            "guided_state" -> runBlocking { withContext(Dispatchers.Main) { phone().readGuidedState(input.getString("platform"), searchObservation = input.optString("surface") == "search") } }
            "guided_picture" -> runBlocking { withContext(Dispatchers.Main) {
                if (owner != "AGENT" || ownerTask != input.getString("task_id")) JSONObject().put("ok", false).put("error", "manual_owner")
                else if (input.optString("surface")=="offer_readonly" &&
                    !Regex("[a-f0-9]{32}").matches(input.optString("readonly_offer_handoff")))
                    JSONObject().put("ok",false).put("error","readonly_offer_handoff_required")
                else phone().observe(input.getString("path"), input.getString("platform"), input.getString("task_id"),input.getJSONObject("expected"),
                    cartHandoff = input.optString("surface") in setOf("open_cart","read_cart","reread_cart","picture_cart","refresh"),
                    confirmedCart = input.optString("surface") == "picture_cart", selectedSku = input.optString("surface") == "add_selected",
                    readonlyOfferHandoff = input.optString("readonly_offer_handoff").takeIf { input.optString("surface")=="offer_readonly" })
            } }
            "observe" -> runBlocking { withContext(Dispatchers.Main) { phone().observe(input.getString("path")) } }
            "execute" -> runBlocking { withContext(Dispatchers.Main) { phone().execute(input, owner, ownerTask) } }
            "add_selected_sku" -> runBlocking { withContext(Dispatchers.Main) { phone().execute(input, owner, ownerTask, selectedSku = true) } }
            "bind_selected_sku" -> runBlocking { withContext(Dispatchers.Main) { phone().bindSelectedSku(input, owner, ownerTask) } }
            "restore_shop" -> runBlocking { withContext(Dispatchers.Main) { phone().restoreShop(input.optString("platform")) } }
            "show_task" -> runBlocking { withContext(Dispatchers.Main) { phone().showTask(input.getString("task_id")) } }
            "ocr" -> ocr(input.getString("path"))
            "cart_offer_ocr" -> cartOfferOcr(input.getString("path"), input.getString("package"))
            else -> error("Unknown mobile bridge operation")
        }.toString()
    } catch (failure: Exception) {
        JSONObject().put("ok", false).put("error", "MOBILE_${failure.javaClass.simpleName.uppercase()}")
            .put("error_kind", JSONObject.NULL)
            .put("message", (failure.message ?: "手机端操作暂不可用").replace(Regex("sk-[A-Za-z0-9_-]+"), "[REDACTED]").take(400)).toString()
    }
    fun phoneInfo(): JSONObject = JSONObject().put("ok", true).put("device_model", android.os.Build.MODEL)
        .put("accessibility", PhoneAccessibilityService.instance != null)
        .put("accessibility_setup", AccessibilitySetup.inspect(context))
    private fun phone() = PhoneAccessibilityService.instance ?: error("请在手机设置中开启 DealPilot 手机端屏幕辅助")
    internal fun imageText(bitmap: Bitmap): JSONArray {
        try {
            return paddleOcr.records(bitmap).also { lastOcrEngine = "ppocr_v6_tiny" }
        } catch (failure: Throwable) {
            android.util.Log.w("DealPilotOcr", "PP-OCR failed, using ML Kit", failure)
        }
        lastOcrEngine = "android_mlkit_chinese"
        val result = Tasks.await(recognizer.process(InputImage.fromBitmap(bitmap, 0)), 8, TimeUnit.SECONDS)
        val records = JSONArray()
        for (block in result.textBlocks) for (line in block.lines) {
            val bounds = line.boundingBox ?: continue
            records.put(JSONObject().put("text", line.text).put("bounds", JSONArray(listOf(bounds.left, bounds.top, bounds.right, bounds.bottom))))
        }
        return records
    }
    private fun ocr(path: String): JSONObject {
        val bitmap = BitmapFactory.decodeFile(path) ?: error("截图不可读")
        try {
            val records = imageText(bitmap)
            return JSONObject().put("ok", true).put("records", records).put("width", bitmap.width).put("height", bitmap.height)
                .put("engine", lastOcrEngine)
        } finally { bitmap.recycle() }
    }
    private fun cartOfferOcr(path: String, packageName: String): JSONObject {
        val bitmap = BitmapFactory.decodeFile(path) ?: error("截图不可读")
        try { return cartOfferText(bitmap, packageName) } finally { bitmap.recycle() }
    }

    /** The host and the final saved/fresh click guard share this exact OCR path. */
    internal fun cartOfferText(bitmap: Bitmap, packageName: String): JSONObject {
        val original = imageText(bitmap)
        val diagnostic = JSONObject().put("used", false).put("bounds", JSONObject.NULL).put("scale", 1)
        fun result(rows: JSONArray, reason: String) = JSONObject().put("ok", true).put("records", rows)
            .put("width", bitmap.width).put("height", bitmap.height)
            .put("footer_ocr", diagnostic.put("reason", reason))
        if (CartOfferEntry.find(original, bitmap.width, bitmap.height, packageName) != null)
            return result(original, "full_image_entry_found")
        val decision = CartOfferEntry.footerCrop(original, bitmap.width, bitmap.height, packageName)
        val plan = decision.crop ?: return result(original, decision.reason)
        diagnostic.put("used", true).put("bounds", JSONArray(plan.bounds)).put("scale", plan.scale)
        val bounds = plan.bounds
        val crop = Bitmap.createBitmap(bitmap, bounds[0], bounds[1], bounds[2]-bounds[0], bounds[3]-bounds[1])
        try {
            val enlarged = Bitmap.createScaledBitmap(crop, crop.width*plan.scale, crop.height*plan.scale, true)
            try {
                val combined = CartOfferEntry.mergeFooter(original, imageText(enlarged), plan, bitmap.width, bitmap.height)
                return result(combined, "refined_" + CartOfferEntry.inspect(combined, bitmap.width, bitmap.height, packageName).reason)
            } finally { if (enlarged !== crop) enlarged.recycle() }
        } catch (failure: Exception) {
            diagnostic.put("error_kind", failure.javaClass.simpleName)
            return result(original, "crop_ocr_failed")
        } finally { if (crop !== bitmap) crop.recycle() }
    }
}
