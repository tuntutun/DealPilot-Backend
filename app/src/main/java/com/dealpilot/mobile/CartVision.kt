package com.dealpilot.mobile

import kotlin.math.abs
import org.json.JSONArray
import org.json.JSONObject

/** A transient, masked shopping area. IDs only refer to cells on this observation.
 * Nothing returned by the network is a touch coordinate or a purchase control. */
internal data class CartScene(val site:Store, val window:Int, val w:Int, val h:Int, val area:Box,
                             val parts:List<Part>, val photo:ByteArray) {
    data class Part(val cell:Cell, val arrow:Box?)
    fun context(attempt:Int):JSONObject {
        val items=parts.mapIndexed { i,part ->
            val c=part.cell
            val mark=c.checked==true
            JSONObject().put("id",i+1).put("text",if (mark) "" else c.text)
                .put("kind",if (mark) "checked" else if (part.arrow!=null) "arrow" else "text")
                .put("x",(c.x-area.left)*1000/area.width).put("y",(c.y-area.top)*1000/area.height)
        }
        return JSONObject().put("attempt",attempt).put("cells",JSONArray(items))
    }

    fun choice(decision:JSONObject):CartFocus? {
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
            title==spec.cell || read!=(spec.arrow==null) ||
            !CartFocus.plausible(title,spec.cell,mark,w) || !CartSku.specLine(spec.cell,w,h)) return null
        if (read && (spec.cell.text.contains("…") || spec.cell.text.contains(".."))) return null
        return CartFocus(site,window,title.text,spec.cell.text,read)
    }

    companion object {
        fun prepare(site:Store,window:Int,w:Int,h:Int,cells:List<Cell>,
                    arrow:(Cell)->Box?, crop:(Box)->ByteArray):CartScene {
            val foot=cells.singleOrNull { CartSku.checkoutCount(it,w,h)!=null }
            val bottom=minOf(foot?.rect?.top ?: h*85/100,h*85/100).coerceAtLeast(h/3)
            val marks=cells.filter { it.checked==true && it.x<w*.16 && it.y in h/9 until bottom }
            val size=minOf(h*66/100,maxOf(w*3/5,h*36/100))
            val center=marks.maxOfOrNull { it.y } ?: h/2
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

/** Rebind the model's semantic choice from fresh evidence, including after a scroll.
 * Don't cache the old position, a bitmap or a price. */
internal data class CartFocus(val site:Store, val window:Int, val title:String, val summary:String,
                              val readOnly:Boolean) {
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
