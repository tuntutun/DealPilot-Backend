package com.dealpilot.mobile

import com.dealpilot.mobile.ReadAction.*
import kotlinx.coroutines.runBlocking
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

/** Drive the actual search loop and bind every action against a fresh copy of the recorded tree. */
class ObservedSearchReplayTest {
    private companion object {
        const val CART_PAGE = "jd-cart-search-home-070"
        const val HOME_CARDS = "jd-home-045"
        const val HOME_CHIPS = "jd-home-chips-091"
        const val IDLE = "jd-search-input-idle-091"
        const val READY = "jd-search-parent-20261208"
        const val RESULTS = "jd-results-091"
        const val QUERY = "小米手环"
    }

    private inner class Phone(
        var screen: String,
        val home: String = HOME_CARDS,
        val ignored: ReadAction? = null,
        val stalled: Boolean = false,
        val labelOnly: Boolean = false,
        val query: String = QUERY,
        val truncate: Boolean = false
    ) : ComparePort {
        val actions = mutableListOf<ReadAction>()
        val progress = SearchProgress()
        var waitForResults = 2
        private var frame = 0L
        private var sample = 0
        private var ignoredAt = 0
        private var typed = false

        suspend fun search() = ObservedSearch(Store.JD, this, progress, {}, {}).execute(query)

        override fun page(store: Store): ComparePage {
            assertEquals(Store.JD, store)
            val state = recordedSearchState(screen)
            // Keep layout and labels intact. Emulate the editor echo and the result caption only.
            if (typed && screen in setOf(IDLE, READY)) {
                val echo=if (truncate) query.take(3) else query
                state.getJSONArray("targets").objects().single { it.optBoolean("editable") }
                    .put("text", echo).put("value", echo)
            }
            if (screen==RESULTS && query!=QUERY) {
                val caption=state.getJSONArray("targets").objects().single { it.optString("ref")=="n11" }
                caption.put("text",caption.getString("text").replace(QUERY,query))
            }
            return ComparePage(state, ++frame)
        }

        override suspend fun next(store: Store): ComparePage {
            sample++
            if (typed && screen == IDLE && !labelOnly) screen = READY
            if (progress.submitted && waitForResults-- <= 0) screen = RESULTS
            return page(store).also { p ->
                if (screen == IDLE && !typed) p.find(SUBMIT)?.let {
                    assertNull("尚未回读关键词", p.rebind(p, it, SUBMIT, query))
                }
                if (screen == RESULTS) {
                    assertTrue(p.listings().isNotEmpty())
                    assertEquals(true, p.resultQueryMatches(query))
                }
            }
        }

        override suspend fun act(site: Store, old: ComparePage, op: ReadAction, n: JSONObject?, q: String): Boolean {
            assertSame(old.find(op), n)
            val live = page(site)
            val bound = requireNotNull(live.rebind(old, requireNotNull(n), op, q)) { "$screen cannot bind $op" }
            val hit = requireNotNull(live.actionHit(op, bound))
            assertEquals(op == SEARCH || op == SUBMIT && !bound.optBoolean("clickable"), hit.gesture)
            assertTrue(bound.box().contains(hit.area))
            actions += op
            when (op) {
                HOME -> {
                    assertEquals("n83", bound.getString("ref"))
                    assertEquals(bound.box().x, hit.area.x)
                    assertEquals(bound.box().y, hit.area.y)
                }
                SEARCH -> {
                    assertEquals(if (screen == HOME_CARDS) "n98" else "n62", bound.getString("ref"))
                    val (x, y) = requireNotNull(live.jdEntryPoint(bound))
                    val tap = Box(x, y, x+1, y+1)
                    assertEquals(tap, hit.area)
                    val avoid = if (screen == HOME_CARDS) listOf("n101", "n102", "n103")
                        else listOf("n63", "n64", "n67", "n68")
                    for (ref in avoid) assertFalse("tapped $ref", live.node(ref)!!.box().overlaps(tap))
                }
                TYPE -> {
                    assertEquals(IDLE, screen)
                    assertEquals(query, q)
                    assertTrue(bound.getBoolean("editable"))
                    assertEquals(bound.box(), hit.area)
                    typed = true
                }
                SUBMIT -> {
                    assertTrue(progress.readBack)
                    assertEquals(if (labelOnly) IDLE else READY, screen)
                    assertEquals(query, live.searchField!!.getString("value"))
                    assertEquals(if (labelOnly) "n6" else "n5", bound.getString("ref"))
                    assertEquals(!labelOnly, bound.getBoolean("clickable"))
                    val box = bound.box()
                    assertEquals(if (labelOnly) Box(box.x, box.y, box.x+1, box.y+1) else box, hit.area)
                    assertEquals(1, actions.count { it == SUBMIT })
                }
                else -> error("Unexpected $op on $screen")
            }
            if (op == ignored) {
                if (ignoredAt == 0) {
                    ignoredAt = sample
                    return true // Android accepted the tap, but the page did not change.
                }
                assertTrue("retried without observing the page", sample - ignoredAt >= 5)
                if (stalled) return true
            }
            if (op == HOME) screen = home
            if (op == SEARCH) screen = IDLE
            return true
        }

        override suspend fun launch(store: Store) = error("launch")
        override suspend fun back(site: Store) = error("back")
        override suspend fun waitPage(store: Store, ready: (ComparePage) -> Boolean) = error("waitPage")
        override suspend fun product(site: Store, p: ComparePage) = error("product")
        override suspend fun cards(site: Store, p: ComparePage, cards: List<Listing>) = error("cards")
        override suspend fun readCart(site: Store, p: ComparePage, target: CartTarget) = error("cart")
    }

