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
    fun area(list:List<CompareLayer>)=list.sumOf { layer ->
        val b=layer.box
        maxOf(0,minOf(box.right,b.right)-maxOf(box.left,b.left)).toLong() *
            maxOf(0,minOf(box.bottom,b.bottom)-maxOf(box.top,b.top))
    }
    // Run 12-30 15:33: JD's own 采销直播 window floats over the right of the gallery and cannot
    // be moved by the user. Its pixels are masked out of this capture; read around it while
    // most of the region and its text stay visible. Selections under it are checked above.
    val floating=layers.filter { l -> l.sameApp && l.box.overlaps(box) &&
        l.box.width<=pane.width*3/10 && l.box.height<=pane.height/4 &&
        (l.box.left>=pane.left+pane.width*2/3 || l.box.right<=pane.left+pane.width/3) }
    val others=layers-floating.toSet()
    val whole=box.width.toLong()*box.height
    if (!enough || area(others)*10>whole || area(floating)*4>whole || others.any {
            it.box.overlaps(box) && (it.source==CoverSource.KEYBOARD || it.type==ForegroundWindowPolicy.APPLICATION_WINDOW) })
        requireVisible(box,field)
}

/** A result window survives relayout and pagination. A conflicting query never does. */
internal fun ComparePage.sameResultPage(other:ComparePage, query:String):Boolean =
    resultsHeader && identity==other.identity && !other.protected && !other.blocked && other.state.optBoolean("screenReady") &&
        other.resultsHeader && !other.suggestions && other.globalSearch && !other.isCartSurface() &&
        !other.detail && !ComparePopup.modal(other) &&
        resultQueryMatches(query)!=false && other.resultQueryMatches(query)!=false

/** Crop only pixels belonging to this product on both sides of the screenshot.
 * A recycled or clipped row cannot invalidate its neighbours. Never tap these boxes. */
internal fun ComparePage.resultRegions(requested:List<Listing>):List<Pair<Listing,Box>> {
    val current=listings().associateBy { it.key }
    return requested.mapNotNull { old ->
        val fresh=current[old.key] ?: return@mapNotNull null
        val a=old.node.box()
        val b=fresh.node.box()
        val common=Box(maxOf(a.left,b.left),maxOf(a.top,b.top),minOf(a.right,b.right),minOf(a.bottom,b.bottom))
        if (common.width*2<maxOf(a.width,b.width) || common.height*2<maxOf(a.height,b.height)) null
        else fresh to common
    }
}

internal const val RESULT_READ_LIMIT=4

/** Retry an observation only. Never include a scroll, a click or a model request in read(). */
internal suspend fun <T> observeResults(log:(String)->Unit,read:suspend (Int)->T):T {
    for (attempt in 1..RESULT_READ_LIMIT) {
        try {
            return read(attempt).also { if (attempt>1) log("results recovered attempt=$attempt") }
        } catch (hold:CompareHold) {
            if (hold.restart || attempt==RESULT_READ_LIMIT || hold.observation !in setOf(
                    "result_moving","result_resample","result_context","window_switch","tree_timeout","window_moving"))
                throw hold
            log("results retry=$attempt reason="+hold.observation)
        }
    }
    error("unreachable")
}
