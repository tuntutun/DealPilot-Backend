package com.dealpilot.mobile

import kotlin.math.abs

/** Reading landmarks only. No screenshots, tap locations or stock decisions survive a pause. */
internal data class JdGroups(val quantity:Int?,val series:String?,val colors:String?,
                             val article:String?,val sizes:List<String>,val selectedSize:String?,
                             val seriesY:Int?=null,val colorY:Int?=null) {
    companion object {
        private val size=Regex("""(?:(?:尺码|鞋码)[:：]?)?(?:EU)?(\d{2}(?:\.5)?)(?:码)?""",RegexOption.IGNORE_CASE)
        private val colors=Regex("""颜色[（(]\d{1,2}[)）]""")
        private val heading=Regex("""(?:鞋码|尺码)(?:[（(]\d+[)）])?""")
        fun sizeOf(label:String)=size.matchEntire(label.replace(" ",""))?.groupValues?.get(1)
        fun read(rows:List<Cell>,options:List<Cell>,highlights:List<Int>,counts:Set<Int>):JdGroups {
            val picked=highlights.map(options::get)
            val series=rows.firstOrNull { it.label=="更多系列" || it.label=="系列" }
            val color=rows.firstOrNull { colors.matches(it.label.replace(" ","")) }
            val choice=if (series!=null && color!=null) picked.singleOrNull {
                it.y>series.y && it.y<color.y
            }?.label else null
            val shoe=rows.firstOrNull { heading.matches(it.label.replace(" ","")) }
            val labels=if (shoe==null) emptyList() else options.filter {
                it.y>shoe.y && sizeOf(it.label)!=null
            }
            return JdGroups(counts.singleOrNull(),choice,color?.label,
                picked.flatMap { PickerEvidence.codes(it.label) }.distinct().singleOrNull(),
                labels.map { it.label },labels.singleOrNull { it in picked }?.label,series?.y,color?.y)
        }
    }
}

// Shared by both stores. A refused forward swipe grants only a fresh model
// read in the same sheet. It is neither a top marker nor selection evidence.
internal class RefusedForward(f:PickerFrame) {
    private val identity=f.page.identity
    private val sku=f.sku
    private val counts=f.quantities()

    fun mismatch(live:PickerFrame):String?=when {
        live.page.identity!=identity -> "window"
        !live.panel || live.page.protected || live.page.blocked || live.page.state.optBoolean("truncated") ||
            !live.page.state.optBoolean("screenReady") -> "panel"
        live.sku!=sku -> "sku"
        counts.size>1 || counts!=live.quantities() -> "quantity"
        else -> null
    }
}

internal class JdPickerProgress {
    private data class Start(val identity:List<Any>,val sku:String,val quantity:Int,
                             val series:String?,val colors:String,val article:String?,val seriesY:Int?,val colorY:Int,
                             val firstRow:List<String>)
    private var start:Start?=null
    private var continued=false
    var refusedForward:RefusedForward?=null

    fun clear() { start=null; refusedForward=null }
    private fun landmark(f:PickerFrame):Start? {
        val g=f.jd ?: return null
        if (!usable(f)) return null
        val colorY=g.colorY ?: return null
        // Some grids start immediately with the colour heading. Anchor those
        // to the first visible article row, never to the heading by itself.
        val row=if (g.seriesY!=null) {
            if (g.series==null) return null
            emptyList()
        } else f.options.filter { it.y>colorY }.flatMap { PickerEvidence.codes(it.label) }
            .distinct().take(2).takeIf { it.size==2 } ?: return null
        return Start(f.page.identity,f.sku ?: return null,g.quantity ?: return null,
            g.series,g.colors ?: return null,g.article,g.seriesY,colorY,row)
    }
    private fun usable(f:PickerFrame)=f.page.pkg==Store.JD.pkg && f.panel && !f.unavailable &&
        f.footer!=null && !f.group.blocked && (!f.group.ended || f.jd?.sizes?.isNotEmpty()==true) && f.viewport.fold()==null &&
        !f.page.protected && !f.page.blocked && !f.page.state.optBoolean("truncated")
    fun rememberFirst(f:PickerFrame) {
        start=landmark(f)
        continued=false
    }
    // Only a previously observed first screen can override a stale backward-scroll flag.
    // A clipped series row by itself does not establish the start of the list.
    fun atStart(f:PickerFrame):Boolean {
        val a=start ?: return false
        val b=landmark(f) ?: return false
        val drift=maxOf(3,f.page.height/250)
        return (a.seriesY==b.seriesY || a.seriesY!=null && b.seriesY!=null && abs(a.seriesY-b.seriesY)<=drift) &&
            abs(a.colorY-b.colorY)<=drift &&
            a==b.copy(seriesY=a.seriesY,colorY=a.colorY)
    }
    fun consistent(f:PickerFrame,qty:Int):Boolean {
        val first=start ?: return false
        val g=f.jd ?: return false
        return usable(f) && f.page.identity==first.identity && f.sku==first.sku &&
            first.quantity==qty && g.quantity==qty &&
            (g.series==null || g.series==first.series) && (g.colors==null || g.colors==first.colors) &&
            (g.article==null || first.article==null || g.article==first.article)
    }

    // Navigation only. The model decides whether any currently visible
    // choices correspond to the source product and whether to keep scrolling.
    fun resume(f:PickerFrame,qty:Int):Boolean {
        if (continued || !consistent(f,qty) || atStart(f)) return false
        continued=true
        return true
    }
}
