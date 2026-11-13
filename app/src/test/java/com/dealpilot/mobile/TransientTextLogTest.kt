package com.dealpilot.mobile

import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class TransientTextLogTest {
    @Test fun keepsToastTextWithIncreasingSequence() {
        val log = TransientTextLog()
        assertTrue(log.record("toast", "com.taobao.taobao", listOf("来晚了，红包已领完"), 1_000))
        assertTrue(log.record("window", "com.taobao.taobao", listOf("领取失败", null, " "), 1_200))
        val items = log.snapshot(1_300)
        assertEquals(2, items.length())
        assertEquals(1L, items.getJSONObject(0).getLong("seq"))
        assertEquals("来晚了，红包已领完", items.getJSONObject(0).getString("text"))
        assertEquals(100L, items.getJSONObject(1).getLong("ageMs"))
    }
    @Test fun ignoresEmptyAndImmediateDuplicates() {
        val log = TransientTextLog()
        assertFalse(log.record("toast", "p", listOf(null, ""), 0))
        assertTrue(log.record("toast", "p", listOf("已抢光"), 0))
        assertFalse(log.record("toast", "p", listOf("已抢光"), 200))
        assertTrue(log.record("toast", "p", listOf("已抢光"), 900))
        assertEquals(2L, log.sequence)
    }
    @Test fun dropsOldAndExcessEntries() {
        val log = TransientTextLog(capacity = 2, retentionMs = 1_000)
        log.record("toast", "p", listOf("a"), 0)
        log.record("toast", "p", listOf("b"), 100)
        log.record("toast", "p", listOf("c"), 200)
        assertEquals(2, log.snapshot(300).length())
        assertEquals(0, log.snapshot(5_000).length())
        assertEquals(3L, log.sequence)
    }
}
