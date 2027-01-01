package com.dealpilot.mobile

import kotlin.math.abs
import org.json.JSONArray
import org.json.JSONObject

/** A transient, masked shopping area. IDs only refer to cells on this observation.
 * Nothing returned by the network is a touch coordinate or a purchase control. */
internal data class CartScene(val site:Store, val window:Int, val w:Int, val h:Int, val area:Box,
                             val parts:List<Part>, val photo:ByteArray) {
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
            shop.y>=title.y || shop.text.storeKey()!=target.shop.storeKey()) return null
        val compact=site==Store.JD && mark.checked==true &&
            target.compactSku(shop.text,title.text,spec.text)
        if (!compact && !target.matches(listOf(title.text,spec.text))) return null
        return CartRowFocus(site,window,shop.text,title.text,spec.text,compact)
    }

    /** rowRead lets the model skip an available arrow when the row summary is complete. */
    fun choice(decision:JSONObject,rowRead:Boolean=false):CartFocus? {
        val read=when (decision.optString("action")) {
            "OPEN_SPEC" -> false
            "READ_ROW" -> true
            else -> return null
        }
        fun part(name:String)=parts.getOrNull(decision.optInt(name,0)-1)
        val mark=part("mark")?.cell ?: return null
        val title=part("title")?.cell ?: return null
        val spec=part("spec") ?: return null
        if (decision.has("qty")) return null
        if (mark.checked!=true || title.checked!=null || spec.cell.checked!=null ||
            title==spec.cell || !read && spec.arrow==null || read && spec.arrow!=null && !rowRead ||
            !CartFocus.plausible(title,spec.cell,mark,w) || !CartSku.specLine(spec.cell,w,h)) return null
        // Without an arrow nothing can be opened later, so an elided summary is never read.
        if (read && spec.arrow==null && (spec.cell.text.contains("…") || spec.cell.text.contains(".."))) return null
        return CartFocus(site,window,title.text,spec.cell.text,read,openable=spec.arrow!=null)
    }

    companion object {
        fun prepare(site:Store,window:Int,w:Int,h:Int,cells:List<Cell>,
                    arrow:(Cell)->Box?,crop:(Box)->ByteArray) = prepare(site,window,w,h,cells,false,arrow,crop)

        fun prepare(site:Store,window:Int,w:Int,h:Int,cells:List<Cell>,inventory:Boolean,
                    arrow:(Cell)->Box?, crop:(Box)->ByteArray):CartScene {
            val foot=cells.singleOrNull { CartSku.checkoutCount(it,w,h)!=null }
            val bottom=minOf(foot?.rect?.top ?: h*85/100,h*85/100).coerceAtLeast(h/3)
            val marks=cells.filter { (it.checked==true || inventory && it.checked==false) &&
                it.x<w*.16 && it.y in h/9 until bottom }
            val size=minOf(h*66/100,maxOf(w*3/5,h*36/100))
            val center=if (inventory) h/9+size/2 else marks.maxOfOrNull { it.y } ?: h/2
            val top=(center-size/2).coerceIn(h/9,maxOf(h/9,bottom-size))
            val box=Box(0,top,w,minOf(bottom,top+size))
            val parts=cells.asSequence().filter { c ->
                box.contains(c.rect) && c.rect.width>0 && c.rect.height>0 &&
                    (c in marks || c.checked==null && c.text.length in 1..120 &&
                    c.text.none { it.isISOControl() } && !ComparePage.personal.containsMatchIn(c.text) &&
                    !ComparePage.gate.containsMatchIn(c.text) && !c.text.contains("验证码"))
            }.distinctBy { it.rect to it.text }.sortedBy { abs(it.y-center) }.take(80)
                .sortedBy { it.y }.map { Part(it,if (CartSku.specLine(it,w,h)) arrow(it) else null) }.toList()
            return CartScene(site,window,w,h,box,parts,crop(box))
        }
    }
}

