package com.dealpilot.mobile

import com.dealpilot.mobile.ComparisonReviewAgent.Verdict
import java.math.BigDecimal
import java.text.DecimalFormat
import java.text.DecimalFormatSymbols
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter
import java.util.Locale

/** Presentation only. Keep each platform's command with its quote when changing the order. */
internal data class ReceiptPrice(val store: Store, val command: String, val quote: Quote?) {
    val amount get() = quote?.let { receiptMoney(it.cents) } ?: "未核实"
    val time get() = quote?.time?.takeIf { it > 0 }?.let {
        Instant.ofEpochMilli(it).atZone(ZoneId.systemDefault()).format(DateTimeFormatter.ofPattern("HH:mm"))
    }
}

internal fun receiptMoney(cents: Long): String =
    "¥" + DecimalFormat("#,##0.##", DecimalFormatSymbols(Locale.US)).format(BigDecimal.valueOf(cents,2))

internal data class CompareReceipt(
    val headline: String, val saving: CompareSavings?, val item: String,
    val showVariants: Boolean, val prices: List<ReceiptPrice>, val details: List<String>
) {
    companion object {
        fun from(run: CompareRun, now: Long, finishNote: String, stopped: Boolean=false): CompareReceipt = with(run) {
            val verdict = ComparisonReviewAgent.review(run,now)
            val saving = if (!stopped && verdict==Verdict.EXACT) CompareSavings.from(run,now) else null
            val a = ReceiptPrice(source,"source",first?.takeIf { it.cents>0 })
            val b = ReceiptPrice(target,"target",second?.takeIf { it.cents>0 })
            val headline = if (stopped) "比价已结束" else when (verdict) {
                Verdict.EXACT -> saving?.headline ?: "两边同价"
                Verdict.DIFFERENT -> "规格或款式有差异"
                Verdict.UNCONFIRMED -> "规格或型号待确认"
                Verdict.STALE -> "历史价格，请重新核价"
                Verdict.MISSING -> when {
                    a.quote==null && b.quote==null -> "购物车合计未核实"
                    a.quote==null -> source.title+"合计未核实"
                    else -> target.title+"合计未核实"
                }
            }
            val item = selection?.let { row ->
                listOfNotNull(row.optString("name"), row.optJSONArray("specs")?.let { row.specs().joinToString(" ") },
                    row.optInt("qty").takeIf { it>0 }?.let { "$it$unit" })
                    .filter(String::isNotBlank).joinToString(" · ")
            }.orEmpty().ifBlank { finishNote }
            val details = buildList {
                addAll(specNotes())
                if (verdict==Verdict.MISSING && finishNote.isNotBlank() && finishNote!=item) add(finishNote)
                if (!stopped && verdict==Verdict.EXACT) add("同款同规格、同数量，按两边购物车合计核算")
                if (verdict==Verdict.DIFFERENT || verdict==Verdict.UNCONFIRMED) {
                    b.quote?.target?.let { add(target.title+" "+it.specs.joinToString(" ")+" × "+it.qty) }
                    panel?.optString("reason")?.takeIf { it.isNotBlank() && it !in this }?.let { add(it) }
                }
                secondOpinion?.takeUnless { it==ReviewOpinion.CONSISTENT }?.let { add(it.note) }
                val times = listOfNotNull(a.time?.let { source.title+" "+it }, b.time?.let { target.title+" "+it })
                val effect = replay?.status() ?: if (written) "请核对目标购物车" else "未加购或改勾选"
                add((times+effect).joinToString(" · "))
            }
            CompareReceipt(headline,saving,item,verdict==Verdict.DIFFERENT || verdict==Verdict.UNCONFIRMED,
                if (saving?.store==target) listOf(b,a) else listOf(a,b), details)
        }
    }
}
