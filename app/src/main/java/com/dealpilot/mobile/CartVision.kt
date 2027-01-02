package com.dealpilot.mobile

import kotlin.math.abs
import org.json.JSONArray
import org.json.JSONObject

/** A transient, masked shopping area. IDs only refer to cells on this observation.
 * Nothing returned by the network is a touch coordinate or a purchase control. */
internal data class CartScene(val site:Store, val window:Int, val w:Int, val h:Int, val area:Box,
                             val parts:List<Part>, val photo:ByteArray, val inventoryCanScroll:Boolean=false) {
    data class Part(val cell:Cell, val arrow:Box?)
    fun context(attempt:Int,rowRead:Boolean=false):JSONObject {
        val items=parts.mapIndexed { i,part ->
            val c=part.cell
            val mark=c.checked!=null
            JSONObject().put("id",i+1).put("text",if (mark) "" else c.text)
                .put("kind",when (c.checked) {
                    true -> "checked"
                    false -> "unchecked"
                    null -> if (part.arrow!=null) "arrow" else "text"
                })
                .put("x",(c.x-area.left)*1000/area.width).put("y",(c.y-area.top)*1000/area.height)
        }
        val context=JSONObject().put("attempt",attempt).put("cells",JSONArray(items))
        return if (rowRead) context.put("rowRead",true) else context
    }

    fun targetChoice(result:JSONObject,target:CartTarget):CartRowFocus? {
        if (result.optString("action")!="FOUND" || result.has("qty")) return null
        fun item(key:String)=parts.getOrNull(result.optInt(key,0)-1)?.cell
        val mark=item("mark") ?: return null
        val title=item("title") ?: return null
        val spec=item("spec") ?: return null
        val shop=item("shop") ?: return null
        if (mark.checked==null || listOf(shop,title,spec).any { it.checked!=null } ||
            !CartFocus.plausible(title,spec,mark,w) || !CartSku.specLine(spec,w,h) ||
            shop.y>=title.y || shop.text.storeKey()!=target.shop.storeKey() ||
            !target.matches(listOf(title.text,spec.text))) return null
        return CartRowFocus(site,window,shop.text,title.text,spec.text)
    }

    /** rowRead lets the model skip an available arrow when the row summary is complete. */
    fun choice(decision:JSONObject,rowRead:Boolean=false,returnCheck:Boolean=false):CartFocus? {
        val read=when (decision.optString("action")) {
            "OPEN_SPEC" -> false
            "READ_ROW" -> true
            else -> return null
        }
        fun part(name:String)=parts.getOrNull(decision.optInt(name,0)-1)
        val mark=part("mark")?.cell ?: return null
        val title=part("title")?.cell ?: return null
        val spec=part("spec") ?: return null
        if (decision.has("qty") || returnCheck && !read) return null
        if (mark.checked!=true || title.checked!=null || spec.cell.checked!=null ||
            title==spec.cell || !read && spec.arrow==null || read && spec.arrow!=null && !rowRead ||
            !CartFocus.plausible(title,spec.cell,mark,w) || !CartSku.specLine(spec.cell,w,h)) return null
        // A truncated summary cannot establish a selection alone. On return we already have the sheet.
        if (!returnCheck && read && spec.arrow==null && (spec.cell.text.contains("…") || spec.cell.text.contains(".."))) return null
        return CartFocus(site,window,title.text,spec.cell.text,read,openable=!returnCheck && spec.arrow!=null)
    }

    companion object {
        private val endOfCart=Regex("为您推荐|你可能还喜欢|更多推荐|好物推荐|推荐商品|没有更多了|到底了")
        fun inventoryEnd(cells:List<Cell>,h:Int)=minOf(CandidateBinding.productEnd(cells,h),
            cells.filter { endOfCart.containsMatchIn(it.label) }.minOfOrNull { it.rect.top } ?: h)

        fun prepare(site:Store,window:Int,w:Int,h:Int,cells:List<Cell>,
                    arrow:(Cell)->Box?,crop:(Box)->ByteArray) = prepare(site,window,w,h,cells,false,arrow,crop)

        fun prepare(site:Store,window:Int,w:Int,h:Int,cells:List<Cell>,inventory:Boolean,
                    arrow:(Cell)->Box?, crop:(Box)->ByteArray):CartScene {
            val foot=cells.singleOrNull { CartSku.checkoutCount(it,w,h)!=null }
            val end=if (inventory) inventoryEnd(cells,h) else h
            val bottom=minOf(end,foot?.rect?.top ?: h*85/100,h*85/100).coerceAtLeast(if (inventory) 0 else h/3)
            if (inventory && bottom<=h/9)
                throw CompareHold("请露出购物车商品区域，未查看推荐列表","cart_recommendations")
            val marks=cells.filter { (it.checked==true || inventory && it.checked==false) &&
                it.x<w*.16 && it.y in h/9 until bottom }
            val size=if (inventory) minOf(h*66/100,bottom-h/9) else minOf(h*66/100,maxOf(w*3/5,h*36/100))
            val center=if (inventory) h/9+size/2 else marks.maxOfOrNull { it.y } ?: h/2
            val top=(center-size/2).coerceIn(h/9,maxOf(h/9,bottom-size))
            val box=Box(0,top,w,minOf(bottom,top+size))
            val parts=cells.asSequence().filter { c ->
                box.contains(c.rect) && c.rect.width>0 && c.rect.height>0 &&
                    (c in marks || c.checked==null && c.text.length in 1..120 &&
                    c.text.none { it.isISOControl() } && !ComparePage.personal.containsMatchIn(c.text) &&
                    !ComparePage.gate.containsMatchIn(c.text) && !c.text.contains("验证码"))
            }.distinctBy { it.rect to it.text }.sortedBy { abs(it.y-center) }.take(80)
                .sortedBy { it.y }.map { c ->
                    val target=if (CartSku.specLine(c,w,h)) arrow(c) else null
                    Part(c,target?.takeIf { CartSpecArrow.aligned(w,c,it,cells) })
                }.toList()
            val canScroll=inventory && foot!=null && end==h && parts.any { it.cell.checked!=null } &&
                cells.none { Regex("计算中|更新中|正在加载|加载失败|网络异常").containsMatchIn(it.text) }
            return CartScene(site,window,w,h,box,parts,crop(box),canScroll)
        }
    }
}

