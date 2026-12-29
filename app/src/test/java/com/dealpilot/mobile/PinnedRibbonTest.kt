package com.dealpilot.mobile

import kotlinx.coroutines.runBlocking
import org.junit.Assert.*
import org.junit.Test

class PinnedRibbonTest {
    private val pane = Box(0, 152, 1280, 2720)
    private val ribbon = PinnedRibbon(83, Box(32, 184, 1248, 580))
    private val bar = CompareLayer(ribbon.id, 3, CoverSource.OWN, ribbon.bounds)
    private val button = Box(700, 2410, 1210, 2550)
    private val track = Box(920, 940, 922, 1900)
    private val search = Box(40, 210, 940, 290)

    @Test fun windowShotsAndUncoveredActionsKeepTheSameSurface() = runBlocking {
        val visibility = mutableListOf<Boolean>()
        val offsets = mutableListOf<Int>()
        val scope = RibbonVisibility({ area ->
            ribbon.offset(area, 12, 1600)?.also { offsets += it } != null
        }, {}, { visibility += it })
        // Exercise the number of app-window reads in the reported run.
        repeat(33) {
            scope.prepare()
            try {
                chooseCompareShot(ShotMode.AUTO, 34, {}) { mode ->
                    if (mode == ShotMode.DISPLAY) scope.hideForDisplay()
                    assertEquals(ShotMode.WINDOW, mode)
                    CompareMask(pane, listOf(bar)).excludingRibbon(ribbon).requireIsolated()
                }
            } finally { scope.finish() }
        }
        for (target in listOf(button, track)) {
            scope.prepare(target)
            try {
                CompareMask(pane, listOf(bar)).excludingRibbon(ribbon, target).requireIsolated()
            } finally { scope.finish() }
        }
        assertTrue(visibility.isEmpty())
        assertEquals(List(35) { 0 }, offsets)
    }

    @Test fun wrongWindowOrWrongGeometryIsNeverExempted() {
        val others = listOf(bar.copy(id = 84), bar.copy(source = CoverSource.KEYBOARD, type = 2),
            bar.copy(source = CoverSource.OTHER), bar.copy(source = CoverSource.SYSTEM),
            bar.copy(type = 1), bar.copy(box = pane))
        val actual = CompareMask(pane, listOf(bar) + others).excludingRibbon(ribbon)
        assertEquals(others, actual.layers)
        assertThrows(CompareObstruction::class.java) { actual.requireIsolated() }
        assertThrows(CompareObstruction::class.java) { actual.requireVisible(search, "搜索框") }
        assertThrows(CompareObstruction::class.java) {
            CompareMask(pane, listOf(bar)).excludingRibbon(null).requireIsolated()
        }
    }

    @Test fun overlapMustActuallyClearBeforeDispatch() {
        val offset = requireNotNull(ribbon.offset(search, 12, 1600))
        assertEquals(search.bottom + 12, ribbon.bounds.top + offset)
        assertNull(ribbon.offset(search, 12, offset - 1))
        val mask = CompareMask(pane, listOf(bar))
        for (area in listOf(search, Box(920, 560, 922, 1620))) {
            assertThrows(CompareObstruction::class.java) {
                mask.excludingRibbon(ribbon, area).requireIsolated()
            }
        }
        val shifted = ribbon.copy(bounds = Box(32, 184 + offset, 1248, 580 + offset))
        // Do not exempt stale accessibility bounds while the system catches up.
        assertThrows(CompareObstruction::class.java) {
            mask.excludingRibbon(shifted, search).requireIsolated()
        }
        CompareMask(pane, listOf(bar.copy(box = shifted.bounds)))
            .excludingRibbon(shifted, search).requireIsolated()
    }

    @Test fun displayFallbackHidesOnceAndRestoresOnFailure() = runBlocking {
        val changes = mutableListOf<Boolean>()
        val guard = RibbonVisibility({ true }, { fail("no displacement") }, { changes += it })
        guard.prepare()
        try {
            chooseCompareShot(ShotMode.AUTO, 34, {}) { mode ->
                if (mode == ShotMode.WINDOW) throw CompareCaptureFailure(CompareCaptureFault.COPY)
                assertTrue(guard.hideForDisplay())
                assertFalse(guard.hideForDisplay())
                throw CompareCaptureFailure(CompareCaptureFault.INTERNAL)
            }
        } catch (e: CompareCaptureFailure) {
            assertEquals(CompareCaptureFault.INTERNAL, e.reason)
        } finally { guard.finish() }
        assertEquals(listOf(true, false), changes)
    }

    @Test fun movementRevertsEvenOnInterruptionAndUnverifiedOverlayStillHides() {
        val changes = mutableListOf<String>()
        val guard = RibbonVisibility({ area ->
            if (area != null) changes += "shift"
            area != null
        }, { changes += "restore" }, { changes += "hide=$it" })
        guard.prepare(search)
        try {
            throw kotlinx.coroutines.CancellationException()
        } catch (_: kotlinx.coroutines.CancellationException) {
        } finally { guard.finish() }
        guard.prepare()
        guard.finish()
        assertEquals(listOf("shift", "restore", "hide=true", "hide=false"), changes)
    }
}
