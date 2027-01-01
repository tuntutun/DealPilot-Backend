package com.dealpilot.mobile

import org.json.JSONObject

/** Both platforms can expose the same button for a picker and a direct add.
 * Ordinary buttons require the current task's scope and a checked landing. */
internal object SkuEntry {
    private val add=setOf("加入购物车","加购物车","加入购物袋","添加到购物车")
    private const val attribute="(?:商品规格|规格|尺码|鞋码|颜色分类|机身颜色|颜色|型号|款式|尺寸|版本|容量|内存|存储|套餐|包装|分类)"
    private val required=Regex("^(?:请先选择|请选择|尚未选择|未选择|未选|还需选择)(?:商品)?[：: ]*"+
        attribute+"(?:[，、 /]+$attribute)*[！!。]?$")
    private val expandLabel=Regex("^(?:打开|展开|选择)(?:商品)?$attribute(?:选择器|选项|面板|弹窗)?$")
    fun opensOptions(text:CharSequence?)=expandLabel.matches(GuidedSurface.navigationLabel(text))
    fun isAdd(text:CharSequence?)=GuidedSurface.navigationLabel(text) in add
    // The click target may be an empty wrapper. Only one inert child may
    // supply its label. Never borrow text from an adjacent or nested action.
    fun caption(p:ComparePage,n:JSONObject):String {
        val label=p.label(n)
        if (label.isNotBlank()) return label
        val area=n.box()
        var found=""
        for (child in p.nodes) {
            if (child===n || !p.descendant(child,n)) continue
            if (child.optBoolean("clickable") || child.optBoolean("editable") || !child.isNull("checked")) return ""
            val text=p.label(child)
            if (text.isBlank()) continue
            if (found.isNotEmpty() || !area.contains(child.box())) return ""
            found=text
        }
        return found
    }
    fun addControl(p:ComparePage,n:JSONObject)=caption(p,n) in add
    fun fits(p:ComparePage,button:JSONObject):Boolean {
        val box=button.box()
        if (box.top<p.height*.68 || box.width<p.width*.18 || box.height !in p.height/50..p.height/8 ||
            !Box(0,0,p.width,p.height).contains(box)) return false
        val text=caption(p,button)
        return p.nodes.none { n ->
            n!==button && n.box().overlaps(box) && (n.optBoolean("clickable") || n.optBoolean("editable") ||
                !n.isNull("checked") || ComparePage.unsafe.containsMatchIn(p.label(n)) &&
                !(p.label(n)==text && p.descendant(n,button) && box.contains(n.box())))
        }
    }

    private val completed=Regex("^(?:商品)?(?:已(?:成功)?加入购物车|加入购物车成功|加购成功|已成功加购)(?:[！!。，, ].*)?$")
    private val transaction=Regex("^(?:确认订单|提交订单|(?:去|立即)?结算(?:[（(][0-9]+[）)])?|(?:去|立即|确认)?支付|(?:立即|确认|提交)?下单|确认购买|立即付款|(?:立即|确认)?开通|(?:立即|确认)?签约|(?:商品)?已售罄|(?:商品)?已下架)$")
    fun directResult(p:ComparePage)=p.isCartSurface() || p.cells.any { completed.matches(it.label) }
    private fun forbidden(label:String)=completed.matches(label) || transaction.matches(label)
    fun blockedBy(p:ComparePage):String? = when {
        !p.detail || p.isCartSurface() || p.resultsHeader -> "page"
        p.protected || p.blocked || p.state.optBoolean("protectedShop") -> "protected"
        !p.state.optBoolean("screenReady") || p.state.optBoolean("truncated") -> "incomplete"
        ComparePopup.blocking(p) -> "popup"
        p.cells.any { completed.matches(it.label) } -> "already_added"
        p.cells.any { transaction.matches(it.label) } -> "transaction_or_unavailable"
        else -> null
    }
    private fun ready(p:ComparePage)=blockedBy(p)==null

    // A prompt is tied to one labelled toolbar and one visible product, never
    // a free-form instruction or a click coordinate supplied by the model.
    data class Prompt(val text:String,val region:Box,val button:Box)

    private fun toolbar(p:ComparePage)=p.selected.isEmpty() && p.qty==0 &&
        p.cells.any { it.rect.top>p.height*.68 && it.label=="立即购买" } &&
        p.cells.any { it.rect.top>p.height*.68 && GuidedSurface.namedCartControl(it.label) }

