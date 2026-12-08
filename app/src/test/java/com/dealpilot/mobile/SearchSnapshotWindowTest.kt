package com.dealpilot.mobile

import org.junit.Assert.*
import org.junit.Test

class SearchSnapshotWindowTest {
    @Test fun searchReadsEachRootOnceAndPreservesOtherWindowPackages() {
        val freshReads = mutableListOf<Int>()
        var reusedReads = 0
        val packages = listOf(1, 2, 3).map { id ->
            snapshotWindowPackage(id, 2, true,
                current = { reusedReads++; "shop" },
                fresh = { freshReads += id; "window-$id" })
        }
        assertEquals(listOf("window-1", "shop", "window-3"), packages)
        assertEquals(listOf(1, 3), freshReads)
        assertEquals(1, reusedReads)
        // Including the initial applicationRoot call: 3 root reads rather than 4.
        assertEquals(3, 1 + freshReads.size)
    }

    @Test fun nonSearchAndPreDispatchSnapshotsKeepEveryFreshWindowRead() {
        val freshReads = mutableListOf<Int>()
        listOf(1, 2, 3).forEach { id ->
            assertEquals("window-$id", snapshotWindowPackage(id, 2, false,
                current = { fail("Non-search snapshots must not reuse their root"); null },
                fresh = { freshReads += id; "window-$id" }))
        }
        assertEquals(listOf(1, 2, 3), freshReads)
        assertEquals(4, 1 + freshReads.size)
    }

    @Test fun missingCurrentRootCannotSuppressAnyFreshRead() {
        var freshReads = 0
        assertEquals("current-window", snapshotWindowPackage(2, null, true,
            current = { fail("No observed root to reuse"); null },
            fresh = { freshReads++; "current-window" }))
        assertEquals(1, freshReads)
    }
}
