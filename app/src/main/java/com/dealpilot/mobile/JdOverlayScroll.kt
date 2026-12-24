package com.dealpilot.mobile

import android.view.accessibility.AccessibilityWindowInfo

/** One system shortcut may report motion independently of the JD feed.
 * The receipt grants no input. The original mask and a fresh foreground
 * check must agree, and normal visibility checks still apply at dispatch. */
internal class JdOverlayScroll(private val main:Int, private val mask:CompareMask, private val at:Long) {
    private fun shortcut(m:CompareMask,id:Int):CompareLayer? {
        val layer=m.layers.singleOrNull { it.id==id } ?: return null
        val b=layer.box
        return layer.takeIf {
            it.type==AccessibilityWindowInfo.TYPE_SYSTEM && it.source==CoverSource.SYSTEM &&
                m.pane.contains(b) && b.width in 1..m.pane.width/5 && b.height in 1..m.pane.height/6 &&
                b.top>m.pane.top && b.bottom<m.pane.bottom &&
                (b.left==m.pane.left || b.right==m.pane.right)
        }
    }

    fun matches(pkg:String,window:Int,dx:Int,dy:Int,eventAt:Long,now:Long,
                current:(Int)->CompareMask?):Boolean {
        if (main<0 || window<0 || window==main || pkg!="android" && pkg!="com.android.systemui" ||
            dx!=0 || dy !in -1..1 || eventAt !in at..now || now-at !in 0L..1500L || now-eventAt>250L)
            return false
        val before=shortcut(mask,window) ?: return false
        val fresh=current(main) ?: return false
        val after=shortcut(fresh,window) ?: return false
        return fresh.pane==mask.pane && before.box.width==after.box.width && before.box.height==after.box.height
    }
}
