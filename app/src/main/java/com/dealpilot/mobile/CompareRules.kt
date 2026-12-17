package com.dealpilot.mobile

import org.json.JSONArray
import org.json.JSONObject
import java.math.BigDecimal
import java.math.RoundingMode
import java.time.Instant
import java.time.ZoneId
import java.time.format.DateTimeFormatter

internal enum class Store(val code: String, val pkg: String, val title: String) {
    TB("tb", "com.taobao.taobao", "淘宝"),
    TM("tm", "com.tmall.wireless", "天猫"),
    JD("jd", "com.jingdong.app.mall", "京东");

    fun other(installed: (Store) -> Boolean) =
        (if (this == JD) listOf(TB, TM) else listOf(JD)).firstOrNull(installed)
}

internal fun JSONArray.objects() = (0 until length()).map { getJSONObject(it) }
internal fun JSONObject.specs() = getJSONArray("specs").let { a ->
    (0 until a.length()).map { a.getString(it).trim() }.filter { it.isNotEmpty() }
}

internal fun String.keyText() = lowercase().replace(Regex("[\\s，,、；;:：/（）()\\[\\]【】·]"), "")
internal data class Box(val left: Int, val top: Int, val right: Int, val bottom: Int) {
    val width get() = right - left
    val height get() = bottom - top
    val x get() = (left + right) / 2
    val y get() = (top + bottom) / 2
    fun contains(b: Box) = b.left >= left && b.top >= top && b.right <= right && b.bottom <= bottom
    fun overlaps(b: Box) = maxOf(left,b.left) < minOf(right,b.right) && maxOf(top,b.top) < minOf(bottom,b.bottom)
}

internal data class Cell(val text: String, val rect: Box, val checked: Boolean? = null,
                         val ref: String = "", val selected: Boolean = false) {
    val x get() = rect.x
    val y get() = rect.y
    val label get() = GuidedSurface.navigationLabel(text)
}

internal data class CartTarget(val shop: String, val item: String, val specs: List<String>, val qty: Int) {
    // Identity anchors are copied from this store, never compared between stores.
    fun matches(lines: List<String>): Boolean {
        val key = item.keyText()
        if (key.length < 2 || shop.isBlank() || specs.any { it.isBlank() }) return false
        fun anchor(s: String): Boolean {
            val needle = s.keyText()
            if (needle.isEmpty()) return false
            val pattern = (if (needle.first().isDigit()) "(?<![0-9.])" else "") +
                Regex.escape(needle) + (if (needle.last().isDigit()) "(?![0-9.])" else "")
            return lines.any { Regex(pattern).containsMatchIn(it.keyText()) }
        }
        return anchor(key) && specs.all(::anchor)
    }
}

internal data class Observation(val frame: Long, val target: CartTarget, val cents: Long?, val note: String)
internal data class Quote(val target: CartTarget, val cents: Long, val time: Long)
internal class StableQuote {
    private var previous: Observation? = null
    fun accept(read: Observation, now: Long): Quote? {
        val old = previous
        previous = read
        if (read.cents == null || old == null || old.frame >= read.frame ||
            old.target != read.target || old.cents != read.cents || read.note.isNotEmpty()) return null
        return Quote(read.target, read.cents, now)
    }
}

internal object CartReader {
    private val currency = Regex("""^(?:合计|总计|实付)[:：]?[¥￥]?((?:[0-9]{1,3}(?:,[0-9]{3})+|[0-9]{1,8})(?:\.[0-9]{1,2})?)元?$""")
    private val price = Regex("""^[¥￥]([0-9]{1,8}(?:\.[0-9]{1,2})?)$""")
    private val checkout = Regex("""^(?:去|领券)?结算[（(](\d+)[)）]$""")
    private val quantity = Regex("""^(?:数量[:：]?|[xX×])(\d{1,3})(?:件|双|个)?$""")
    private val shopLabel = Regex("店|自营|超市|专柜|商行|商场|旗舰|专营")
    private val excluded = Regex("全选|勾选店铺|选中店铺|全店|全不选")
    private fun amount(s: String): Long? = runCatching {
        BigDecimal(s.replace(",", "")).movePointRight(2).longValueExact()
    }.getOrNull()?.takeIf { it in 1..9999999999L }