/** The model nominates text only. Reconstruct a unique row from fresh local
 * evidence on every read. A failed binding can never mean an empty cart. */
internal data class CartRowFocus(val site:Store,val window:Int,val shop:String,val title:String,val spec:String) {
    // Compare the same live text pixels immediately before tapping a ring.
    // Exclude thumbnails, promotional timers, totals and the floating ball.
    fun stamp(row:SkuRow,pixel:(Int,Int)->Int):Long {
        var value=1L
        for (box in listOfNotNull(row.titleBox,row.arrow))
            for (y in box.top until box.bottom step 3) for (x in box.left until box.right step 3)
                value=value*31+pixel(x,y)
        return value
    }

    fun bind(w:Int,h:Int,cells:List<Cell>,target:CartTarget):Inventory? {
        if (cells.any { Regex("计算中|更新中|正在加载|加载失败|网络异常").containsMatchIn(it.text) }) return null
        val foot=cells.singleOrNull { CartSku.checkoutCount(it,w,h)!=null } ?: return null
        val count=CartSku.checkoutCount(foot,w,h) ?: return null
        val body=cells.filter { it.y>h*.09 && it.y<minOf(foot.rect.top-h/80,h*85/100) }
        val marks=body.filter { it.checked!=null && it.x<w*.16 }
        val candidates=body.filter { it.checked==null && it.text.keyText()==title.keyText() }
        val summaries=body.filter { CartSku.specLine(it,w,h) && it.text.keyText()==spec.keyText() }
        val rows=candidates.flatMap { name -> summaries.mapNotNull { line ->
            val header=body.filter { it.checked==null && it.rect.left<w*.32 && it.y<name.rect.top &&
                (it.text.storeKey()==shop.storeKey() || ComparePage.shopName.matches(it.label)) }.maxByOrNull { it.y }
            if (header==null || header.text.storeKey()!=shop.storeKey() || name.y-header.y>w*2/5 ||
                line.text.contains("…") || line.text.contains("..")) return@mapNotNull null
            val mark=marks.singleOrNull { it.y in name.rect.top..line.rect.bottom+h/24 } ?: return@mapNotNull null
            if (!CartFocus.plausible(name,line,mark,w) || mark.x !in 1..w*14/100 ||
                Regex("全选|全店|店铺").containsMatchIn(mark.text) ||
                body.any { it.y in name.rect.top..line.y+w/6 && (Regex("失效|已下架|已售罄").containsMatchIn(it.text) ||
                    it.rect.left in w/12..w/4 && abs(it.y-mark.y)<w/45 && ComparePage.shopName.matches(it.label)) })
                return@mapNotNull null
            val crop=Box(w/10,name.rect.top-h/160,w*97/100,minOf(foot.rect.top-h/100,line.rect.bottom+h/110))
            val row=SkuRow(name.text,line.text,header.text,if (mark.checked==true) count else 0,
                crop,line.rect,null,titleBox=name.rect,summaryOnly=true)
            if (!Box(0,0,w,h).contains(name.rect) || !crop.contains(line.rect) ||
                !target.owns(row) || !target.matches(listOf(row.title,row.sku)))
                return@mapNotNull null
            CartMark(row,mark.rect,mark.checked==true,this)
        } }
        val found=rows.singleOrNull() ?: return null
        val extra=marks.filter { it.checked==true && it.rect!=found.box }
        if (found.checked) {
            if (count<=0 || extra.isNotEmpty() && (extra.size!=1 ||
                CartSku.header(extra.single(),found.row.crop.top,w,body)==null)) return null
        } else if (count!=0 || extra.isNotEmpty()) return null
        return Inventory(found,count)
    }
}

