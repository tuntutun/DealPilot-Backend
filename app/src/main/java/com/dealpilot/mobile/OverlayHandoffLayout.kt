package com.dealpilot.mobile

/** A visible handoff keeps its own small touch rectangle clear of the expanded controls. */
internal object OverlayHandoffLayout {
    fun place(width:Int,height:Int,screenWidth:Int,screenHeight:Int,orb:OverlayOrbLayout.Box,
              commands:List<OverlayOrbLayout.Box>,density:Float):OverlayOrbLayout.Box =
        find(width,height,screenWidth,screenHeight,orb,commands,density)
            ?: OverlayOrbLayout.clamp((screenWidth-width)/2,screenHeight-height-12,width,height,screenWidth,screenHeight,12)

    /** Used while choosing the fan as well as while placing the actual handoff. */
    fun find(width:Int,height:Int,screenWidth:Int,screenHeight:Int,orb:OverlayOrbLayout.Box,
             commands:List<OverlayOrbLayout.Box>,density:Float):OverlayOrbLayout.Box? {
        fun dp(value:Int)=(value*density).toInt()
        val inset=dp(12);val occupied=listOf(orb)+commands
        val right=orb.x>screenWidth/2
        val preferredX=if(right)orb.x-width-dp(6)else orb.x+orb.width+dp(6)
        val candidates=mutableListOf(OverlayOrbLayout.clamp(preferredX,orb.y-dp(18),width,height,screenWidth,screenHeight,inset))
        for(y in listOf(dp(52),screenHeight-height-dp(24),occupied.minOf{it.y}-height-dp(10),occupied.maxOf{it.y+it.height}+dp(10))) {
            for(x in listOf(screenWidth-width-inset,inset))candidates.add(OverlayOrbLayout.clamp(x,y,width,height,screenWidth,screenHeight,inset))
        }
        candidates.firstOrNull{candidate->occupied.none{candidate.overlaps(it)}}?.let{return it}
        for(y in inset..(screenHeight-height-inset).coerceAtLeast(inset) step dp(8).coerceAtLeast(1)) {
            for(x in listOf(inset,screenWidth-width-inset)) {
                val candidate=OverlayOrbLayout.Box(x,y,width,height)
                if(occupied.none{candidate.overlaps(it)})return candidate
            }
        }
        return null
    }
}