    fun read(frame: Long, site: Store, target: CartTarget, cells: List<Cell>, w: Int, h: Int): Observation {
        fun fail(note: String) = Observation(frame, target, null, note)
        fun plain(c: Cell) = c.text.replace(Regex("\\s|[,，]?按钮$"), "")
        if (cells.none { it.y < h*.21 && Regex("^(?:我的)?购物车").containsMatchIn(it.label) })
            return fail("还没确认到购物车")
        if (cells.any { Regex("计算中|更新中|正在加载|重算中|刷新中|价格变动").containsMatchIn(it.text) })
            return fail("购物车正在重算")
        val footer = cells.filter { it.y > h*.74 && it.rect.height < h*.1 }
        val checkoutCell = footer.singleOrNull { it.x > w*.6 && checkout.matches(plain(it)) }
            ?: return fail("没确认单独勾选")
        val totalQty = checkout.matchEntire(plain(checkoutCell))!!.groupValues[1].toIntOrNull()
        val body = cells.filter { it.y in (h*.09).toInt() until checkoutCell.rect.top && it.rect.height < h*.23 }
        val shops = body.filter { c -> c.text.keyText().contains(target.shop.keyText()) && target.shop.isNotBlank() }
        val items = body.filter { c -> c.x > w*.24 && target.item.isNotBlank() &&
            c.text.keyText().contains(target.item.keyText()) && c !in shops }
        if (items.isEmpty() || shops.isEmpty()) return fail("还没确认车里有没有")
        val matched = items.mapNotNull { title ->
            val store = shops.filter { it.y < title.y && title.y - it.y < h*.28 }.maxByOrNull { it.y }
                ?: return@mapNotNull null
            if (body.any { it.y in store.y+1 until title.y && it.x < w*.55 &&
                    shopLabel.containsMatchIn(it.text) && it !in shops }) return@mapNotNull null
            val bounds = title.rect.top - h/80..minOf(title.rect.bottom + h*13/100, checkoutCell.rect.top-1)
            val row = body.filter { it.y in bounds && it.y > store.rect.bottom && it.x > w*.18 }
            if (row.any { Regex("已失效|已下架|无货|缺货|库存不足|不可购买|不支持配送").containsMatchIn(it.text) })
                return@mapNotNull null
            val identity = row.filter { it.y <= title.rect.bottom + h*.08 &&
                !quantity.matches(plain(it)) && !it.text.contains("¥") && !it.text.contains("￥") &&
                !Regex("已售|满减|返赠|赠品|库存|倒计时").containsMatchIn(it.text) }
            if (!target.matches(identity.map { it.text })) return@mapNotNull null
            val qty = row.mapNotNull { c ->
                val name = plain(c)
                quantity.matchEntire(name)?.groupValues?.get(1)?.toIntOrNull()
                    ?: name.toIntOrNull()?.takeIf { it in 1..999 && c.x > w*.63 &&
                        row.any { sign -> plain(sign) in setOf("+","＋","-","−") &&
                            kotlin.math.abs(sign.y-c.y)<h*.022 && kotlin.math.abs(sign.x-c.x)<w*.16 } }
            }.singleOrNull() ?: return@mapNotNull null
            val checks = body.filter { c -> c.x < w*.18 && c.checked != null && c.y in bounds &&
                c.y > store.rect.bottom && !excluded.containsMatchIn(c.text) }
            qty to (checks.singleOrNull()?.checked == true)
        }
        val (qty, checked) = matched.singleOrNull() ?: return fail("未确认商品规格和件数")
        if (qty != target.qty) return fail("车里有${qty}件，需要${target.qty}件")
        if (!checked || totalQty != qty) return fail("请只勾选这件商品")
        if (body.any { it.checked == true && it.x < w*.18 && it !in shops &&
                !excluded.containsMatchIn(it.text) && items.none { t -> it.y in t.rect.top-h/80..t.rect.bottom+h*13/100 } &&
                shops.none { s -> kotlin.math.abs(it.y-s.y) < h*.024 } }) return fail("请只勾选这件商品")
        val cents = footer(site, cells, w, h, checkoutCell) ?: return fail("合计待核")
        return Observation(frame, target, cents, "")
    }
    fun footer(site: Store, cells: List<Cell>, w: Int, h: Int, checkoutCell: Cell): Long? {
        if (cells.any { Regex("计算中|更新中|正在加载|重算中|刷新中|价格变动").containsMatchIn(it.text) }) return null
        fun plain(c: Cell) = c.text.replace(Regex("\\s|[,，]?按钮$"), "")
        val footer = cells.filter { it.y > h*.74 && it.rect.height < h*.1 }
        val bar = footer.filter { it.rect.right <= checkoutCell.rect.left && kotlin.math.abs(it.y-checkoutCell.y) < h*.064 }
        val amounts = bar.mapNotNull { c -> currency.matchEntire(plain(c))?.groupValues?.get(1) }
        val raw = if (amounts.isNotEmpty()) amounts.singleOrNull() else {
            val label = bar.singleOrNull { plain(it) in setOf("合计","合计:","合计：","总计","总计：") }
            bar.mapNotNull { c ->
                if (label != null && c.x > label.x && kotlin.math.abs(label.y-c.y) < h*.025 ||
                    label == null && site == Store.JD && bar.any { plain(it) == "全选" } && c.x > w*.3)
                    price.matchEntire(plain(c))?.groupValues?.get(1) else null
            }.singleOrNull()
        }
        return raw?.let(::amount)
    }
}

