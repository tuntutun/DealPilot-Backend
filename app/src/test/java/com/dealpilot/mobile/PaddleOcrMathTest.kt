package com.dealpilot.mobile

import org.junit.Assert.assertArrayEquals
import org.junit.Assert.assertEquals
import org.junit.Test

class PaddleOcrMathTest {
    @Test fun detSizeLimitsLongSideTo960InMultiplesOf32() {
        assertEquals(448 to 960, PaddleOcrMath.detSize(1080, 2340))
        assertEquals(320 to 640, PaddleOcrMath.detSize(320, 640))
    }

    @Test fun ctcMergesRepeatsAndDropsBlank() {
        val chars = listOf("合", "计", "¥")
        // steps: 合 合 blank 计 ¥ ¥  -> 合计¥
        val best = intArrayOf(1, 1, 0, 2, 3, 3)
        val logits = FloatArray(best.size * 4).also { a -> best.forEachIndexed { t, c -> a[t * 4 + c] = 0.9f } }
        val (text, score) = PaddleOcrMath.ctcDecode(logits, best.size, 4, chars)
        assertEquals("合计¥", text)
        assertEquals(0.9f, score, 1e-6f)
    }

    @Test fun dbBoxUnclipsAndScalesToSource() {
        val w = 40; val h = 20
        val prob = FloatArray(w * h)
        for (y in 5..9) for (x in 10..29) prob[y * w + x] = 0.9f
        val boxes = PaddleOcrMath.dbBoxes(prob, w, h, w * 2, h * 2)
        assertEquals(1, boxes.size)
        // 19x4 region, unclip distance 19*4*1.4/46 = 2.3 -> rounded on the map, then doubled.
        assertArrayEquals(intArrayOf(16, 6, 62, 22), boxes[0])
    }

    @Test fun faintRegionsAreDropped() {
        val w = 40; val h = 20
        val prob = FloatArray(w * h)
        for (y in 5..9) for (x in 10..29) prob[y * w + x] = 0.3f
        assertEquals(0, PaddleOcrMath.dbBoxes(prob, w, h, w, h).size)
    }

    @Test fun sameRowIsReadLeftToRight() {
        val sorted = PaddleOcrMath.sortBoxes(listOf(intArrayOf(500, 102, 600, 140), intArrayOf(10, 100, 90, 140), intArrayOf(10, 300, 90, 340)))
        assertEquals(listOf(10, 500, 10), sorted.map { it[0] })
    }

    @Test fun tallCropIsRotated() {
        val stride = 4
        val argb = IntArray(4 * 8) { it }
        val crop = PaddleOcrMath.crop(argb, stride, intArrayOf(1, 1, 3, 7))
        assertEquals(6, crop.w); assertEquals(2, crop.h)
        // np.rot90: first row is the crop's right column, top to bottom.
        assertArrayEquals(intArrayOf(6, 10, 14, 18, 22, 26), crop.argb.copyOfRange(0, 6))
    }

    @Test fun resizeKeepsBgrOrderAndPadsWithZero() {
        val argb = IntArray(4) { 0xff102030.toInt() } // r=0x10 g=0x20 b=0x30
        val out = PaddleOcrMath.resizeChw(argb, 2, 0, 0, 2, 2, 2, 2, 3, FloatArray(3) { 1f }, FloatArray(3))
        assertEquals(0x30.toFloat(), out[0], 1e-4f)      // channel 0 = blue
        assertEquals(0x10.toFloat(), out[2 * 6], 1e-4f)  // channel 2 = red
        assertEquals(0f, out[2], 1e-6f)                  // padded column
    }

    @Test fun boundsShrinkToTheInkLikeMlKitBoxes() {
        val w = 20; val h = 12
        val argb = IntArray(w * h) { 0xffffffff.toInt() }
        for (y in 4..7) for (x in 6..13) argb[y * w + x] = 0xff000000.toInt()
        assertArrayEquals(intArrayOf(6, 4, 14, 8), PaddleOcrMath.tighten(argb, w, intArrayOf(1, 1, 19, 11)))
        // A box with no ink keeps the detector's bounds.
        assertArrayEquals(intArrayOf(0, 0, 4, 3), PaddleOcrMath.tighten(argb, w, intArrayOf(0, 0, 4, 3)))
    }
}
