package com.dealpilot.mobile

import org.junit.Assert.*
import org.junit.Test

class OverlayHandoffLayoutTest {
    @Test fun visibleHandoffNeverCoversTheMainOrbOrExpandedControlsAtCornersOrInLandscape(){
        for((width,height)in listOf(390 to 844,844 to 390,320 to 568,568 to 320,360 to 640,640 to 360)){
            for(count in listOf(3,4))for(x in listOf(8,width-68))for(y in listOf(24,height/2,height-84)){
                val orb=OverlayOrbLayout.clamp(x,y,60,60,width,height,8)
                val commands=OverlayOrbLayout.commands(orb,width,height,1f,count)
                val handoff=OverlayHandoffLayout.place(252,120,width,height,orb,commands,1f)
                assertTrue("handoff outside $width x $height: $handoff",handoff.x>=0&&handoff.y>=0&&handoff.x+handoff.width<=width&&handoff.y+handoff.height<=height)
                (commands+orb).forEach{assertFalse("handoff $handoff covers $it in $width x $height",handoff.overlaps(it))}
            }
        }
    }
}
