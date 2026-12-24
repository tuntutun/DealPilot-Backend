package com.dealpilot.mobile

/** Inspect only pixels this particular capture actually contains. A masked display
 * may still have all its selections. A hit test must never use this exemption. */
internal fun CompareMask.readRegion(box:Box, field:String, native:List<Cell>, words:List<Cell>,
                                    panel:Boolean, rowSpec:String="") {
    if (!covers(box)) return
    fun important(c:Cell) = c.selected || c.checked==true || c.label.startsWith("已选") ||
        c.label.startsWith("数量") || c.label.startsWith("购买数量")
    for (c in native) if (box.overlaps(c.rect) && important(c)) requireVisible(c.rect,"已选规格或件数")
    val inside=visible(words).filter { box.contains(it.rect) && ComparePage.safeText(it.text) }
    val remaining=inside.map { it.text.keyText() }.filter { it.isNotEmpty() }
    val spec=rowSpec.keyText()
    // Do not infer an option from a list of alternatives when the highlight could be missing.
    val enough=if (panel) inside.any { important(it) && !it.label.startsWith("数量") &&
        !it.label.startsWith("购买数量") && it.label.removePrefix("已选").trim().isNotEmpty() } ||
        spec.length>=2 && remaining.any { it==spec }
    else remaining.any { it.length>=4 }
    val covered=layers.sumOf { layer ->
        val b=layer.box
        maxOf(0,minOf(box.right,b.right)-maxOf(box.left,b.left)).toLong() *
            maxOf(0,minOf(box.bottom,b.bottom)-maxOf(box.top,b.top))
    }
    if (!enough || covered*10>box.width.toLong()*box.height || layers.any {
            it.box.overlaps(box) && (it.source==CoverSource.KEYBOARD || it.type==ForegroundWindowPolicy.APPLICATION_WINDOW) })
        requireVisible(box,field)
}

/** Only the current batch can justify accepting an animated results page. */
internal fun ComparePage.sameResults(other:ComparePage, cards:List<Listing>, query:String):Boolean {
    if (cards.isEmpty() || identity!=other.identity || other.protected || other.blocked ||
        !other.state.optBoolean("screenReady") || !other.resultsHeader || other.suggestions ||
        !other.globalSearch || other.isCartSurface() || other.detail || ComparePopup.modal(other)) return false
    val match=resultQueryMatches(query)
    if (match==false || match!=other.resultQueryMatches(query)) return false
    val current=other.listings().associateBy { it.key }
    return cards.all {
        val box=current[it.key]?.node?.box() ?: return@all false
        val old=it.node.box()
        // The screen can settle by a pixel during capture. No click uses
        // these rectangles. Dispatch independently binds a fresh live node.
        old==box || pkg==Store.JD.pkg && old.width==box.width && old.height==box.height &&
            old.left==box.left && kotlin.math.abs(old.top-box.top)==1
    }
}

/** Retry an observation only. Never include a scroll, a click or a model request in read(). */
internal suspend fun <T> observeResults(log:(String)->Unit,read:suspend (Int)->T):T {
    for (attempt in 1..4) {
        try {
            return read(attempt).also { if (attempt>1) log("results recovered attempt=$attempt") }
        } catch (hold:CompareHold) {
            if (hold.restart || hold.observation !in setOf("result_moving","window_switch","tree_timeout","window_moving") ||
                attempt==4) throw hold
            log("results retry=$attempt reason="+hold.observation)
        }
    }
    error("unreachable")
}
