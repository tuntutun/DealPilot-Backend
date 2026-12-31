package com.dealpilot.mobile

import kotlin.math.abs

/** All rectangles and labels are local to this masked capture. No model coordinates. */
internal data class PanelMotion(val forward:Boolean=true, val alternate:Boolean=false, val expand:Cell?=null)

internal class PanelView(val page:ComparePage, val area:Box, cells:List<Cell>, val anchor:String?=null,
                         pixel:((Int,Int)->Int)?=null, private val shared:Boolean=false) {
    // Sparse WebViews sometimes repeat all labels as images scroll underneath.
    // Sample the already masked bitmap locally. Never retain the bitmap callback.
    private val samples=pixel?.let { read ->
        IntArray(32*40) { i ->
            val x=area.left+area.width*(i%32*2+1)/64
            val y=area.top+area.height*(i/32*2+1)/80
            val rgb=read(x,y)
            ((rgb shr 16 and 255)+2*(rgb shr 8 and 255)+(rgb and 255))/4
        }
    }
    private val drift=maxOf(3,page.height/250)
    private val rows=cells.filter { area.contains(it.rect) && it.label.isNotBlank() &&
        it.rect.height in 1..page.height/10 && it.rect.width>0 &&
        !it.label.contains('¥') && !it.label.contains('￥') && !timer.containsMatchIn(it.label) }
    private val marks=rows.distinctBy { Triple(it.label,it.x/8,it.y/8) }
    // Don't infer the panel's extent from the activity or the cart list behind it.
    private val list=scrollList(page,area)
    private val scrollArea=list?.box() ?: area
    // This checks the physical swipe region, independent of badges and rotating copy.
    fun sameScrollArea(other:PanelView):Boolean {
        val a=scrollArea
        val b=other.scrollArea
        return page.identity==other.page.identity && (list==null)==(other.list==null) &&
            abs(a.left-b.left)<=drift && abs(a.right-b.right)<=drift &&
            abs(a.top-b.top)<=drift && abs(a.bottom-b.bottom)<=drift
    }
    val canGoUp get()=list?.optBoolean("scrollBackward")==true
    fun canContinue(forward:Boolean)=list?.optBoolean(if (forward) "scrollForward" else "scrollBackward")==true
    fun track(alternate:Boolean):Box {
        val b=scrollArea
        val x=b.left+b.width*(if (alternate) 43 else 73)/100
        val end=b.bottom-b.height/10
        val distance=minOf(page.height/3,b.height*3/5)
        if (distance<page.height/20) incomplete()
        return Box(x-1,end-distance,x+1,end)
    }
    fun samePlace(other:PanelView):Boolean {
        if (page.identity!=other.page.identity || anchor!=other.anchor || marks.isEmpty() ||
            abs(area.bottom-other.area.bottom)>drift) return false
        if (samples!=null && other.samples!=null &&
            samples.indices.count { abs(samples[it]-other.samples[it])>45 }>samples.size/20) return false
        fun covers(a:List<Cell>,b:List<Cell>)=a.all { c -> b.any {
            c.label==it.label && abs(c.x-it.x)<=drift && abs(c.y-it.y)<=drift &&
                c.selected==it.selected && c.checked==it.checked
        } }
        return covers(marks,other.marks) && covers(other.marks,marks)
    }
    /** Whether a swipe left this view in place. A whole opened sheet (shared) also holds
     * a rotating tip and a heading that slides under the sticky header and is OCR'd
     * only sometimes: compare only the lines both captures share. Each of them must
     * keep its place and state. Expansion checks keep the strict samePlace. */
    fun unmoved(other:PanelView):Boolean {
        if (!shared) return samePlace(other)
        if (page.identity!=other.page.identity || anchor!=other.anchor ||
            abs(area.bottom-other.area.bottom)>drift) return false
        if (samples!=null && other.samples!=null &&
            samples.indices.count { abs(samples[it]-other.samples[it])>45 }>samples.size/20) return false
        val common=marks.filter { c -> other.marks.any { it.label==c.label } }
        return common.map { it.label }.distinct().size>=2 && common.all { c -> other.marks.any {
            c.label==it.label && abs(c.x-it.x)<=drift && abs(c.y-it.y)<=drift &&
                c.selected==it.selected && c.checked==it.checked
        } }
    }
    // Only a disclosure in a specification group. Generic "more", service, address,
    // promotion, checkout, and the fixed footer are never tap targets.
    private fun belowOptions(c:Cell):Boolean {
        val heading=rows.filter { it.y<c.y && CartSku.specHeader.matches(it.label) }.maxByOrNull { it.y } ?: return false
        val group=rows.filter { it.y>heading.y && it.y<c.y }
        return c.y-heading.y<page.height*.4 && group.isNotEmpty() &&
            group.none { groupEnd.containsMatchIn(it.label) || ComparePage.unsafe.containsMatchIn(it.label) } &&
            (c.x in page.width/3..page.width*2/3 || group.any { abs(it.y-c.y)<page.height/36 })
    }
    fun fold():Cell? = rows.sortedBy { it.y }.firstOrNull { c ->
        val text=c.label.replace(" ","")
        c.rect.height<=page.height/16 && c.rect.width<=page.width/2 && c.checked==null &&
            !c.selected && disclosure.matches(text) && (explicit.containsMatchIn(text) ||
                text.startsWith("展开全部") && belowOptions(c) || rows.any { h -> h!==c && h.x<c.x && abs(h.y-c.y)<page.height/36 &&
                    CartSku.specHeader.matches(h.label.replace(" ","")) }) &&
            rows.none { it!==c && it.rect.overlaps(c.rect) && it.label!=c.label &&
                (ComparePage.unsafe.containsMatchIn(it.label) || it.checked!=null) }
    }
    fun rebindFold(c:Cell)=fold()?.takeIf { it.label==c.label && it.rect.overlaps(c.rect) &&
        abs(it.x-c.x)<=drift && abs(it.y-c.y)<=drift }
    companion object {
        private fun scrollList(page:ComparePage,area:Box)=page.nodes.filter {
            val r=it.box()
            val tolerance=maxOf(3,page.height/250)
            it.optBoolean("verticalScroll") && r.width>=area.width*.65 && r.height>=page.height/6 &&
                r.left>=area.left && r.right<=area.right &&
                r.top>=area.top-tolerance && r.bottom<=area.bottom+tolerance
        }.maxByOrNull { it.box().height }
        fun scrollBounds(page:ComparePage,area:Box)=scrollList(page,area)?.box()

        private val timer=Regex("""倒计时|\d{1,2}[:：]\d{2}[:：]\d{2}""")
        private val groupEnd=Regex("数量|地址|配送|服务|保障|优惠|运费|赠品|推荐|安装|换新|说明")
        private val explicit=Regex("规格|颜色|尺码|款式|型号|套餐|版本|容量|尺寸")
        private val disclosure=Regex("""(?:展开|查看|显示)(?:全部|更多)?(?:\d{1,3}[个种项款]?)?(?:规格|颜色|尺码|款式|型号|套餐|版本|容量|尺寸|选项)?[∨﹀⌄↓]?|更多(?:规格|颜色|尺码|款式|型号|套餐|版本|容量|尺寸)""")
        fun incomplete():Nothing=throw CompareHold("规格面板没有看全，未确认加购，请核对后继续","panel_incomplete")
    }
}

