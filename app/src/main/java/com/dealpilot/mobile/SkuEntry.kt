package com.dealpilot.mobile

import org.json.JSONObject

/** A chooser and a commit can have the same text. Only expose a picker when
 * the live accessibility action announces expansion, or the page explicitly
 * requires a choice before adding. Never infer this from the label alone. */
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

    private val forbidden=Regex("已加入购物车|加购成功|确认订单|结算|支付|下单|确认购买|立即付款|开通|签约|商品已售罄|商品已下架")
    private fun ready(p:ComparePage) = p.detail && !p.isCartSurface() && !p.resultsHeader &&
        !p.protected && !p.blocked && p.state.optBoolean("screenReady") && !p.state.optBoolean("protectedShop") &&
        !p.state.optBoolean("truncated") && !ComparePopup.blocking(p) &&
        p.cells.none { forbidden.containsMatchIn(it.label) }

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
        if (lines.any { forbidden.containsMatchIn(it.label) || it.label.startsWith("已选") ||
                it.label.contains("购买数量") || it.label.contains("已选择") } ||
            lines.count { box.contains(it.rect) && isAdd(it.label) }!=1) return null
        val row=lines.singleOrNull { it.rect.top>=p.height/5 && it.rect.bottom<bottom &&
            it.rect.left>=0 && it.rect.right<=p.width && it.rect.height in 1..p.height/14 &&
            required.matches(it.label) } ?: return null
        return Prompt(row.label,row.rect,box)
    }

    data class Probe(val reason:String,val button:JSONObject?=null) {
        val picker get()=button?.takeIf { reason in setOf("expand","popup","choice","required","visual") }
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
            button.optBoolean("skuExpand") -> "expand"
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

    fun picker(p:ComparePage)=probe(p).picker

    fun samePicker(old:ComparePage,p:ComparePage,node:JSONObject,live:JSONObject):Boolean {
        val a=probe(old)
        val b=probe(p)
        return a.picker===node && b.picker===live && a.reason==b.reason && old.skuPrompt==p.skuPrompt &&
            caption(old,node)==caption(p,live) && old.selected==p.selected && old.qty==p.qty &&
            listOf("skuPopup","skuExpand","skuChoice").all { node.optBoolean(it)==live.optBoolean(it) } &&
            CandidateBinding.productLabels(old)==CandidateBinding.productLabels(p)
    }

    fun canSeek(p:ComparePage)=ready(p) && (!p.sheet || p.inlineSpecs && p.qty==0) && !p.explicitSheet &&
        p.find(ReadAction.PANEL)==null && probe(p).reason in setOf("plain","missing") &&
        p.scrollNode(true)!=null

    fun choices(p:ComparePage,sent:Boolean,again:Boolean,seek:Boolean=false):List<String> = buildList {
        if (!sent && ready(p)) {
            if (picker(p)!=null) add("OPEN_ADD_PICKER")
            if (p.find(ReadAction.PANEL)!=null) add("OPEN_SPEC")
            if (seek && !again && canSeek(p)) add("FIND_SPEC")
        }
        if (ready(p) && p.sheet && (!sent || !p.inlineSpecs)) add("INSPECT")
        if (!again) add("REOBSERVE")
        add("SKIP")
    }

    fun opened(p:ComparePage)=ready(p) && p.sheet && !p.inlineSpecs &&
        (p.explicitSheet || p.qty>0 || p.options().isNotEmpty())

    // A generic confirmation is a purchase-adjacent control. It is never
    // eligible on an unrelated modal or a sheet opened through "buy now".
    fun confirm(p:ComparePage):Boolean = opened(p) && p.qty>0 && p.selected.isNotEmpty() &&
        p.cells.none { it.label in add || Regex("立即购买|确认购买|去购买|立即抢购|提交订单|同意|授权|领券").containsMatchIn(it.label) }
}
