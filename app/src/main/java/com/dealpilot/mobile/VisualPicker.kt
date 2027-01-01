package com.dealpilot.mobile

import kotlin.math.abs

/** All option IDs and visual proposals refer to this masked crop only. */
internal data class PickerFrame(
    val page:ComparePage, val crop:ByteArray, val words:List<String>, val options:List<Cell>,
    val footer:Cell?, val sku:String?, val unavailable:Boolean, val panel:Boolean,
    val highlights:List<Int>, val modelSelection:String?=null,
    val viewport:PanelView=PanelView(page,VisualPicker.body(page),options,sku),
    val earlierSelections:List<String> = emptyList(), val group:GroupFrame=GroupFrame(),val jd:JdGroups?=null,
    val counts:Set<Int> = emptySet(),
    val stamp:PickerStamp?=null, val visionSelection:List<String> = emptyList()
) {
    fun option(id:Int)=options.getOrNull(id-1)
    fun samePanel(next:PickerFrame)=panel && next.panel && page.identity==next.page.identity &&
        sku==next.sku && unavailable==next.unavailable && footer?.label==next.footer?.label
    val selected get()=highlights.map { options[it].label }.sorted()
    fun evidence()=visionSelection.ifEmpty { (earlierSelections+selected+listOfNotNull(modelSelection)).distinct() }
    fun sameVisionSheet(next:PickerFrame)=page.identity==next.page.identity &&
        PickerTouch.readable(page) && PickerTouch.readable(next.page)
    fun sameVisionContent(next:PickerFrame)=sameVisionSheet(next) && stamp?.sameContent(next.stamp)==true
    internal fun quantities()=counts+listOfNotNull(page.qty.takeIf { it>0 },jd?.quantity)
    // A WebView may only expose the quantity to the independent visual audit. Never
    // infer 1 from missing text, accept conflicting counts or lose a known count.
    fun acceptsQuantity(expected:Int)=expected>0 && quantities().all { it==expected }
    private fun variants()=options.filterIndexed { i,c -> i in highlights || !PickerEvidence.informational(c) }
    private fun labels()=variants().map { it.label }.sorted()
    private fun sameGroup(next:PickerFrame)=group.total==next.group.total && group.ended==next.group.ended &&
        group.blocked==next.group.blocked && jd?.article==next.jd?.article && jd?.series==next.jd?.series &&
        jd?.colors==next.jd?.colors && jd?.selectedSize==next.jd?.selectedSize &&
        viewport.fold()?.label==next.viewport.fold()?.label
    // After a gesture the viewport can legitimately contain a different group. Only
    // a stable product and count can be rescanned; this never permits a click.
    fun rebindMismatch(next:PickerFrame):String? {
        val qty=quantities()
        return when {
            page.identity!=next.page.identity -> "window"
            !panel || !next.panel -> "panel"
            sku!=next.sku -> "sku"
            qty.size>1 || qty!=next.quantities() -> "quantity"
            unavailable!=next.unavailable -> "stock"
            footer?.label!=next.footer?.label -> "footer"
            else -> null
        }
    }
    fun sameProductAndCount(next:PickerFrame)=rebindMismatch(next)==null

    // Navigation uses a fresh, bounded scroll track, never an old target coordinate.
    // Keep sameView/sameScrollPosition for evidence, taps and add-to-cart checks.
    fun scrollRejection(next:PickerFrame):String? {
        rebindMismatch(next)?.let { return it }
        if (next.page.protected || next.page.blocked || !next.page.state.optBoolean("screenReady"))
            return "protected"
        if (!viewport.sameScrollArea(next.viewport)) return "scroll_area"
        if (viewport.fold()?.label!=next.viewport.fold()?.label) return "fold"
        if (page.selected.sorted()!=next.page.selected.sorted() || selected!=next.selected) return "selection"
        if (sameScrollPosition(next)) return null
        if (sku==null && selected.isEmpty()) return "unbound"
        // A stable product alone does not prove the user hasn't moved to another section.
        val tolerance=maxOf(3,page.height/250)
        val common=options.filter { a -> next.options.any { b ->
            a.label==b.label && a.selected==b.selected && a.checked==b.checked &&
                abs(a.x-b.x)<=tolerance && abs(a.y-b.y)<=tolerance
        } }
        return if (common.any { it.label in selected } || common.distinctBy { it.label }.size>=2)
            null else "option_position"
    }
    /** A selection needs a SKU or highlight anchor. If neither is available,
     * retain all option labels for comparison, independently of OCR order. */
    fun sameChoice(next:PickerFrame)=sameProductAndCount(next) && selected==next.selected &&
        sameGroup(next) && page.selected.sorted()==next.page.selected.sorted() &&
        (sku!=null || selected.isNotEmpty() || labels()==next.labels())
    fun sameView(next:PickerFrame)=sameChoice(next) && labels()==next.labels()
    /** Diagnostics only: how many option labels appeared or disappeared. */
    fun drift(next:PickerFrame):String {
        val a=options.map { it.label }.toSet()
        val b=next.options.map { it.label }.toSet()
        return "added="+(b-a).size+" removed="+(a-b).size+" place="+viewport.samePlace(next.viewport)
    }
    // Only a scroll may ignore a changing delivery/gift banner above the series.
    // Keep every option, highlight, heading and the sticky SKU/quantity bound.
    fun sameScrollPosition(next:PickerFrame):Boolean {
        if (!sameView(next)) return false
        if (viewport.samePlace(next.viewport)) return true
        if (page.pkg!=Store.JD.pkg) return false
        val a=jd ?: return false
        val b=next.jd ?: return false
        if (a.quantity!=b.quantity) return false
        if (sku==null || a.quantity==null || a.colors==null || footer==null ||
            unavailable || group.blocked || group.ended || group!=next.group ||
            viewport.fold()!=null || next.viewport.fold()!=null ||
            a.copy(seriesY=b.seriesY,colorY=b.colorY)!=b) return false
        val drift=maxOf(3,page.height/250)
        if (abs((a.colorY ?: return false)-(b.colorY ?: return false))>drift) return false
        if (a.seriesY!=null || b.seriesY!=null) {
            if (a.series==null || abs((a.seriesY ?: return false)-(b.seriesY ?: return false))>drift) return false
        }
        val articles=options.filter { it.y>a.colorY }.flatMap { PickerEvidence.codes(it.label) }.distinct()
        return articles.size>=(if (a.series==null) 2 else 1) &&
            variants().zip(next.variants()).all { (x,y) ->
                x.label==y.label && x.selected==y.selected && x.checked==y.checked &&
                    abs(x.x-y.x)<=drift && abs(x.y-y.y)<=drift
            }
    }
    fun sameButton(next:PickerFrame,expectedQty:Int):Boolean {
        val a=footer ?: return false
        val b=next.footer ?: return false
        return !unavailable && evidence().isNotEmpty() && sameView(next) &&
            acceptsQuantity(expectedQty) && next.acceptsQuantity(expectedQty) &&
            (modelSelection==null || next.options.count { it.label==modelSelection }==1) &&
            (earlierSelections.isEmpty() || sku!=null && selected.isNotEmpty() || viewport.samePlace(next.viewport)) &&
            a.rect.overlaps(b.rect) && SkuEntry.isAdd(a.label) &&
            (options.isNotEmpty() || earlierSelections.isNotEmpty()) && abs(a.x-b.x)<page.width/40 && abs(a.y-b.y)<page.height/60
    }
}

