package com.dealpilot.mobile

import org.json.JSONObject

internal data class ActionHit(val area: Box, val gesture: Boolean = false)

/** Called on the freshly rebound node. Never turn a missing JD search gap into a centre tap. */
internal fun ComparePage.actionHit(op: ReadAction, node: JSONObject): ActionHit? {
    val box=node.box()
    fun point(x: Int=box.x, y: Int=box.y, gesture: Boolean=false): ActionHit? {
        val pixel=Box(x,y,x+1,y+1)
        return if (box.contains(pixel)) ActionHit(pixel,gesture) else null
    }
    if (op==ReadAction.FORWARD || op==ReadAction.BACKWARD) return point()
    if (pkg!=Store.JD.pkg) return ActionHit(box)
    return when (op) {
        // HOME remains a semantic click. A gesture strip touching its edge does not cover its centre.
        ReadAction.HOME -> point()
        ReadAction.SEARCH -> jdEntryPoint(node)?.let { (x,y) -> point(x,y,true) }
        ReadAction.SUBMIT -> if (node.optBoolean("clickable")) ActionHit(box) else point(gesture=true)
        else -> ActionHit(box)
    }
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