/** Rebind the model's semantic choice from fresh evidence, including after a scroll.
 * Don't cache the old position, a bitmap or a price. */
internal data class CartFocus @JvmOverloads constructor(
    val site:Store, val window:Int, val title:String, val summary:String,
    val readOnly:Boolean, val openable:Boolean=false, val returnCheck:Boolean=false
) {
    companion object {
        fun plausible(name:Cell,spec:Cell,mark:Cell,w:Int):Boolean =
            name.text.count { it.isLetterOrDigit() }>=2 && name.rect.left>w/5 && spec.y>name.y &&
                spec.y-name.y<=w/3 && mark.x<w*.16 && mark.y in name.rect.top-w/18..spec.y+w/5 &&
                !ComparePage.personal.containsMatchIn(name.text) && !ComparePage.gate.containsMatchIn(name.text) &&
                !Regex("结算|付款|下单|删除|已下架|已失效|[￥¥]").containsMatchIn(name.text)
    }
    // A clipped ellipsis can alternate between "「.", "…" and no glyph in OCR.
    // Never use a prefix, drop a letter/digit or relax the pre-tap comparison.
    private fun sameOnReturn(first:String,second:String):Boolean {
        val a=first.keyText()
        val b=second.keyText()
        if (a==b) return true
        val text=a.trimEnd('…','.','「')
        return text.count { it.isLetterOrDigit() }>=6 && text==b.trimEnd('…','.','「') &&
            maxOf(a.length,b.length)-text.length<=4
    }
    fun forReturn(saved:SkuRow):CartFocus? {
        if (!readOnly || !sameOnReturn(saved.title,title) || !sameOnReturn(saved.sku,summary)) return null
        return copy(title=saved.title,summary=saved.sku,readOnly=true,openable=false,returnCheck=true)
    }
    fun bind(w:Int,h:Int,cells:List<Cell>,arrow:(Cell)->Box?):SkuRow {
        fun reject(reason:String):Nothing=throw CompareHold("正在重看勾选商品和规格","focus_"+reason)
        fun matches(actual:String,expected:String) = if (returnCheck && readOnly && !openable)
            sameOnReturn(actual,expected) else actual.keyText()==expected.keyText()
        val (foot,qty)=CartSku.selectedCheckout(site,w,h,cells)
        val body=cells.filter { it.y>h*.09 && it.y<minOf(foot.rect.top-h/80,h*85/100) }
        val marks=body.filter { it.checked==true && it.x<w*.16 && !Regex("全选|全店|店铺").containsMatchIn(it.text) }
        val names=body.filter { it.checked==null && matches(it.text,title) }
        val specs=body.filter { matches(it.text,summary) && CartSku.specLine(it,w,h) }
        val rows=marks.flatMap { mark -> names.flatMap { name -> specs.mapNotNull { spec ->
            if (!plausible(name,spec,mark,w)) return@mapNotNull null
            if (body.any { it!==mark && it.checked!=null && it.x<w*.16 && it.y in name.rect.top..spec.y+w/6 })
                return@mapNotNull null
            Triple(mark,name,spec)
        } } }
        val (mark,name,spec)=rows.singleOrNull() ?: reject("binding")
        val extra=marks.filter { it!==mark }
        val shop=if (extra.isEmpty()) null else extra.singleOrNull()?.let {
            CartSku.header(it,name.rect.top,w,body)
        } ?: reject("extra_check")
        if (body.any { it.checked==null && it.rect.left in w/12..w/4 && abs(it.y-mark.y)<w/45 &&
                ComparePage.shopName.matches(it.label) }) reject("header")
        // An absent arrow permits a read of the row summary only. Never dispatch that box.
        val target=if (readOnly) spec.rect else arrow(spec) ?: reject("arrow")
        val region=Box(w/10,name.rect.top-h/160,w*97/100,minOf(foot.rect.top-h/100,spec.rect.bottom+h/110))
        if (!region.contains(target) || !readOnly && !CartSpecArrow.aligned(w,spec,target,cells))
            reject("region")
        if (body.any { it.x>w*.6 && it.y in name.rect.top..spec.y+w/6 &&
                (it.text.contains("失效") || it.text.contains("已下架")) }) reject("inactive")
        val store=shop ?: body.filter { it.rect.left<w*.32 && name.rect.top-it.y in w/40..w*2/5 &&
            ComparePage.shopName.matches(it.label) }.maxByOrNull { it.y }
        return SkuRow(title,summary,store?.label.orEmpty(),qty,region,target,
            CartReader.footer(site,cells,w,h,foot),summaryOnly=readOnly)
    }
}
