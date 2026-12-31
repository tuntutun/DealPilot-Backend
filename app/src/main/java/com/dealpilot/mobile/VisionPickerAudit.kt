package com.dealpilot.mobile

import kotlin.math.abs

// No model-supplied point can be used for a write. The footer must be an
// unambiguous, enabled add action. Generic 确认 requires a native add sheet.
internal fun PickerFrame.visionFooter():Cell? {
    if (!PickerTouch.readable(page) || ComparePopup.blocking(page)) return null
    val native=page.addButton(fromPicker=true,visionConfirmed=true)?.let {
        Cell(SkuEntry.caption(page,it),it.box())
    }
    val button=footer ?: native ?: return null
    if (native!=null && (!button.rect.overlaps(native.rect) || button.label!=native.label)) return null
    if (!SkuEntry.isAdd(button.label) && (button!=native || button.label !in setOf("确认","确定"))) return null
    return button.takeIf { page.permitsFooter(it) }
}

internal fun ComparePage.permitsFooter(button:Cell):Boolean {
    if (!PickerTouch.readable(this) || ComparePopup.blocking(this)) return false
    if (!SkuEntry.isAdd(button.label)) {
        val node=addButton(fromPicker=true,visionConfirmed=true) ?: return false
        if (button.label !in setOf("确认","确定") || node.box()!=button.rect ||
            SkuEntry.caption(this,node)!=button.label) return false
    }
    if (nodes.any { !it.optBoolean("enabled",true) && it.box().overlaps(button.rect) }) return false
    return cells.none { it.rect.overlaps(button.rect) && it.label!=button.label &&
        ComparePage.unsafe.containsMatchIn(it.label) }
}

// Used both after the independent pre-add audit and again after the one-shot grant.
internal fun PickerFrame.boundSubmit(next:PickerFrame,qty:Int):Cell? {
    if (visionSelection.isEmpty()) return next.footer?.takeIf { sameButton(next,qty) }
    val prior=footer ?: return null
    if (!sameVisionContent(next) || !acceptsQuantity(qty) || !next.acceptsQuantity(qty)) return null
    val live=next.visionFooter() ?: return null
    return live.takeIf { it.label==prior.label && it.rect.overlaps(prior.rect) &&
        abs(prior.x-it.x)<page.width/40 && abs(prior.y-it.y)<page.height/60 }
}