// JD may display the complete article number only in the comma-separated
// SKU summary. Keep decimal points and hyphens intact and match whole fields.
private fun CartTarget.compactSku(header:String,name:String,summary:String):Boolean {
    val code=item.trim().lowercase()
    if (!Regex("""[a-z]{1,8}\d{3,8}-[a-z0-9]{2,8}""").matches(code) ||
        shop.storeKey().isBlank() || shop.storeKey()!=header.storeKey()) return false
    val brand=header.storeKey().substringBefore("京东")
    if (brand.length<2 || !name.keyText().contains(brand) || name.keyText()==brand ||
        CandidateBinding.modelHints(name).any { it!=code }) return false
    val expected=specs.map { it.substringAfter('：').substringAfter(':').trim().lowercase() }
    val actual=summary.split('，',',').map { it.trim().lowercase() }
    return expected.size>=2 && code in expected && expected.none { it.isBlank() } &&
        expected.distinct().size==expected.size && actual.sorted()==expected.sorted() &&
        !CompareResult.conflicts(specs,actual)
}

/** The model nominates text only. Reconstruct a unique row from fresh local
 * evidence on every read. A failed binding can never mean an empty cart. */
internal data class CartRowFocus(val site:Store,val window:Int,val shop:String,val title:String,val spec:String,
                                private val compact:Boolean=false) {
    fun matchesCheckedSku(current:Store,target:CartTarget,row:SkuRow):Boolean =
        compact && current==Store.JD && site==current && row.qty>0 && row.qty==target.qty &&
            shop.storeKey()==row.shop.storeKey() && title.keyText()==row.title.keyText() &&
            spec.keyText()==row.sku.keyText() && target.compactSku(row.shop,row.title,row.sku)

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
            val matches=if (compact) mark.checked==true && matchesCheckedSku(site,target,row)
                else target.owns(row) && target.matches(listOf(row.title,row.sku))
            if (!Box(0,0,w,h).contains(name.rect) || !crop.contains(line.rect) || !matches)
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
internal data class CartFocus(val site:Store, val window:Int, val title:String, val summary:String,
                              val readOnly:Boolean, val openable:Boolean=false) {
    companion object {
        fun plausible(name:Cell,spec:Cell,mark:Cell,w:Int):Boolean =
            name.text.count { it.isLetterOrDigit() }>=2 && name.rect.left>w/5 && spec.y>name.y &&
                spec.y-name.y<=w/3 && mark.x<w*.16 && mark.y in name.rect.top-w/18..spec.y+w/5 &&
                !ComparePage.personal.containsMatchIn(name.text) && !ComparePage.gate.containsMatchIn(name.text) &&
                !Regex("结算|付款|下单|删除|已下架|已失效|[￥¥]").containsMatchIn(name.text)
    }
    fun bind(w:Int,h:Int,cells:List<Cell>,arrow:(Cell)->Box?):SkuRow {
        fun reject(reason:String):Nothing=throw CompareHold("正在重看勾选商品和规格","focus_"+reason)
        val (foot,qty)=CartSku.selectedCheckout(site,w,h,cells)
        val body=cells.filter { it.y>h*.09 && it.y<minOf(foot.rect.top-h/80,h*85/100) }
        val marks=body.filter { it.checked==true && it.x<w*.16 && !Regex("全选|全店|店铺").containsMatchIn(it.text) }
        val names=body.filter { it.checked==null && it.text.keyText()==title.keyText() }
        val specs=body.filter { it.text.keyText()==summary.keyText() && CartSku.specLine(it,w,h) }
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
        if (!region.contains(target) || !readOnly && (target.x !in w*32/100..w*95/100 ||
                abs(target.y-spec.y)>spec.rect.height/2 || target.x !in spec.rect.right-w/38..spec.rect.right+w/13))
            reject("region")
        if (body.any { it.x>w*.6 && it.y in name.rect.top..spec.y+w/6 &&
                (it.text.contains("失效") || it.text.contains("已下架")) }) reject("inactive")
        val store=shop ?: body.filter { it.rect.left<w*.32 && name.rect.top-it.y in w/40..w*2/5 &&
            ComparePage.shopName.matches(it.label) }.maxByOrNull { it.y }
        return SkuRow(title,summary,store?.label.orEmpty(),qty,region,target,
            CartReader.footer(site,cells,w,h,foot),summaryOnly=readOnly)
    }
}