internal data class PickerMove(val before:PickerFrame,val label:String?,val alternate:Boolean=false,val motion:PanelMotion?=null,
                               val touch:PickerTouch?=null,val visualMotion:Boolean=false) {
    // null means an interrupted port could not report whether it sent the tap.
    // Never replay such a tap or tell the model the option has been selected.
    var dispatched:Boolean?=null
    var tapRefusal:PickerRefusal?=null
}
// Retain progress only after the model and the live window have confirmed
// the same sheet. Resumption always takes a new screenshot before acting.
internal class PickerSession(val detail:ComparePage,var window:Int,val moves:MutableList<PickerMove>,
                             val progress:JdPickerProgress=JdPickerProgress()) {
    // Only for visual comparison. A before image is never a current page or a tap box.
    var previousTap=""
    var beforeTap:PickerFrame?=null
    var retryableTap=false
    val retried=mutableSetOf<String>()
    var unresolvedFrame:PickerFrame?=null
    var unresolvedReads=0
    var recheck=""
    val visionTaps=mutableSetOf<String>()
    var rescans=0
    /** A rewind was refused once in this sheet; later resumes read from where it is. */
    var rewindRefused=false
    /** Reported closed to the user; only a sheet they reopen themselves may rebind the window. */
    var closed=false
}
internal class PickerRoute(val detail:ComparePage,val moves:List<PickerMove>,val chosen:PickerFrame,
                           val pages:List<PickerFrame> = emptyList(),val revision:Int=-1) {
    fun photos(live:PickerFrame)=pages.dropLast(1).map { it.crop }+live.crop
    val labels=moves.mapNotNull { it.label }.distinct()
}

