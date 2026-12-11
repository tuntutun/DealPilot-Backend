package com.dealpilot.mobile

import ai.onnxruntime.OnnxTensor
import ai.onnxruntime.OrtEnvironment
import ai.onnxruntime.OrtSession
import java.nio.FloatBuffer
import kotlin.math.ceil
import kotlin.math.floor
import kotlin.math.max
import kotlin.math.min
import kotlin.math.roundToInt

/** One recognized line in original-image pixels. */
data class OcrLine(val text: String, val bounds: IntArray, val score: Float)

/**
 * PP-OCRv6 tiny (ONNX) text detection + recognition, following PaddleX's
 * defaults: det long side 960, DB thresh 0.2 / box 0.4 / unclip 1.4, rec height
 * 48 with CTC decoding. Screenshots are upright, so boxes are axis-aligned.
 */
class PaddleOcr(private val env: OrtEnvironment, private val det: OrtSession,
                private val rec: OrtSession, dictionary: List<String>, private val minRecWidth: Int = 320,
                private val recWorkers: Int = 1) {
    private val chars = dictionary + " "
    // Short line crops barely use intra-op threads, so lines run side by side.
    private val pool by lazy {
        java.util.concurrent.Executors.newFixedThreadPool(recWorkers) { Thread(it, "ppocr-rec").apply { isDaemon = true } }
    }

    /** Milliseconds of the last [read]: detection (with its pre/post steps) and recognition. */
    @Volatile var lastDetMs = 0L
    @Volatile var lastRecMs = 0L

    fun read(argb: IntArray, width: Int, height: Int): List<OcrLine> {
        val started = System.nanoTime()
        val (dw, dh) = PaddleOcrMath.detSize(width, height)
        val input = PaddleOcrMath.resizeChw(argb, width, 0, 0, width, height, dw, dh, dw, PaddleOcrMath.DET_MUL, PaddleOcrMath.DET_ADD)
        val prob = run(det, input, longArrayOf(1, 3, dh.toLong(), dw.toLong())).first
        // A full phone screenshot's status bar (clock, icons) is never read; crops keep every line.
        val statusBar = if (height >= width * 2) height * 0.04 else 0.0
        val boxes = PaddleOcrMath.sortBoxes(PaddleOcrMath.dbBoxes(prob, dw, dh, width, height)).filter { it[3] > statusBar }
        val detected = System.nanoTime()
        lastDetMs = (detected - started) / 1_000_000
        fun line(box: IntArray): OcrLine? {
            val crop = PaddleOcrMath.crop(argb, width, box)
            val ratio = crop.w.toFloat() / crop.h
            val imgW = min(3200, (48 * max(minRecWidth / 48f, ratio)).toInt())
            val resizedW = min(imgW, ceil(48 * ratio).toInt()).coerceAtLeast(1)
            val tensor = PaddleOcrMath.resizeChw(crop.argb, crop.w, 0, 0, crop.w, crop.h, resizedW, 48, imgW, PaddleOcrMath.REC_MUL, PaddleOcrMath.REC_ADD)
            val (logits, shape) = run(rec, tensor, longArrayOf(1, 3, 48, imgW.toLong()))
            val (text, score) = PaddleOcrMath.ctcDecode(logits, shape[1].toInt(), shape[2].toInt(), chars)
            return if (text.isBlank()) null else OcrLine(text, PaddleOcrMath.tighten(argb, width, box), score)
        }
        val lines = if (recWorkers <= 1) boxes.map(::line)
            else boxes.map { box -> pool.submit<OcrLine?> { line(box) } }.map { it.get() }
        lastRecMs = (System.nanoTime() - detected) / 1_000_000
        return lines.filterNotNull()
    }

    private fun run(session: OrtSession, data: FloatArray, shape: LongArray): Pair<FloatArray, LongArray> =
        OnnxTensor.createTensor(env, FloatBuffer.wrap(data), shape).use { tensor ->
            session.run(mapOf(session.inputNames.first() to tensor)).use { out ->
                val value = out.get(0) as OnnxTensor
                val buffer = value.floatBuffer
                FloatArray(buffer.remaining()).also { buffer.get(it) } to value.info.shape
            }
        }
}

/** Pure pixel/array steps of [PaddleOcr], kept free of Android and ONNX for JVM tests. */
object PaddleOcrMath {
    class Crop(val argb: IntArray, val w: Int, val h: Int)

