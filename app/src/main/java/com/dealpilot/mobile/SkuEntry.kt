package com.dealpilot.mobile

import org.json.JSONObject

/** A chooser and a commit can have the same text. Only expose a picker when
 * the live accessibility action announces expansion, or the page explicitly
 * requires a choice before adding. Never infer this from the label alone. */
internal object SkuEntry {
    private val add=setOf("加入购物车","加购物车","加入购物袋","添加到购物车")
    private val required=Regex("^(?:请先选择|请选择|尚未选择|未选择)(?:商品)?(?:规格|尺码|鞋码|颜色|型号|款式|尺寸|版本|容量|套餐)(?:[，、 /].{1,40})?$")
    private val forbidden=Regex("已加入购物车|加购成功|确认订单|结算|支付|下单|确认购买|立即付款|开通|签约|商品已售罄|商品已下架")
    private fun ready(p:ComparePage) = p.detail && !p.isCartSurface() && !p.resultsHeader &&
        !p.protected && !p.blocked && p.state.optBoolean("screenReady") && !p.state.optBoolean("protectedShop") &&
        !p.state.optBoolean("truncated") && !ComparePopup.blocking(p) &&
        p.cells.none { forbidden.containsMatchIn(it.label) }

    fun picker(p:ComparePage):JSONObject? {
        if (!ready(p) || p.sheet && !p.inlineSpecs || p.explicitSheet ||
            p.cells.any { it.label in SelectedSkuCart.confirmLabels }) return null
        val button=p.nodes.singleOrNull { p.label(it) in add && it.optBoolean("enabled") &&
            it.optBoolean("clickable") && it.isNull("checked") && !it.optBoolean("editable") &&
            !it.optBoolean("selected") } ?: return null
        val box=button.box()
        if (box.top<p.height*.68 || box.width<p.width*.18 || box.height !in p.height/50..p.height/8 ||
            !Box(0,0,p.width,p.height).contains(box) || p.nodes.any { n ->
                n!==button && n.box().overlaps(box) &&
                    (n.optBoolean("clickable") || ComparePage.unsafe.containsMatchIn(p.label(n))) }) return null
        val expand=button.optBoolean("skuExpand")
        val popup=button.optBoolean("skuPopup")
        val mandatory=p.selected.isEmpty() && p.qty==0 &&
            p.cells.any { it.y in p.height/6..box.top && required.matches(it.label) } &&
            p.cells.any { it.rect.top>p.height*.68 && it.label=="立即购买" } &&
            p.cells.any { it.rect.top>p.height*.68 && GuidedSurface.namedCartControl(it.label) }
        return button.takeIf { expand || popup || mandatory }
    }

    fun samePicker(old:ComparePage,p:ComparePage,node:JSONObject,live:JSONObject):Boolean =
        picker(old)===node && picker(p)===live && old.selected==p.selected && old.qty==p.qty &&
            node.optBoolean("skuPopup")==live.optBoolean("skuPopup") &&
            node.optBoolean("skuExpand")==live.optBoolean("skuExpand") &&
            CandidateBinding.productLabels(old)==CandidateBinding.productLabels(p)

    fun choices(p:ComparePage,sent:Boolean,again:Boolean):List<String> = buildList {
        if (!sent && ready(p)) {
            if (picker(p)!=null) add("OPEN_ADD_PICKER")
            if (p.find(ReadAction.PANEL)!=null) add("OPEN_SPEC")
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