    @Test fun cartToResultsViaHomeWithAddButtons() = runBlocking {
        val phone = Phone(CART_PAGE)
        phone.search()
        assertEquals(listOf(HOME, SEARCH, TYPE, SUBMIT), phone.actions)
        assertEquals(RESULTS, phone.screen)
    }

    @Test fun requireTheCompleteQueryBeforeEitherSubmissionRoute() = runBlocking {
        verifyQuery("示例牌篮球鞋低帮实战训练鞋 XY1234-567 黑白")
    }

    internal suspend fun verifyQuery(term: String) {
        for (label in listOf(false,true)) {
            val normal=Phone(CART_PAGE,labelOnly=label,query=term)
            normal.search()
            assertEquals(listOf(HOME,SEARCH,TYPE,SUBMIT),normal.actions)
            val partial=Phone(CART_PAGE,labelOnly=label,query=term,truncate=true)
            try { partial.search(); fail("truncated echo") } catch (_: CompareHold) {}
            assertEquals(listOf(HOME,SEARCH,TYPE),partial.actions)
        }
    }

    @Test fun retriesUnchangedCartHomeOnce() = runBlocking {
        val phone = Phone(CART_PAGE, home = HOME_CHIPS, ignored = HOME)
        phone.search()
        assertEquals(listOf(HOME, HOME, SEARCH, TYPE, SUBMIT), phone.actions)
        assertEquals(RESULTS, phone.screen)
    }

    @Test fun alreadyOnHomeRetriesOnlyTheUnresponsiveEntry() = runBlocking {
        val phone = Phone(HOME_CHIPS, ignored = SEARCH, labelOnly = true)
        phone.search()
        assertEquals(listOf(SEARCH, SEARCH, TYPE, SUBMIT), phone.actions)
        assertEquals(RESULTS, phone.screen)
    }

    @Test fun unchangedNavigationStopsAfterTwoTaps() = runBlocking {
        for ((screen, action) in listOf(CART_PAGE to HOME, HOME_CARDS to SEARCH)) {
            val phone = Phone(screen, ignored = action, stalled = true)
            try { phone.search(); fail("stalled $action") } catch (_: CompareHold) {}
            assertEquals(listOf(action, action), phone.actions)
        }
    }

    @Test fun resumedSearchWaitsForTheResultWithoutDispatchingAgain() = runBlocking {
        val phone = Phone(HOME_CARDS)
        phone.waitForResults = 40
        try { phone.search(); fail("no results yet") } catch (_: CompareHold) {}
        assertTrue(phone.progress.submitted)
        phone.waitForResults = 1
        phone.search()
        assertEquals(RESULTS, phone.screen)
        assertEquals(listOf(SEARCH, TYPE, SUBMIT), phone.actions)
    }

    @Test fun anotherTermAlreadyInTheEditorIsNeverOverwritten() = runBlocking {
        val phone = Phone(READY)
        try { phone.search(); fail("different query") } catch (_: CompareHold) {}
        assertTrue(phone.actions.isEmpty())
    }
}
