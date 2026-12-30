package com.dealpilot.mobile

import kotlin.math.abs

/** Reading landmarks only. No screenshots, tap locations or stock decisions survive a pause. */
internal data class JdGroups(val quantity:Int?,val series:String?,val colors:String?,
                             val article:String?,val sizes:List<String>,val selectedSize:String?,
                             val seriesY:Int?=null,val colorY:Int?=null) {
    companion object {
        private val size=Regex("""(?:(?:尺码|鞋码)[:：]?)?(?:EU)?(\d{2}(?:\.5)?)(?:码)?""",RegexOption.IGNORE_CASE)
        private val quantity=Regex("""(?:购买)?数量[:：]?([1-9]\d{0,2})(?:件|双|个)?""")
        private val colors=Regex("""颜色[（(]\d{1,2}[)）]""")
        private val heading=Regex("""(?:鞋码|尺码)(?:[（(]\d+[)）])?""")
        fun sizeOf(label:String)=size.matchEntire(label.replace(" ",""))?.groupValues?.get(1)
        // Reject conflicting visible fields. Long multi-series shoes also need
        // a fresh positive selection from the size group in the completed pass.
        fun verified(pages:List<PickerFrame>,article:String,size:String,qty:Int):Boolean {
            val groups=pages.mapNotNull { it.jd }
            if (groups.any { it.quantity!=null && it.quantity!=qty ||
                it.article!=null && it.article!=article ||
                it.selectedSize!=null && sizeOf(it.selectedSize)!=size }) return false
            if (groups.none { it.series!=null && it.colors!=null }) return true
            return groups.any { it.quantity==qty } && groups.any { it.article==article } &&
                groups.any { it.selectedSize?.let(::sizeOf)==size } &&
                pages.none { it.group.ended && it.group.blocked }
        }
        fun read(page:ComparePage,rows:List<Cell>,options:List<Cell>,highlights:List<Int>):JdGroups {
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
            // Only a visible number in the sticky quantity control. A purchase limit
            // or a gift count by itself says nothing about the user's quantity.
            val counts=rows.mapNotNull { c ->
                quantity.matchEntire(c.label.replace(" ",""))?.groupValues?.get(1)?.toIntOrNull() ?:
                c.label.toIntOrNull()?.takeIf { it in 1..999 && c.y in page.height/5..page.height/3 &&
                    c.x in page.width/3..page.width*3/4 && rows.any {
                        it.x>c.x && abs(it.y-c.y)<page.height/55 &&
                            (it.text in setOf("+","＋","增加数量") || it.label.startsWith("限购"))
                    } }
            } + listOfNotNull(page.qty.takeIf { it>0 })
            return JdGroups(counts.distinct().singleOrNull(),choice,color?.label,
                picked.flatMap { PickerEvidence.codes(it.label) }.distinct().singleOrNull(),
                labels.map { it.label },labels.singleOrNull { it in picked }?.label,series?.y,color?.y)
        }
    }
}

internal class JdPickerProgress {
    private data class Start(val identity:List<Any>,val sku:String,val quantity:Int,
                             val series:String,val colors:String,val article:String?,val seriesY:Int,val colorY:Int)
    private var start:Start?=null
    private var continued=false

    fun clear() { start=null }
    private fun landmark(f:PickerFrame):Start? {
        val g=f.jd ?: return null
        if (!usable(f)) return null
        return Start(f.page.identity,f.sku ?: return null,g.quantity ?: return null,
            g.series ?: return null,g.colors ?: return null,g.article,
            g.seriesY ?: return null,g.colorY ?: return null)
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
        return abs(a.seriesY-b.seriesY)<=drift && abs(a.colorY-b.colorY)<=drift &&
            a==b.copy(seriesY=a.seriesY,colorY=a.colorY)
    }
    fun consistent(f:PickerFrame,goal:String,qty:Int):Boolean {
        val first=start ?: return false
        val g=f.jd ?: return false
        val selected=f.selected.flatMap(PickerEvidence::codes).distinct()
        return usable(f) && f.page.identity==first.identity && f.sku==first.sku &&
            first.quantity==qty && g.quantity==qty && (first.article==null || first.article==goal) &&
            (g.series==null || g.series==first.series) && (g.colors==null || g.colors==first.colors) &&
            (selected.isEmpty() || selected==listOf(goal))
    }

    // Resume only once per complete opening read. An invisible or ambiguous
    // article cannot bootstrap a partial pass, even if the SKU number is stable.
    fun resume(f:PickerFrame,goal:String,qty:Int):Boolean {
        if (continued || !consistent(f,goal,qty) || f.jd?.article!=goal || atStart(f)) return false
        continued=true
        return true
    }
}
