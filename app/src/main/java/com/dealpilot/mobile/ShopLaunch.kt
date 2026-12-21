package com.dealpilot.mobile

import android.content.Intent
import android.os.Bundle
import android.view.accessibility.AccessibilityNodeInfo

/** Both clients first rebind the editor on the fresh, visible page. */
internal fun AccessibilityNodeInfo.setEditorText(text:String):Boolean =
    performAction(AccessibilityNodeInfo.ACTION_SET_TEXT, Bundle().apply {
        putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE,text)
    })

/** Request the same launcher destination for chat and comparison. Android
 * can still restore another page, so callers must verify the actual landing. */
internal object ShopLaunch {
    fun flags(searchHome:Boolean, action:String="open_app"):Int =
        if (action=="open_app" && searchHome)
            Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP
        else Intent.FLAG_ACTIVITY_NEW_TASK

    // Foreground alone says nothing about which page a store is showing.
    inline fun needsLaunch(searchHome:Boolean, inForeground:()->Boolean):Boolean =
        searchHome || !inForeground()
}