internal object CompareResult {
    // Only explicit comparable sizes or storage capacities are vetoes. Other scales,
    // units, colours and missing labels are left to the multimodal evidence.
    fun conflicts(a: List<String>, b: List<String>): Boolean {
        val pattern = Regex("""^(?:鞋码|尺码|欧码|EU)?([2-5][0-9](?:\.5)?)(?:码)?$""", RegexOption.IGNORE_CASE)
        fun size(values: List<String>) = values.mapNotNull {
            pattern.matchEntire(it.keyText())?.groupValues?.get(1)
        }.distinct().singleOrNull()
        val first = size(a)
        if (first != null && size(b)?.let { it != first } == true) return true
        // Ignore unlabelled numbers and interchangeable units. Do not compare RAM to storage.
        val storage = Regex("""^(?:存储容量|存储|容量|ROM)?(?:(?:\d{1,2})(?:GB|G)?\+)?(64|128|256|512|1024|2048)(?:GB|G)$""", RegexOption.IGNORE_CASE)
        fun capacity(values: List<String>) = values.mapNotNull {
            storage.matchEntire(it.keyText())?.groupValues?.get(1)
        }.distinct().singleOrNull()
        val capacityA = capacity(a) ?: return false
        return capacity(b)?.let { it != capacityA } ?: false
    }
    fun money(value: Long) = BigDecimal.valueOf(value,2).stripTrailingZeros().toPlainString()
    fun line(site: Store, quote: Quote?, note: String, now: Long): String {
        if (quote == null) return "${site.title} · ${note.ifBlank { "待核" }}"
        val time = Instant.ofEpochMilli(quote.time).atZone(ZoneId.systemDefault()).format(DateTimeFormatter.ofPattern("HH:mm:ss"))
        val warning = if (now - quote.time >= 600_000) " · 已过 10 分钟，请重查" else ""
        return "${site.title} ¥${money(quote.cents)}  $time$warning\n${quote.target.shop} · ${quote.target.item} ${quote.target.specs.joinToString(" ")}"
    }

    fun summary(source: Quote?, target: Quote?, other: Store, equivalent: Boolean, unit: String): String {
        if (source == null || target == null || source.cents <= 0 || target.cents <= 0) return "只展示核实过的购物车合计"
        if (!equivalent || source.target.qty != target.target.qty) return "规格或款式有差异，只列两边价格"
        val diff = source.cents - target.cents
        val pct = BigDecimal.valueOf(kotlin.math.abs(diff)).movePointRight(2)
            .divide(BigDecimal.valueOf(source.cents), 2, RoundingMode.HALF_UP).stripTrailingZeros().toPlainString()
        val count = "${source.target.qty}${unit.ifBlank { "件" }}"
        if (diff == 0L) return "$count 两边同价"
        val direction = if (diff > 0) "便宜" else "贵"
        return "${other.title} $count $direction${money(kotlin.math.abs(diff))} 元（约 $pct%）"
    }
}
