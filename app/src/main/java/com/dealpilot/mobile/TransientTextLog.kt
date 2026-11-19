package com.dealpilot.mobile

import org.json.JSONArray
import org.json.JSONObject

/**
 * Short-lived feedback (toasts, claim result popups) often disappears before the
 * next observation. Keep a small, time-bounded log so the runtime can read what
 * appeared after an action without relying on a later screenshot.
 */
class TransientTextLog(private val capacity: Int = 24, private val retentionMs: Long = 15_000) {
    data class Entry(val seq: Long, val atMs: Long, val source: String, val packageName: String, val text: String)

    private val entries = ArrayDeque<Entry>()
    var sequence = 0L
        private set

    @Synchronized
    fun record(source: String, packageName: String, texts: List<CharSequence?>, nowMs: Long): Boolean {
        val text = texts.mapNotNull { it?.toString()?.trim() }.filter { it.isNotEmpty() }.distinct()
            .joinToString(" ").take(200)
        if (text.isEmpty()) return false
        val last = entries.lastOrNull()
        if (last != null && last.text == text && last.source == source && last.packageName == packageName && nowMs - last.atMs < 500) return false
        sequence++
        entries.addLast(Entry(sequence, nowMs, source, packageName, text))
        prune(nowMs)
        return true
    }

    @Synchronized
    fun snapshot(nowMs: Long): JSONArray {
        prune(nowMs)
        return JSONArray(entries.map {
            JSONObject().put("seq", it.seq).put("ageMs", nowMs - it.atMs).put("source", it.source)
                .put("packageName", it.packageName).put("text", it.text)
        })
    }

    @Synchronized
    fun addReceiptAfter(sequence: Long, packageName: String, nowMs: Long): Entry? {
        prune(nowMs)
        return entries.firstOrNull { it.seq > sequence && it.packageName == packageName && SelectedSkuCart.receipt.matches(it.text) }
    }

    private fun prune(nowMs: Long) {
        while (entries.isNotEmpty() && (entries.size > capacity || nowMs - entries.first().atMs > retentionMs)) entries.removeFirst()
    }
}
