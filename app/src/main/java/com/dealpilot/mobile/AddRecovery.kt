package com.dealpilot.mobile

import org.json.JSONObject

// History is a reason to inspect, never evidence that a row is in the cart.
internal fun CompareRun.priorAddition(row:JSONObject):Boolean {
    if (rowStamp.isBlank() || rowStamp=="||" || row.optString("id")==id ||
        row.optString("source")!=source.code || row.optString("target")!=target.code ||
        !row.optBoolean("written")) return false
    if (row.optString("rowStamp")!=rowStamp) {
        // The source cart can truncate its summary differently across runs.
        val selected=selection ?: return false
        val code=row.optString("item").keyText()
        if (code.isEmpty() || code!=selected.optString("item").keyText() ||
            CandidateBinding.modelHints(code).isEmpty() || row.optJSONArray("specs")==null ||
            selected.optJSONArray("specs")==null || row.specs().isEmpty() ||
            row.specs().map { it.keyText() }.sorted()!=selected.specs().map { it.keyText() }.sorted()) return false
    }
    val effect=row.optString("effect")
    val uncertain=effect.startsWith("加购待确认") || effect.startsWith("已点加购入口") ||
        effect.startsWith("请核对目标购物车")
    if (uncertain && !replay?.reviewed.isNullOrBlank()) return true
    return (uncertain || effect.startsWith("已加购")) && started-row.optLong("updated") in 0L..86_400_000L
}

internal fun ComparePage.addFailed()=cells.any {
    it.label in setOf("加入购物车失败","加购失败","加入购物车失败，请稍后重试")
}

// JD's post-add recommendation sheet. These labels only identify the sheet
// for a single Back. Neither button is a navigation or purchase target.
internal fun ComparePage.addResultBar():List<Pair<String,Box>>? {
    if (pkg!=Store.JD.pkg || isCartSurface() || resultsHeader || blocked || protected ||
        !state.optBoolean("screenReady") || state.optBoolean("truncated") || addFailed()) return null
    val bottom=cells.filter { it.y>height*.75 && it.rect.width>0 && it.rect.height>0 &&
        Box(0,0,width,height).contains(it.rect) }
    val left=bottom.singleOrNull { it.label=="继续逛" && it.x<width/2 } ?: return null
    val right=bottom.singleOrNull { it.label in setOf("去购物车结算","去购物车") && it.x>width/2 } ?: return null
    if (left.rect.right>right.rect.left || kotlin.math.abs(left.y-right.y)>height*.025) return null
    return listOf(left.label to left.rect,right.label to right.rect)
}

internal fun ComparePage.sameAddResult(old:ComparePage)=identity==old.identity && frame>old.frame &&
    old.addResultBar()?.let { it==addResultBar() }==true

/** No input, network calls or receipts inside this retry. Even the first read
 * can coincide with the picker window disappearing. */
internal suspend fun ComparePort.stableAddLanding(site:Store,log:(String)->Unit,guard:()->Unit,
        pause:suspend (Long)->Unit={ kotlinx.coroutines.delay(it) }):ComparePage {
    var last:ComparePage?=null
    pause(320)
    return awaitCartRead("after_add",{ System.nanoTime()/1_000_000 },log,{ pause(180) },
        hint="加购结果尚未稳定，请打开购物车核对，不会再加购") {
        guard()
        val prior=last
        last=null
        val page=cartEntry(site)
        guard()
        if (page.pkg!=site.pkg || page.protected || page.blocked)
            throw CompareHold("请回到"+site.title+"购物车后继续","add_changed")
        if (!page.state.optBoolean("screenReady")) return@awaitCartRead null
        if (page.addFailed()) return@awaitCartRead page
        if (page.nodes.isEmpty() || page.sheet && !page.inlineSpecs && page.addResultBar()==null)
            return@awaitCartRead null
        last=page
        if (prior==null || page.identity!=prior.identity || page.isCartSurface()!=prior.isCartSurface() ||
            page.addResultBar()!=prior.addResultBar() || page.detail!=prior.detail ||
            page.find(ReadAction.CART)?.box()!=prior.find(ReadAction.CART)?.box()) null else page
    }
}