/** One uninterrupted pass. A limit, failed gesture, cycle or replaced window never counts as an edge. */
internal class PanelScan<T:Any>(
    private val view:(T)->PanelView,
    private val move:suspend (T,PanelMotion)->T,
    private val log:(String)->Unit,
    private val knownTop:(T)->Boolean={ false },
    private val rewindRefused:()->Boolean={ false }
) {
    private fun incomplete(reason:String):Nothing {
        log("panel_scan incomplete=$reason")
        PanelView.incomplete()
    }
    private suspend fun step(current:T,action:PanelMotion):T {
        val last=view(current)
        val result=move(current,action)
        val next=view(result)
        if (last.page.identity!=next.page.identity ||
            last.anchor!=null && next.anchor!=null && last.anchor!=next.anchor ||
            next.page.protected || next.page.blocked || !next.page.state.optBoolean("screenReady"))
            throw CompareHold("规格面板发生变化，正在等待重新核对","picker_changed")
        return result
    }
    private suspend fun advance(current:T,forward:Boolean):Pair<T,Boolean> {
        var live=current
        for (alt in listOf(false,true)) {
            val next=step(live,PanelMotion(forward,alt))
            // A refused gesture cannot cause movement, even if a banner or
            // OCR drift changed the image. Observe this frame before moving on.
            if (!forward && rewindRefused()) return next to false
            if (!forward && knownTop(next)) return next to true
            if (!view(live).unmoved(view(next))) return next to true
            live=next
        }
        if (view(live).canContinue(forward)) incomplete(if (forward) "forward_stalled" else "rewind_stalled")
        return live to false
    }
    private suspend fun top(start:T):T {
        var current=start
        repeat(MAX_PAGES) {
            if (rewindRefused()) return current
            if (knownTop(current)) {
                log("panel_scan top=matched")
                return current
            }
            val (fresh,moved)=advance(current,false)
            if (!moved) return fresh
            current=fresh
        }
        incomplete("rewind_limit")
    }
    suspend fun read(start:T,rewind:Boolean=false,observe:suspend (List<T>)->Boolean={ true }):List<T>? =
        inspect(start,rewind) { pages -> pages.last().takeIf { observe(pages) } }

    /** null stops this pass. A re-observation replaces its last frame for
     * both the next gesture and the remaining model/audit evidence. */
    suspend fun inspect(start:T,rewind:Boolean,observe:suspend (List<T>)->T?):List<T>? {
        var current=if (rewind || view(start).canGoUp) top(start) else start
        val pages=mutableListOf<T>()
        var expanded=0
        while (true) {
            val fold=view(current).fold()
            if (fold!=null) {
                if (++expanded>6) incomplete("fold_limit")
                val fresh=step(current,PanelMotion(expand=fold))
                if (view(fresh).samePlace(view(current)) || view(fresh).rebindFold(fold)!=null)
                    throw CompareHold("规格组未能展开，未重复点击","panel_fold")
                log("panel_scan expanded=$expanded")
                current=if (pages.isEmpty()) fresh else top(fresh)
                pages.clear()
                continue
            }
            if (pages.size>=MAX_PAGES) incomplete("page_limit")
            if (pages.any { view(it).unmoved(view(current)) }) incomplete("repeated_page")
            pages+=current
            log("panel_scan page="+pages.size)
            current=observe(pages.toList()) ?: return null
            pages[pages.lastIndex]=current
            val (fresh,moved)=advance(current,true)
            if (!moved) {
                pages[pages.lastIndex]=fresh
                log("panel_scan bottom=true pages="+pages.size)
                return pages
            }
            current=fresh
        }
    }
    companion object { const val MAX_PAGES=10 }
}
