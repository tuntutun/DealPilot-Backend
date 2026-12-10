package com.dealpilot.mobile

import ai.onnxruntime.OrtEnvironment
import ai.onnxruntime.OrtSession
import android.content.Context
import android.graphics.Bitmap
import org.json.JSONArray
import org.json.JSONObject

/**
 * The app's OCR engine: PP-OCRv6 tiny from assets/ppocr. On the 0.5.107 real
 * tasks it had 0 known misread lines where ML Kit had 62; callers fall back to
 * ML Kit only when this throws (model load or inference failure).
 */
class PaddleOcrRuntime(private val context: Context) {
    private val engine by lazy {
        // Measured on the Mi 10: detection uses 4 intra-op threads; line crops are
        // small, so 4 single-threaded recognitions in parallel are faster (0.80 -> 0.41 s/page).
        val env = OrtEnvironment.getEnvironment()
        val detOptions = OrtSession.SessionOptions().apply { setIntraOpNumThreads(4) }
        val recOptions = OrtSession.SessionOptions().apply { setIntraOpNumThreads(1) }
        fun asset(name: String) = context.assets.open("ppocr/$name").use { it.readBytes() }
        PaddleOcr(env, env.createSession(asset("v6_tiny_det.onnx"), detOptions), env.createSession(asset("v6_tiny_rec.onnx"), recOptions),
            asset("v6_tiny_dict.txt").toString(Charsets.UTF_8).split("\n").dropLast(1), recWorkers = 4)
    }

    /** Same record shape as the former ML Kit lines: {text, bounds:[l,t,r,b]}. */
    fun records(bitmap: Bitmap): JSONArray {
        val source = if (bitmap.config == Bitmap.Config.ARGB_8888) bitmap else bitmap.copy(Bitmap.Config.ARGB_8888, false)
        try {
            val pixels = IntArray(source.width * source.height)
            source.getPixels(pixels, 0, source.width, 0, 0, source.width, source.height)
            val records = JSONArray()
            engine.read(pixels, source.width, source.height).forEach {
                records.put(JSONObject().put("text", it.text).put("bounds", JSONArray(it.bounds.toList())))
            }
            return records
        } finally { if (source !== bitmap) source.recycle() }
    }
}
