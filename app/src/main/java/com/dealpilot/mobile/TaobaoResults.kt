package com.dealpilot.mobile

/** Taobao replaces the query and sort controls with a pinned tab row after pagination.
 * This proves only the layout. Query ownership belongs to the active platform loop. */
internal object TaobaoResults {
    fun collapsed(cells:List<Cell>,width:Int,height:Int):Boolean {
        val top=cells.filter { it.y in 1..height/8 }
        val tabs=listOf("全部","天猫","店铺").map { name ->
            top.singleOrNull { it.label==name && it.rect.width>0 } ?: return false
        }
        return tabs[0].x<width/3 && tabs[1].x in width/3..2*width/3 && tabs[2].x>2*width/3 &&
            tabs.maxOf { it.y }-tabs.minOf { it.y }<=height/35 &&
            tabs.drop(1).none { it.selected || it.checked==true }
    }

    // The sticky controls can resize or detach the scroll source within the
    // callback. Match only one viewport, with the same horizontal track.
    fun sameList(list:Box,reported:Box?,dy:Int):Boolean {
        if (list.width<=0 || list.height<=0 || dy==0 || kotlin.math.abs(dy.toLong())>list.height) return false
        if (reported==null) return true
        return kotlin.math.abs(reported.left-list.left)<=list.width/12 &&
            kotlin.math.abs(reported.right-list.right)<=list.width/12 &&
            kotlin.math.abs(reported.bottom-list.bottom)<=list.height/8 &&
            kotlin.math.abs(reported.top-list.top)<=list.height/3
    }
}
