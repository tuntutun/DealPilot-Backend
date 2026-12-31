package com.dealpilot.mobile

import kotlin.math.abs

/** IDs are local to one masked screenshot. The model has no coordinate or submit tool. */
internal data class PickerFrame(
    val page:ComparePage, val crop:ByteArray, val words:List<String>, val options:List<Cell>,
    val footer:Cell?, val sku:String?, val unavailable:Boolean, val panel:Boolean,
    val highlights:List<Int>, val modelSelection:String?=null,
    val viewport:PanelView=PanelView(page,VisualPicker.body(page),options,sku),
    val earlierSelections:List<String> = emptyList(), val group:GroupFrame=GroupFrame(),val jd:JdGroups?=null,
    val counts:Set<Int> = emptySet()
) {
    fun option(id:Int)=options.getOrNull(id-1)
    fun samePanel(next:PickerFrame)=panel && next.panel && page.identity==next.page.identity &&
        sku==next.sku && unavailable==next.unavailable && footer?.label==next.footer?.label
    val selected get()=highlights.map { options[it].label }.sorted()
    fun evidence()=(earlierSelections+selected+listOfNotNull(modelSelection)).distinct()
    private fun quantities()=counts+listOfNotNull(page.qty.takeIf { it>0 },jd?.quantity)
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
    fun sameProductAndCount(next:PickerFrame):Boolean {
        val qty=quantities()
        return samePanel(next) && qty.size<=1 && qty==next.quantities()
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

internal data class PickerMove(val before:PickerFrame,val label:String?,val alternate:Boolean=false,val motion:PanelMotion?=null) {
    // null means an interrupted port could not report whether it sent the tap.
    // Never replay such a tap or tell the model the option has been selected.
    var dispatched:Boolean?=null
}
// Retain progress only after the model and the live window have confirmed
// the same sheet. Resumption always takes a new screenshot before acting.
internal class PickerSession(val detail:ComparePage,var window:Int,val moves:MutableList<PickerMove>,
                             val progress:JdPickerProgress=JdPickerProgress()) {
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
    private val stockBanner=Regex("(?:该地区|当前地区|当前地址|所选(?:规格|商品)|当前(?:规格|商品))(?:暂时?|已)?(?:无货|缺货|库存不足|售罄|下架)")
    private val stockAction=Regex("^(?:无货订购|到货后?通知|通知我|库存不足|已售罄|售罄|无货|缺货|暂时无货|已下架)$")
    private val excluded=Regex("通知|无货|缺货|售罄|库存不足|下架|订购|购物|加车|返回|关闭|取消|收起|地址|运费|配送|数量|限购|赠品|服务|保障|安装|换新|更多|尺码表|选择尺码|说明|详情|店铺|首页|客服|推荐|适合|编号|价格|[¥￥]|已选|^[-+×＋－−]$")
    private val serial=Regex("""(?:编号|商品编码|SKU)[：:\s]*([0-9]{6,20})""",RegexOption.IGNORE_CASE)
    private val privateText=Regex("www[.]|登录|密码|人脸识别|滑块|验证码",RegexOption.IGNORE_CASE)
    private val thumbnailToken=Regex("[A-Za-z0-9]{1,2}")
    private fun safe(s:String)=ComparePage.safeText(s) && s.none(Char::isISOControl) &&
        !privateText.containsMatchIn(s)
    fun readable(p:ComparePage)=p.state.optBoolean("screenReady") && !p.isCartSurface() && !p.resultsHeader &&
        !p.protected && !p.blocked && !p.state.optBoolean("protectedShop") && !SkuEntry.directResult(p)
    fun body(p:ComparePage)=Box(0,p.height/4,p.width,p.height*86/100)
    fun area(p:ComparePage)=Box(0,p.height/10,p.width,p.height*96/100)
    fun frame(p:ComparePage,lines:List<Cell>,image:ByteArray,continuing:Boolean=false,pixel:(Int,Int)->Int):PickerFrame {
        val bounds=area(p)
        val rows=lines.filter { bounds.contains(it.rect) && it.rect.width>0 && it.rect.height>0 }.sortedBy { it.y }
        val h=p.height
        val w=p.width
        val footer=rows.singleOrNull { it.y>h*.81 && SkuEntry.isAdd(it.label) }
        val headings=rows.filter { (ComparePage.heading.matches(it.label.replace(" ","")) ||
            CartSku.specHeader.matches(it.label) || PickerEvidence.heading(it.label)) && it.y<h*.88 }
        val sku=rows.firstNotNullOfOrNull { serial.find(it.label)?.groupValues?.get(1) }
        val stop=rows.any { it.label.contains("加入购物车成功") || it.label.contains("已加入购物车") ||
            it.label in setOf("去结算","支付","确认购买","提交订单","去支付","同意并继续") }
        // Badges on other colours and sizes are part of the model's image,
        // never a veto on the selected item. A conflict triggers a fresh read.
        val unavailable=rows.any { c ->
            val text=c.label.replace(" ","")
            stockBanner.containsMatchIn(text) ||
                c.y>h*.865 && stockAction.matches(text)
        }
        val panel=readable(p) && !stop && (SkuEntry.opened(p) ||
            (headings.isNotEmpty() || sku!=null || continuing) && (footer!=null || unavailable ||
                rows.any { it.y>h*.81 && it.label in setOf("确定","确认") }) &&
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
            val eligible=c.rect.top>h*.25 && c.rect.bottom<h*.865 && c.rect.height<h*.08 &&
                (headings.any { it.y<c.rect.top } || continuing && c.rect.top>h*.32 &&
                    (headings.isEmpty() || p.pkg==Store.JD.pkg && PickerEvidence.codes(c.label).isNotEmpty())) && c !in headings && c.label.length in 1..48 &&
                safe(c.label) && !c.label.startsWith("展开") && !c.label.startsWith("查看") && !excluded.containsMatchIn(c.label) && !stockAction.matches(c.label) &&
                c.label.any(Char::isLetterOrDigit) && rows.none { it!==raw && it.rect.overlaps(c.rect) &&
                    (!ComparePage.safeText(it.label) || excluded.containsMatchIn(it.label)) }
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
            viewport=PanelView(p,body(p),landmarks,sku,pixel),group=PickerEvidence.group(rows,choices),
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
