package com.dealpilot.mobile

/** A pass is scoped to one selection. A new tap invalidates every earlier page. */
internal object PickerEvidence {
    // A whole informational line only. A variant containing the same words, a selection,
    // a checkable service or a new group is still evidence. Keep the original image for vision.
    private val rotatingTip=Regex("""(?:正品保证|售后无忧|破损包退换|破损包赔|(?:7|七|15|十五)天无理由退(?:货|换货)|(?:7|七)天价保|(?:倒计时)?\d{1,2}[:：]\d{2}[:：]\d{2})""")
    fun informational(c:Cell)=!c.selected && c.checked==null && rotatingTip.matches(c.label.replace(" ",""))
    private val countLabel=Regex("""(?:购买|商品)?数量[:：]?([1-9]\d{0,2})(?:件|双|个)?""")
    // Do not collapse contradictory counts to "unknown". A bare JD number only
    // counts inside its quantity control, never from a limit or a gift label alone.
    fun quantities(page:ComparePage,rows:List<Cell>):Set<Int> = buildSet {
        page.qty.takeIf { it>0 }?.let { add(it) }
        for (c in rows+page.cells) {
            countLabel.matchEntire(c.label.replace(" ",""))?.groupValues?.get(1)?.toIntOrNull()?.let { add(it) }
        }
        if (page.pkg==Store.JD.pkg) for (c in rows) {
            val count=c.label.toIntOrNull()?.takeIf { it in 1..999 } ?: continue
            if (c.y in page.height/5..page.height/3 && c.x in page.width/3..page.width*3/4 &&
                rows.any { it.x>c.x && kotlin.math.abs(it.y-c.y)<page.height/55 &&
                    (it.text in setOf("+","＋","增加数量") || it.label.startsWith("限购")) }) add(count)
        }
    }
    private val code=Regex("""(?<![A-Za-z0-9])[A-Za-z]{1,4}\d{3,7}-\d{2,4}(?![A-Za-z0-9])""")
    private val count=Regex("""(?:商品规格|规格|套餐|组合|套装)[(（](\d{1,2})[)）]""")
    private val variant=Regex("""(?:更多系列|系列|货号|款号|型号分类|商品款号|套装|组合装|颜色款式)(?:[(（]\d+[)）])?""")
    private val service=Regex("""(?:优选服务|增值服务|保障服务|可选服务|延保服务|安装服务|售后保障|换新服务|保洁服务)""")
    private val price=Regex("""\s*[¥￥]\s*\d{1,7}(?:\.\d{1,2})?\s*$""")
    private val fold=Regex("""^(?:展开|查看更多|显示更多|查看全部)""")
    fun codes(s:String)=code.findAll(s).map { it.value.uppercase() }.distinct().toList()
    fun article(product:SourceProduct):String? {
        val selected=codes(product.specs.joinToString(" "))
        return if (selected.isNotEmpty()) selected.singleOrNull()
        else codes(product.name+" "+product.item).singleOrNull()
    }
    fun heading(s:String)=variant.matches(s.replace(" ",""))
    fun service(s:String)=service.matches(s.replace(" ","").substringBefore("查看全部"))
    fun option(c:Cell):Cell {
        val name=c.label.replace(price,"").trim()
        return if (name!=c.label && name.any(Char::isLetter)) c.copy(text=name) else c
    }
    fun group(rows:List<Cell>, options:List<Cell>):GroupFrame {
        val end=rows.firstOrNull { service(it.label) }
        val core=rows.takeWhile { it!==end }
        val headers=core.filter { count.matches(it.label.replace(" ","")) }
        val header=headers.singleOrNull()
        val total=header?.let { count.matchEntire(it.label.replace(" ",""))!!.groupValues[1].toInt() }
        val blocked=headers.size>1 || core.any { fold.containsMatchIn(it.label) } ||
            end!=null && rows.dropWhile { it!==end }.any { it.checked==true || it.selected }
        val labels=options.filter { it.y>(header?.y ?: 0) && it.y<(end?.y ?: Int.MAX_VALUE) }
            .map { it.label.keyText() }
        return GroupFrame(total,labels,end!=null,blocked)
    }
    // Count only overlapping pages from a single explicitly numbered group.
    fun complete(pages:List<PickerFrame>):Int? {
        val last=pages.last()
        if (!last.group.ended || last.unavailable || last.footer==null || last.selected.isEmpty()) return null
        val covered=linkedSetOf<String>()
        var total:Int?=null
        var previous=emptyList<String>()
        for (p in pages) {
            val g=p.group
            if (g.blocked || p.viewport.fold()!=null || !p.samePanel(last)) return null
            if (g.total!=null) {
                if (total!=null && total!=g.total) return null
                total=g.total
            }
            if (total==null) continue
            if (g.labels.isEmpty() || previous.isNotEmpty() && previous.none { it in g.labels }) return null
            covered.addAll(g.labels)
            previous=g.labels
        }
        return total?.takeIf { it in 1..60 && covered.size==it && last.selected.any { s -> s.keyText() in covered } }
    }

    // READY hands the actual choices to the independent panel and pre-add
    // audits. A source specification is not evidence of a target selection.
    fun reviewable(pages:List<PickerFrame>,qty:Int)=pages.isNotEmpty() && pages.all {
        it.panel && it.acceptsQuantity(qty) && !(it.group.ended && it.group.blocked)
    }

    // If the series selector is on screen, never follow a size instruction for a different series.
    fun series(pages:List<PickerFrame>,goal:String):Boolean? {
        var unresolved=false
        for (page in pages.asReversed()) {
            val visible=page.options.flatMap { codes(it.label) }.distinct()
            if (visible.size<2 && goal !in visible) continue
            val selection=page.selected.flatMap { codes(it) }.distinct()
            // A long JD colour list can continue below the highlighted row.
            // Only look back within this read if the same SKU remains bound.
            if (selection.isEmpty() && goal !in visible && page.jd!=null && page.sku!=null &&
                pages.all { it.samePanel(page) }) {
                unresolved=true
                continue
            }
            if (visible.size>=2 || selection.isNotEmpty()) return selection.singleOrNull()==goal
        }
        return false.takeIf { unresolved }
    }

    /** A nearly uniform thumbnail warrants one fresh observation, never a product verdict. */
    fun placeholder(box:Box,pixel:(Int,Int)->Int):Boolean {
        var min=255
        var max=0
        for (x in 1..7) for (y in 1..7) {
            val rgb=pixel(box.left+box.width*x/20,box.top+box.height*y/10)
            val red=rgb shr 16 and 255
            val green=rgb shr 8 and 255
            val blue=rgb and 255
            min=minOf(min,minOf(red,green,blue))
            max=maxOf(max,maxOf(red,green,blue))
        }
        return min>=175 && max-min<18
    }
}

internal data class GroupFrame(val total:Int?=null,val labels:List<String> = emptyList(),
                              val ended:Boolean=false,val blocked:Boolean=false)