    fun visualPrompt(p:ComparePage,lines:List<Cell>):Prompt? {
        val candidate=probe(p)
        if (candidate.reason!="plain" || !toolbar(p) || p.sheet || p.inlineSpecs) return null
        val box=candidate.button?.box() ?: return null
        val bottom=minOf(box.top,CandidateBinding.productEnd(p.cells+lines,p.height))
        if (lines.any { forbidden(it.label) || it.label.startsWith("已选") ||
                it.label.contains("购买数量") || it.label.contains("已选择") } ||
            lines.count { box.contains(it.rect) && isAdd(it.label) }!=1) return null
        val row=lines.singleOrNull { it.rect.top>=p.height/5 && it.rect.bottom<bottom &&
            it.rect.left>=0 && it.rect.right<=p.width && it.rect.height in 1..p.height/14 &&
            required.matches(it.label) } ?: return null
        return Prompt(row.label,row.rect,box)
    }

    data class Probe(val reason:String,val button:JSONObject?=null) {
        val picker get()=button?.takeIf { reason in setOf("popup","choice","required","visual") }
    }
    fun probe(p:ComparePage):Probe {
        if (!ready(p)) return Probe("unavailable")
        if (p.sheet && !p.inlineSpecs || p.explicitSheet ||
            p.cells.any { it.label in SelectedSkuCart.confirmLabels }) return Probe("sheet")
        val buttons=p.nodes.filter { it.optBoolean("clickable") && it.box().top>=p.height*.68 &&
            addControl(p,it) }
        if (buttons.isEmpty()) return Probe("missing")
        val button=buttons.singleOrNull() ?: return Probe("ambiguous")
        if (!button.optBoolean("enabled") || !button.isNull("checked") || button.optBoolean("editable") ||
            button.optBoolean("selected") || !fits(p,button)) return Probe("unsafe")
        val end=minOf(button.box().top,CandidateBinding.productEnd(p.cells,p.height))
        val reason=when {
            // ACTION_EXPAND is not the default touch action. An expand-only button
            // still needs plain-entry authorization and a possible-add receipt.
            button.optBoolean("skuPopup") -> "popup"
            button.optBoolean("skuChoice") -> "choice"
            !toolbar(p) -> "plain"
            p.cells.any { it.y in p.height/6 until end && required.matches(it.label) } -> "required"
            !p.sheet && !p.inlineSpecs && p.skuPrompt?.button==button.box() &&
                required.matches(p.skuPrompt.text) -> "visual"
            else -> "plain"
        }
        return Probe(reason,button)
    }

    fun picker(p:ComparePage)=probe(p).let {
        if (it.reason=="plain" && p.allowPlainPicker) it.button else it.picker
    }

    fun samePicker(old:ComparePage,p:ComparePage,node:JSONObject,live:JSONObject):Boolean {
        val a=probe(old)
        val b=probe(p)
        return picker(old)===node && b.button===live && a.reason==b.reason && old.skuPrompt==p.skuPrompt &&
            caption(old,node)==caption(p,live) && old.selected==p.selected && old.qty==p.qty &&
            listOf("skuPopup","skuExpand","skuChoice").all { node.optBoolean(it)==live.optBoolean(it) } &&
            CandidateBinding.sameEntryProduct(old,p)
    }

    // A heading and an add label may belong to either surface. Keep the
    // original sheet classification until both the model and the live
    // toolbar agree. A real picker must never grant a detail tap.
    fun reviewSheet(p:ComparePage)=p.sheet && !p.inlineSpecs && ready(p)

    // A small dismiss icon on the strip immediately above the toolbar
    // (e.g. a promotion) is not by itself a picker control.
    private fun pickerControl(p:ComparePage,c:Cell)=ComparePage.sheetControl(c) &&
        !(c.label in setOf("关闭","×","✕","✖") && c.y>p.height*.8 && c.rect.width<p.width/8 &&
            p.cells.any { isAdd(it.label) && it.rect.top>=c.rect.bottom })

    private fun possibleDetail(p:ComparePage)=reviewSheet(p) && !p.explicitSheet && p.qty==0 &&
        p.cells.none { pickerControl(p,it) }

    fun imageEntry(p:ComparePage)=probe(p).reason=="missing" || possibleDetail(p)

    fun safeImageTarget(p:ComparePage,label:Cell)=isAdd(label.label) && p.nodes.none { n ->
        n.box().overlaps(label.rect) && (n.optBoolean("editable") || !n.isNull("checked") ||
            n.optBoolean("clickable") && (!n.optBoolean("enabled") || n.optBoolean("selected")) ||
            !isAdd(p.label(n)) && ComparePage.unsafe.containsMatchIn(p.label(n)))
    }

