package com.dealpilot.mobile

import org.junit.Assert.*
import org.junit.Test

class OverlayOrbLayoutTest {
    @Test fun theFanAndItsLabelsStayInsidePortraitAndLandscapeAtEveryEdge() {
        for((width,height) in listOf(390 to 844,844 to 390,320 to 568,568 to 320)) {
            for(x in listOf(8,width-68))for(y in listOf(24,height/2,height-84)) {
                val orb=OverlayOrbLayout.clamp(x,y,60,60,width,height,24)
                val commands=OverlayOrbLayout.commands(orb,width,height,1f)
                assertEquals(4,commands.size)
                commands.forEach {
                    assertTrue("$width x $height: $it",it.x>=0&&it.y>=0&&it.x+it.width<=width&&it.y+it.height<=height)
                    assertFalse("child covers main: $it / $orb",it.overlaps(orb))
                }
                for(i in commands.indices)for(j in i+1 until commands.size)assertFalse("labels/windows overlap: ${commands[i]} / ${commands[j]}",commands[i].overlaps(commands[j]))
            }
        }
    }
    @Test fun physicalDensityDoesNotChangeHitTargetSizesOrSafeBounds() {
        val orb=OverlayOrbLayout.clamp(984,1620,180,180,1170,2532,72)
        val commands=OverlayOrbLayout.commands(orb,1170,2532,3f)
        assertTrue(commands.all{it.width==210&&it.height==228})
        assertTrue(commands.all{it.x>=24&&it.x+it.width<=1146&&it.y>=24&&it.y+it.height<=2508})
    }
    @Test fun rotationClampsThePreviousPositionWithoutResettingItsTask() {
        val rotated=OverlayOrbLayout.clamp(328,730,60,60,844,390,24)
        assertEquals(306,rotated.y)
        assertEquals(328,rotated.x)
    }
    @Test fun threeCommandsUseTheirOwnFanAndFitWithoutOverlappingAtEveryEdge(){
        for((width,height)in listOf(390 to 844,844 to 390,320 to 568,568 to 320)){
            for(x in listOf(8,width-68))for(y in listOf(24,height/2,height-84)){
                val orb=OverlayOrbLayout.clamp(x,y,60,60,width,height,24)
                val commands=OverlayOrbLayout.commands(orb,width,height,1f,3)
                assertEquals(3,commands.size)
                commands.forEach{assertTrue(it.x>=0&&it.y>=0&&it.x+it.width<=width&&it.y+it.height<=height);assertFalse(it.overlaps(orb))}
                for(i in commands.indices)for(j in i+1 until commands.size)assertFalse(commands[i].overlaps(commands[j]))
            }
        }
        val orb=OverlayOrbLayout.Box(322,480,60,60)
        assertNotEquals(OverlayOrbLayout.commands(orb,390,844,1f,4).take(3),OverlayOrbLayout.commands(orb,390,844,1f,3))
    }
}