internal object VisualPicker {
    private val stockBanner=Regex("(?:该|当前|所选|本)(?:地区|地址|规格|商品|款式|型号)(?:暂时?|已)?(?:无货|缺货|无库存|库存不足|售罄|售完|下架)")
    private val stockAction=Regex("无货订购|到货后?通知|通知我|库存不足|已?售罄|已?售完|(?:暂时?)?无(?:货|库存)|缺货|已下架")
    private val excluded=Regex("通知|无货|缺货|售罄|售完|无库存|库存不足|下架|订购|购物|加车|返回|关闭|取消|收起|地址|运费|配送|数量|限购|赠品|服务|保障|安装|换新|更多|尺码表|选择尺码|说明|详情|店铺|首页|客服|推荐|适合|编号|价格|[¥￥]|已选|^[-+×＋－−]$")
    private val serial=Regex("""(?:编号|商品编码|SKU)[：:\s]*([0-9]{6,20})""",RegexOption.IGNORE_CASE)
    private val privateText=Regex("www[.]|登录|密码|人脸识别|滑块|验证码",RegexOption.IGNORE_CASE)
    private val thumbnailToken=Regex("[A-Za-z0-9]{1,2}")
    private fun safe(s:String)=ComparePage.safeText(s) && s.none(Char::isISOControl) &&
        !privateText.containsMatchIn(s)
    fun readable(p:ComparePage)=p.state.optBoolean("screenReady") && !p.isCartSurface() && !p.resultsHeader &&
        !p.protected && !p.blocked && !p.state.optBoolean("protectedShop") && !SkuEntry.directResult(p)
    fun body(p:ComparePage)=Box(0,p.height/4,p.width,p.height*86/100)
    fun area(p:ComparePage)=Box(0,p.height/10,p.width,p.height*96/100)

    private fun controlTop(p:ComparePage,action:Cell)=p.nodes.asSequence()
        .filter { it.optBoolean("clickable") && !it.optBoolean("verticalScroll") }
        .map { it.box() }.filter {
            it.top>=p.height*.68 && it.height<=p.height/6 && it.width>=p.width/6 &&
                action.x in it.left until it.right && action.y in it.top until it.bottom
        }.minOfOrNull { it.top }

    // A text box can be much smaller than its fixed button. Prefer the
    // containing control, reserving padding above an OCR-only caption. No
    // distinct footer means we keep the conservative default swipe area.
    private fun body(p:ComparePage,action:Cell?):Box {
        val fallback=body(p)
        if (action==null) return fallback
        val native=controlTop(p,action)
        val bottom=minOf(action.rect.top,native ?: (action.rect.top-p.height/72))
        return fallback.copy(bottom=bottom).takeIf { it.height>=p.height/6 } ?: fallback
    }

    fun frame(p:ComparePage,lines:List<Cell>,image:ByteArray,continuing:Boolean=false,pixel:(Int,Int)->Int)=
        read(p,lines,image,continuing,false,pixel)

    fun visionFrame(p:ComparePage,lines:List<Cell>,image:ByteArray,pixel:(Int,Int)->Int)=
        read(p,lines,image,false,true,pixel)