    fun detSize(w: Int, h: Int, limit: Int = 960): Pair<Int, Int> {
        val ratio = if (max(w, h) > limit) limit.toFloat() / max(w, h) else 1f
        fun snap(v: Int) = max((v / 32f).roundToInt() * 32, 32)
        return snap((w * ratio).toInt()) to snap((h * ratio).toInt())
    }

    // Per-channel v * MUL + ADD. PaddleX feeds BGR, so channel 0 is blue and
    // uses the first ImageNet mean/std entry; recognition maps to [-1, 1].
    private val MEAN = floatArrayOf(0.485f, 0.456f, 0.406f)
    private val STD = floatArrayOf(0.229f, 0.224f, 0.225f)
    val DET_MUL = FloatArray(3) { 1f / (255f * STD[it]) }
    val DET_ADD = FloatArray(3) { -MEAN[it] / STD[it] }
    val REC_MUL = FloatArray(3) { 2f / 255f }
    val REC_ADD = FloatArray(3) { -1f }

    /** OpenCV-style bilinear resize of a region into a zero-padded BGR CHW tensor of width [outW]. */
    fun resizeChw(argb: IntArray, stride: Int, rx: Int, ry: Int, rw: Int, rh: Int, dw: Int, dh: Int, outW: Int,
                  mul: FloatArray, add: FloatArray): FloatArray {
        val out = FloatArray(3 * dh * outW)
        val sx = rw.toFloat() / dw; val sy = rh.toFloat() / dh
        val x0s = IntArray(dw); val x1s = IntArray(dw); val fxs = FloatArray(dw)
        for (x in 0 until dw) {
            val fx = ((x + 0.5f) * sx - 0.5f).coerceAtLeast(0f)
            val x0 = min(floor(fx).toInt(), rw - 1)
            x0s[x] = x0; x1s[x] = min(x0 + 1, rw - 1); fxs[x] = fx - x0
        }
        val plane = dh * outW
        for (y in 0 until dh) {
            val fy = ((y + 0.5f) * sy - 0.5f).coerceAtLeast(0f)
            val y0 = min(floor(fy).toInt(), rh - 1); val y1 = min(y0 + 1, rh - 1); val wy = fy - y0
            val r0 = (ry + y0) * stride + rx; val r1 = (ry + y1) * stride + rx
            for (x in 0 until dw) {
                val wx = fxs[x]
                val a = argb[r0 + x0s[x]]; val b = argb[r0 + x1s[x]]
                val c = argb[r1 + x0s[x]]; val d = argb[r1 + x1s[x]]
                for (ch in 0 until 3) {
                    val shift = ch * 8 // BGR: blue is the low byte of ARGB
                    val top = (a shr shift and 255) * (1 - wx) + (b shr shift and 255) * wx
                    val bottom = (c shr shift and 255) * (1 - wx) + (d shr shift and 255) * wx
                    out[ch * plane + y * outW + x] = (top * (1 - wy) + bottom * wy) * mul[ch] + add[ch]
                }
            }
        }
        return out
    }

    /** DB post-processing on the [w]x[h] probability map, returning [l,t,r,b] boxes in source pixels. */
    fun dbBoxes(prob: FloatArray, w: Int, h: Int, srcW: Int, srcH: Int,
                thresh: Float = 0.2f, boxThresh: Float = 0.4f, unclip: Float = 1.4f): List<IntArray> {
        val seen = BooleanArray(w * h); val stack = IntArray(w * h); val boxes = ArrayList<IntArray>()
        for (start in 0 until w * h) {
            if (seen[start] || prob[start] <= thresh) continue
            var top = 0; stack[top++] = start; seen[start] = true
            var l = w; var t = h; var r = -1; var b = -1
            while (top > 0) {
                val p = stack[--top]; val px = p % w; val py = p / w
                l = min(l, px); r = max(r, px); t = min(t, py); b = max(b, py)
                for (ny in max(0, py - 1)..min(h - 1, py + 1)) for (nx in max(0, px - 1)..min(w - 1, px + 1)) {
                    val q = ny * w + nx
                    if (!seen[q] && prob[q] > thresh) { seen[q] = true; stack[top++] = q }
                }
            }
            val bw = r - l; val bh = b - t
            if (min(bw, bh) < 3 || boxes.size >= 3000) continue
            var sum = 0.0
            for (y in t..b) for (x in l..r) sum += prob[y * w + x]
            if (sum / ((bw + 1) * (bh + 1)) < boxThresh) continue
            val d = bw.toFloat() * bh * unclip / (2f * (bw + bh))
            if (min(bw, bh) + 2 * d < 5) continue
            // pyclipper returns integer points, so the unclipped box is rounded on the map first.
            val kx = srcW.toFloat() / w; val ky = srcH.toFloat() / h
            fun edge(v: Float, k: Float, limit: Int) = (v.roundToInt() * k).roundToInt().coerceIn(0, limit)
            boxes += intArrayOf(edge(l - d, kx, srcW), edge(t - d, ky, srcH), edge(r + d, kx, srcW), edge(b + d, ky, srcH))
        }
        return boxes.filter { it[2] - it[0] > 3 && it[3] - it[1] > 3 }
    }

