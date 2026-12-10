package com.dealpilot.mobile

import ai.onnxruntime.OrtEnvironment
import ai.onnxruntime.OrtSession
import android.content.Context
import android.graphics.BitmapFactory
import android.util.Log
import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.util.concurrent.ArrayBlockingQueue
import java.util.concurrent.ThreadPoolExecutor
import java.util.concurrent.TimeUnit

/**
 * Shadow run of PP-OCRv6 tiny next to ML Kit. It never changes what the flow
 * uses: each screenshot is read again on one background thread and the result
 * is written beside it as ppocr-<name>.json for offline comparison. When the
 * queue is busy a screenshot is simply skipped.
 */
class PaddleOcrShadow(private val context: Context) {
    private val executor = ThreadPoolExecutor(1, 1, 0, TimeUnit.SECONDS, ArrayBlockingQueue(2), ThreadPoolExecutor.DiscardPolicy())
    private val engine by lazy {
        val env = OrtEnvironment.getEnvironment()
        // Measured on the Mi 10: detection uses 4 intra-op threads; line crops are
        // small, so 4 single-threaded recognitions in parallel are faster (0.80 -> 0.41 s/page).
        val detOptions = OrtSession.SessionOptions().apply { setIntraOpNumThreads(4) }
        val recOptions = OrtSession.SessionOptions().apply { setIntraOpNumThreads(1) }
        fun asset(name: String) = context.assets.open("ppocr/$name").use { it.readBytes() }
        PaddleOcr(env, env.createSession(asset("v6_tiny_det.onnx"), detOptions), env.createSession(asset("v6_tiny_rec.onnx"), recOptions),
            asset("v6_tiny_dict.txt").toString(Charsets.UTF_8).split("\n").dropLast(1), recWorkers = 4)
    }

    fun submit(path: String, mlkitMs: Long) {
        executor.execute {
            val source = File(path)
            val target = File(source.parentFile, "ppocr-" + source.nameWithoutExtension.removePrefix("screen-") + ".json")
            val result = JSONObject().put("engine", "ppocr_v6_tiny").put("mlkit_ms", mlkitMs)
            try {
                val bitmap = BitmapFactory.decodeFile(path) ?: error("截图不可读")
                val pixels = IntArray(bitmap.width * bitmap.height)
                bitmap.getPixels(pixels, 0, bitmap.width, 0, 0, bitmap.width, bitmap.height)
                val width = bitmap.width; val height = bitmap.height
                bitmap.recycle()
                val started = System.nanoTime()
                val lines = engine.read(pixels, width, height)
                val records = JSONArray()
                lines.forEach { records.put(JSONObject().put("text", it.text).put("bounds", JSONArray(it.bounds.toList())).put("score", it.score.toDouble())) }
                result.put("ok", true).put("duration_ms", (System.nanoTime() - started) / 1_000_000)
                    .put("det_ms", engine.lastDetMs).put("rec_ms", engine.lastRecMs).put("records", records)
            } catch (failure: Throwable) {
                result.put("ok", false).put("error", failure.javaClass.simpleName)
            }
            runCatching { if (source.parentFile?.isDirectory == true) target.writeText(result.toString()) }
                .onFailure { Log.w("DealPilotOcr", "ppocr shadow write failed", it) }
        }
    }
}