    private fun read(p:ComparePage,lines:List<Cell>,image:ByteArray,continuing:Boolean,vision:Boolean,
                     pixel:(Int,Int)->Int):PickerFrame {
        val bounds=area(p)
        val rows=lines.filter { bounds.contains(it.rect) && it.rect.width>0 && it.rect.height>0 }.sortedBy { it.y }
        val h=p.height
        val w=p.width
        val actions=rows.filter { it.y>h*.81 && (SkuEntry.isAdd(it.label) || it.label in setOf("确定","确认")) }
        val action=actions.minByOrNull { it.rect.top }
        val body=body(p,action)
        val scroll=PanelView.scrollBounds(p,body)
        val disabledBoxes=p.nodes.filter { !it.optBoolean("enabled",true) && (it.optBoolean("clickable") || p.label(it).isNotBlank()) }
            .map { it.box() }
        fun disabled(c:Cell)=disabledBoxes.any { c.x in it.left until it.right && c.y in it.top until it.bottom }
        val footer=actions.singleOrNull { SkuEntry.isAdd(it.label) }?.takeUnless(::disabled)
        if (vision) {
            // Only keep the shop/quantity evidence and the physical safety map.
            // No option catalogue, colour detector, inferred stock or SKU gates.
            val shops=rows.map { it.label }.filter { safe(it) && ComparePage.shopName.matches(it) }.distinct().take(8)
            return PickerFrame(p,image,shops,emptyList(),footer,null,false,false,emptyList(),
                viewport=PanelView(p,body,emptyList()),counts=PickerEvidence.quantities(p,rows),
                stamp=PickerStamp(p,body,lines,pixel))
        }
        val headings=rows.filter { (ComparePage.heading.matches(it.label.replace(" ","")) ||
            CartSku.specHeader.matches(it.label) || PickerEvidence.heading(it.label)) && it.rect.bottom<=body.bottom }
        val sku=rows.firstNotNullOfOrNull { serial.find(it.label)?.groupValues?.get(1) }
        val stop=rows.any { it.label.contains("加入购物车成功") || it.label.contains("已加入购物车") ||
            it.label in setOf("去结算","支付","确认购买","提交订单","去支付","同意并继续") }
        // Clipped stock badges inside the list concern individual variants.
        // Keep them in the image for the model, separate from global stock actions.
        val unavailable=rows.any { c ->
            val text=c.label.replace(" ","")
            stockBanner.containsMatchIn(text) || stockAction.matches(text) && c.y>h*.81 &&
                (action==null || c.rect.bottom>body.bottom || scroll!=null && c.rect.top>=scroll.bottom ||
                    c.rect.width>=w/4 || c.selected || c.checked==true || text.contains("通知") ||
                    text.contains("订购") || scroll==null && controlTop(p,c)!=null)
        }
        val panel=readable(p) && !stop && (SkuEntry.opened(p) ||
            (headings.isNotEmpty() || sku!=null || continuing) && (action!=null || unavailable) &&
                rows.none { it.y>h*.81 && GuidedSurface.namedCartControl(it.label) })
        val serviceTop=rows.firstOrNull { PickerEvidence.service(it.label) }?.rect?.top ?: h
        // JD's article grids contain OCR fragments from the thumbnail artwork
        // (e.g. L7, C, 2). Limit the exclusion to a proven multi-column colour
        // grid. Short sizes in the next group remain selectable.
        val grid=if (p.pkg==Store.JD.pkg) headings.firstOrNull { it.label.startsWith("颜色") } else null
        val gridEnd=if (grid!=null) headings.firstOrNull { it.y>grid.y }?.y ?: serviceTop else 0
        val codes=if (grid==null) emptyList() else rows.filter {
            it.y>grid.y && it.y<gridEnd && PickerEvidence.codes(it.label).size==1
        }
        val multiColumn=codes.any { a -> codes.any { b ->
            a.label!=b.label && abs(a.x-b.x)>w/5 && abs(a.y-b.y)<h/60
        } }
        val landmarks=rows.filterNot { c ->
            (PickerEvidence.informational(c) || multiColumn && grid!=null && c.y>grid.y && c.y<gridEnd &&
                !c.selected && c.checked==null && thumbnailToken.matches(c.label)) && !p.chosen(c.label)
        }
        val choices=landmarks.filter { it.rect.bottom<=serviceTop }.mapNotNull { raw ->
            val c=PickerEvidence.option(raw)
            val eligible=body.contains(c.rect) && scroll?.contains(c.rect)!=false && c.rect.height<h*.08 && !disabled(c) &&
                (headings.any { it.y<c.rect.top } || continuing && c.rect.top>h*.32 &&
                    (headings.isEmpty() || p.pkg==Store.JD.pkg && PickerEvidence.codes(c.label).isNotEmpty())) && c !in headings && c.label.length in 1..48 &&
                safe(c.label) && !c.label.startsWith("展开") && !c.label.startsWith("查看") && !excluded.containsMatchIn(c.label.replace(" ","")) &&
                c.label.any(Char::isLetterOrDigit) && rows.none { it!==raw && it.rect.overlaps(c.rect) &&
                    (!ComparePage.safeText(it.label) || excluded.containsMatchIn(it.label.replace(" ",""))) }
            c.takeIf { eligible }
        }.take(60)
        // Compare chip emphasis across fresh frames, not advertisements or countdown pixels.
        val highlights=choices.mapIndexedNotNull { i,c ->
            val r=c.rect
            var accent=0
            for (y in maxOf(0,r.top-h/80)..minOf(h-1,r.bottom+h/80) step 3)
                for (x in maxOf(0,r.left-w/40)..minOf(w-1,r.right+w/40) step 3) {
                    val rgb=pixel(x,y)
                    if ((rgb shr 16 and 255)-(rgb shr 8 and 255)>75) accent++
                }
            i.takeIf { accent>10 || c.selected || c.checked==true || p.chosen(c.label) }
        }
        val counts=PickerEvidence.quantities(p,rows)
        return PickerFrame(p,image,landmarks.map { it.label }.filter(::safe).distinct().take(32),
            choices,footer,sku,unavailable,panel,highlights,
            viewport=PanelView(p,body,landmarks,sku,pixel),group=PickerEvidence.group(rows,choices),
            jd=if (p.pkg==Store.JD.pkg) JdGroups.read(rows,choices,highlights,counts) else null,
            counts=counts)
    }
    fun rebound(old:PickerFrame,fresh:PickerFrame,label:String):Cell? {
        if (!old.sameChoice(fresh)) return null
        val a=old.options.singleOrNull { it.label==label } ?: return null
        return fresh.options.singleOrNull { it.label==label }?.takeIf { a.rect.overlaps(it.rect) &&
            abs(a.x-it.x)<old.page.width/40 && abs(a.y-it.y)<old.page.height/60 }
    }
}