    /**
     * Shrink a detection box (DB unclip adds ~5-10 px a side) to the text's ink,
     * so reported bounds sit like ML Kit's tight boxes that page rules were measured on.
     */
    fun tighten(argb: IntArray, stride: Int, box: IntArray): IntArray {
        val (l, t, r, b) = box.toList()
        if (r - l < 3 || b - t < 3) return box
        fun luma(p: Int) = ((p shr 16 and 255) * 299 + (p shr 8 and 255) * 587 + (p and 255) * 114) / 1000
        val border = ArrayList<Int>()
        for (x in l until r) { border += luma(argb[t * stride + x]); border += luma(argb[(b - 1) * stride + x]) }
        for (y in t until b) { border += luma(argb[y * stride + l]); border += luma(argb[y * stride + r - 1]) }
        border.sort(); val background = border[border.size / 2]
        var nl = r; var nt = b; var nr = l - 1; var nb = t - 1
        for (y in t until b) for (x in l until r) if (kotlin.math.abs(luma(argb[y * stride + x]) - background) > 40) {
            if (x < nl) nl = x; if (x > nr) nr = x; if (y < nt) nt = y; if (y > nb) nb = y
        }
        return if (nr < nl || nb < nt) box else intArrayOf(nl, nt, nr + 1, nb + 1)
    }

    /** PaddleOCR reading order: top-to-bottom, left-to-right within 10px rows. */
    fun sortBoxes(boxes: List<IntArray>): List<IntArray> {
        val out = boxes.sortedWith(compareBy({ it[1] }, { it[0] })).toMutableList()
        for (i in 0 until out.size - 1) for (j in i downTo 0) {
            if (kotlin.math.abs(out[j + 1][1] - out[j][1]) < 10 && out[j + 1][0] < out[j][0]) {
                val tmp = out[j]; out[j] = out[j + 1]; out[j + 1] = tmp
            } else break
        }
        return out
    }

    /** Box crop; tall crops are turned 90° counter-clockwise like PaddleOCR's get_rotate_crop_image. */
    fun crop(argb: IntArray, stride: Int, box: IntArray): Crop {
        val w = max(1, box[2] - box[0]); val h = max(1, box[3] - box[1])
        val px = IntArray(w * h)
        for (y in 0 until h) System.arraycopy(argb, (box[1] + y) * stride + box[0], px, y * w, w)
        if (h.toFloat() / w < 1.5f) return Crop(px, w, h)
        val rotated = IntArray(w * h)
        for (i in 0 until w) for (j in 0 until h) rotated[i * h + j] = px[j * w + (w - 1 - i)]
        return Crop(rotated, h, w)
    }

    /** Greedy CTC: argmax per step, merge repeats, drop blank (index 0). */
    fun ctcDecode(logits: FloatArray, steps: Int, classes: Int, chars: List<String>): Pair<String, Float> {
        val text = StringBuilder(); var total = 0f; var kept = 0; var previous = -1
        for (t in 0 until steps) {
            var best = 0; var bestValue = logits[t * classes]
            for (c in 1 until classes) { val v = logits[t * classes + c]; if (v > bestValue) { best = c; bestValue = v } }
            if (best != 0 && best != previous && best - 1 < chars.size) { text.append(chars[best - 1]); total += bestValue; kept++ }
            previous = best
        }
        return text.toString() to if (kept == 0) 0f else total / kept
    }
}