    fun reviewChoices(again:Boolean)=if (again) listOf("INSPECT","SKIP")
        else listOf("INSPECT","REOBSERVE","SKIP")

    fun reviewAction(requested:String,verdict:String,surface:String,toolbar:Boolean):String {
        if (requested=="SKIP" && verdict=="DIFFERENT") return "SKIP"
        if (requested!="INSPECT" || verdict!="MATCH") return "REOBSERVE"
        return when {
            surface=="DETAIL" && toolbar -> "OPEN_ADD_PICKER"
            surface=="PICKER" && !toolbar -> "INSPECT"
            else -> "REOBSERVE"
        }
    }

    // Only the add label itself is eligible. Never guess from colour, screen
    // percentages, a neighbouring Buy button, or a disabled accessible button.
    fun toolbarAdd(p:ComparePage,lines:List<Cell>,review:Boolean=false):Cell? {
        if (review) {
            if (!possibleDetail(p) || lines.any { pickerControl(p,it) || forbidden(it.label) }) return null
        } else if (probe(p).reason!="missing" || p.explicitSheet || p.sheet && !p.inlineSpecs) return null
        val footer=lines.filter { it.rect.top>=p.height*.75 && it.rect.bottom<=p.height*.985 }
        val add=footer.singleOrNull { isAdd(it.label) } ?: return null
        val r=add.rect
        if (r.width !in p.width/10..p.width*2/3 || r.height !in p.height/100..p.height/11 ||
            r.left<0 || r.right>p.width || (footer+p.cells).none { it.y>p.height*.75 &&
                GuidedSurface.namedCartControl(it.label) && it.x<add.x }) return null
        if (!safeImageTarget(p,add) || footer.any { it!==add && it.rect.overlaps(r) && !isAdd(it.label) }) return null
        if (review) {
            val row=(footer+p.cells).filter { kotlin.math.abs(it.y-add.y)<p.height/24 }
            if (row.none { it.rect.right<=r.left && GuidedSurface.namedCartControl(it.label) } ||
                row.none { it.rect.left>=r.right && it.label.endsWith("立即购买") } ||
                p.cells.any { isAdd(it.label) && !it.rect.overlaps(r) }) return null
        }
        return add
    }

    fun addChoices(available:Boolean,again:Boolean,findShop:Boolean=false)=buildList {
        if (available && findShop) add("FIND_SHOP")
        if (available) add("OPEN_ADD_PICKER")
        if (!again) add("REOBSERVE")
        add("SKIP")
    }

    fun canSeek(p:ComparePage)=ready(p) && (!p.sheet || p.inlineSpecs && p.qty==0) && !p.explicitSheet &&
        p.find(ReadAction.PANEL)==null && probe(p).reason in setOf("plain","missing") &&
        p.scrollNode(true)!=null

    fun choices(p:ComparePage,sent:Boolean,again:Boolean,seek:Boolean=false,canRetrySeek:Boolean=false):List<String> = buildList {
        if (!sent && ready(p)) {
            if (picker(p)!=null) add("OPEN_ADD_PICKER")
            if (p.find(ReadAction.PANEL)!=null) add("OPEN_SPEC")
            if (seek && (!again || canRetrySeek) && canSeek(p)) add("FIND_SPEC")
        }
        // An inline size summary is still a detail page. Never substitute it
        // for the sheet when a bound add-to-cart entry is available.
        if (ready(p) && p.sheet && (!p.inlineSpecs || !sent && "OPEN_ADD_PICKER" !in this)) add("INSPECT")
        if (!again) add("REOBSERVE")
        add("SKIP")
    }

    fun action(requested:String,verdict:String,options:List<String>,authorized:Boolean):String {
        if ("FIND_SHOP" in options) return requested
        if (authorized && verdict=="MATCH" && "OPEN_ADD_PICKER" in options &&
            requested in setOf("INSPECT","OPEN_SPEC","SKIP","FIND_SPEC"))
            return "OPEN_ADD_PICKER"
        return requested
    }

    fun opened(p:ComparePage)=ready(p) && p.sheet && !p.inlineSpecs &&
        (p.explicitSheet || p.qty>0 || p.options().isNotEmpty())

    // A generic confirmation is a purchase-adjacent control. It is never
    // eligible on an unrelated modal or a sheet opened through "buy now".
    fun confirm(p:ComparePage,visionConfirmed:Boolean=false):Boolean = opened(p) && p.qty>0 &&
        (visionConfirmed || p.selected.isNotEmpty()) &&
        p.cells.none { it.label in add || Regex("立即购买|确认购买|去购买|立即抢购|提交订单|同意|授权|领券").containsMatchIn(it.label) }
}
