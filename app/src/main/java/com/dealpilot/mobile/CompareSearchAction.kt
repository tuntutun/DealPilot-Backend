package com.dealpilot.mobile

import org.json.JSONObject

/** Keep the full rectangle for occlusion checks, even when dispatching one point. */
internal data class ActionHit(val area:Box,val gesture:Boolean)

internal val ReadAction.isTap get()=when (this) {
    ReadAction.TYPE,ReadAction.IME,ReadAction.FORWARD,ReadAction.BACKWARD -> false
    else -> true
}

/** Refuse an unrelated control covering the intended button or a dangerous parent. */
private fun ComparePage.interceptsTap(node:JSONObject,op:ReadAction,point:Box,other:JSONObject):Boolean {
    if (other===node || !other.box().contains(point)) return false
    val interactive=other.optBoolean("clickable") || other.optBoolean("editable") || !other.isNull("checked")
    val dangerous=CommerceControlPolicy.blockedControls(listOf(label(other)))
    if (descendant(node,other)) return interactive && dangerous
    if (op==ReadAction.DETAIL && pkg==Store.TB.pkg && TaobaoResults.priceOrAdd(label(other))) return true
    if (descendant(other,node)) {
        if (op==ReadAction.SEARCH && pkg!=Store.JD.pkg && node.box()==other.box() &&
            homeSearchNode(node) && homeSearchNode(other)) return false
        if (!interactive && (label(other)==label(node) || op==ReadAction.PANEL &&
                SkuEntry.isAdd(label(other)) && SkuEntry.addControl(this,node))) return false
    }
    return interactive || dangerous
}

/** The card itself was verified. A nested button inside it can still intercept a physical tap. */
internal fun ComparePage.tapPoint(node:JSONObject,op:ReadAction,area:Box):Box? {
    if (!op.isTap || protected || blocked || !state.optBoolean("screenReady")) return null
    val box=node.box()
    val candidates=if (op==ReadAction.DETAIL) listOf(area.y,area.top+area.height/3,area.top+area.height/4)
        else listOf(area.y)
    for (y in candidates) {
        val point=Box(area.x,y,area.x+1,y+1)
        if (!box.contains(point) || !area.contains(point) || !Box(0,0,width,height).contains(point)) continue
        if (op==ReadAction.SEARCH && pkg==Store.JD.pkg)
            return point.takeIf { JdHomeSearch.permitsPoint(this,node,it) }
        if (nodes.none { interceptsTap(node,op,point,it) }) return point
    }
    return null
}

/** Called on the freshly rebound node. Never turn a missing JD search gap into a centre tap. */
internal fun ComparePage.actionHit(op: ReadAction, node: JSONObject): ActionHit? {
    val box=node.box()
    if (box.width<=0 || box.height<=0) return null
    fun point(x:Int=box.x,y:Int=box.y):ActionHit? {
        val pixel=Box(x,y,x+1,y+1)
        return if (box.contains(pixel)) ActionHit(pixel,op.isTap) else null
    }
    if (op==ReadAction.FORWARD || op==ReadAction.BACKWARD) return point()
    if (pkg==Store.JD.pkg) when (op) {
        ReadAction.HOME -> return point()
        ReadAction.SEARCH -> return jdEntryPoint(node)?.let { (x,y) -> point(x,y) }
        ReadAction.SUBMIT -> if (!node.optBoolean("clickable")) return point()
        else -> Unit
    }
    return ActionHit(box,op.isTap)
}

/** A carousel refresh and a late scroll from the old app are not proof of a manual takeover. */
internal fun SearchProgress.refreshDuringEntry(step: CompareStep, eventSite: Store?, source: Store,
                                               deltaY: Int): Boolean {
    if (submitted || readBack || types>0 || step !in setOf(CompareStep.OPEN,CompareStep.SEARCH)) return false
    return eventSite==source || eventSite==Store.JD && deltaY==0
}

/** Rotating grey suggested words replace the text of a read-only label. A person
 * can only type into an editable field, so this is a page refresh, not input.
 * Without the node, fall back to the event class and treat any editor as input. */
internal fun passiveTextRefresh(editable:Boolean?, className:String?):Boolean {
    if (editable!=null) return !editable
    val cls=className.orEmpty()
    return cls.isNotEmpty() && !cls.contains("EditText") && !cls.contains("AutoCompleteTextView")
}

/** No movement in either axis while the search view rebinds is not evidence of a drag. */
internal fun passiveSearchRefresh(step:CompareStep, site:Store?, dx:Int, dy:Int) =
    site!=null && dx==0 && dy==0 && (step==CompareStep.SEARCH || step==CompareStep.COLLECT)

internal fun SearchProgress.stationaryRefresh(step:CompareStep,site:Store?,dx:Int,dy:Int,
                                              input:Boolean,foreground:()->Boolean):Boolean {
    if (input) return false
    if (step==CompareStep.OPEN)
        return pendingLink && awaitingForeground && site!=null && dx==0 && dy==0 && foreground()
    return passiveSearchRefresh(step,site,dx,dy) &&
        (site==Store.JD || !requireHome && (entrySent || types>0 || submitted)) && foreground()
}
