package com.dealpilot.mobile

/** Presentation geometry shared by the expanded guide and its draggable left-edge tab. */
internal object OverlayPanelPlacement {
    fun clamp(x:Int,y:Int,width:Int,height:Int,screenWidth:Int,inset:Int,minY:Int,maxY:Int)=
        OverlayOrbLayout.Box(x.coerceIn(inset,(screenWidth-width-inset).coerceAtLeast(inset)),
            y.coerceIn(minY,maxY.coerceAtLeast(minY)),width,height)
    fun bookmark(panel:OverlayOrbLayout.Box,x:Int,width:Int,height:Int)=
        OverlayOrbLayout.Box(x,panel.y+(panel.height-height)/2,width,height)
}
