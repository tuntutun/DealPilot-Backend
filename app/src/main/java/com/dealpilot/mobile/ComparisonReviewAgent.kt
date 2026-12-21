package com.dealpilot.mobile

import org.json.JSONObject

/** Read-only final review. The only price inputs are confirmed cart quotes.
 * No phone actions, screenshots, network calls or model work belong here. */
internal object ComparisonReviewAgent {
    private const val MAX_AGE_MS = 600_000L
    private enum class Verdict { MISSING, STALE, UNCONFIRMED, DIFFERENT, EXACT }

    private fun fresh(quote: Quote, now: Long) =
        quote.time in 1L..now && now - quote.time < MAX_AGE_MS

    // Bind each quote to its own platform's evidence. Different stores can call
    // the same SKU by different names, so never compare the two item strings.
    private fun bound(quote: Quote, item: JSONObject): Boolean {
        val row = quote.target
        if (row.item.isBlank() || row.item.keyText() != item.optString("item").keyText() ||
            row.qty !in 1..999 || row.specs.isEmpty() || row.specs.any { it.isBlank() }) return false
        val specs = item.optJSONArray("specs") ?: return false
        val labels = (0 until specs.length()).map { specs.optString(it).trim() }
        return row.specs.sorted() == labels.sorted()
    }

    /** The mapped protocol includes a verdict and evidence for every dimension.
     * A partial mapping must not be treated as the legacy unmapped protocol. */
    private fun mapped(source: CartTarget, target: CartTarget, panel: JSONObject): Boolean {
        if (!panel.has("identity") && !panel.has("dimensions")) return true
        if (panel.optString("identity") != "same") return false
        val pairs = panel.optJSONArray("dimensions") ?: return false
        if (pairs.length() != source.specs.size) return false
        val left = mutableListOf<String>()
        val right = mutableSetOf<String>()
        for (i in 0 until pairs.length()) {
            val pair = pairs.optJSONObject(i) ?: return false
            if (pair.optString("verdict") != "equal" || pair.optString("evidence").isBlank()) return false
            left += pair.optString("source").trim()
            right += pair.optString("target").trim()
        }
        return left.sorted() == source.specs.sorted() && right == target.specs.toSet()
    }

    private fun review(run: CompareRun, now: Long): Verdict {
        val a = run.first ?: return Verdict.MISSING
        val b = run.second ?: return Verdict.MISSING
        if (a.cents <= 0 || b.cents <= 0) return Verdict.MISSING
        if (!fresh(a,now) || !fresh(b,now)) return Verdict.STALE
        val source = run.selection ?: return Verdict.UNCONFIRMED
        val target = run.panel ?: return Verdict.UNCONFIRMED
        if (run.source == run.target || run.interrupted || run.replay?.pending.orEmpty().isNotEmpty() ||
            run.replay?.priceVerified == false || !source.optBoolean("modelKnown") ||
            source.optString("origin") != "selected" || source.optBoolean("needsEvidence") ||
            target.optBoolean("needsEvidence") || !bound(a,source) || !bound(b,target) ||
            (run.cartMode || target.has("origin")) && target.optString("origin") != "selected")
            return Verdict.UNCONFIRMED
        if (target.optString("match") != "same" || !target.optBoolean("equivalent") ||
            target.optString("unit").ifBlank { run.unit } != run.unit ||
            a.target.qty != b.target.qty || a.target.qty != source.optInt("qty") ||
            (run.cartMode || target.has("qty")) && b.target.qty != target.optInt("qty") ||
            CompareResult.conflicts(a.target.specs,b.target.specs)) return Verdict.DIFFERENT
        if (!mapped(a.target,b.target,target)) return Verdict.UNCONFIRMED
        return Verdict.EXACT
    }

    fun exact(run: CompareRun, now: Long) = review(run,now) == Verdict.EXACT

    fun headline(run: CompareRun, now: Long): String = summary(run,review(run,now))

    private fun summary(run: CompareRun, verdict: Verdict): String = when (verdict) {
        Verdict.MISSING -> "只展示核实过的购物车合计"
        Verdict.STALE -> "历史价格，请重新核价"
        Verdict.UNCONFIRMED -> "规格或型号待确认，只列两边价格"
        else -> CompareResult.summary(run.first,run.second,run.target,verdict == Verdict.EXACT,run.unit)
    }

    fun result(run: CompareRun, end: String, now: Long): String = with(run) {
        val verdict = review(run,now)
        val count = minOf(index + (if (candidate != null) 1 else 0),order.size)
        val left = order.size - count
        val item = panel
        val reason = item?.takeIf { verdict == Verdict.EXACT }?.let { listOf(it.optString("reason"),it.optString("evidence"))
            .filter(String::isNotBlank).joinToString(" · ") }.orEmpty()
        val chosen = if (cartMode && item?.optString("origin") == "selected" &&
            item.optInt("qty") > 0 && item.optJSONArray("specs") != null)
            target.title+"已选 "+item.specs().joinToString(" ")+" "+item.optInt("qty")+
                item.optString("unit").ifBlank { unit } else ""
        val effect = replay?.let { target.title+it.status() } ?:
            if (written) "请核对目标购物车" else "两边均未加购或改勾选"
        listOf(end,itemText,summary(run,verdict),
            CompareResult.line(source,first?.takeIf { it.cents > 0 },firstNote,now),
            CompareResult.line(target,second?.takeIf { it.cents > 0 },secondNote,now),
            chosen,reason,lastSkip,if (left > 0) "已看 $count 件，剩余 $left 件未查" else "",
            "$effect · 模型 $calls 次","任务 "+id.take(10)).filter(String::isNotBlank).joinToString("\n")
    }
}
