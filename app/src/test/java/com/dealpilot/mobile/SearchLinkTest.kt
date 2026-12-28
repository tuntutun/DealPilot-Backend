package com.dealpilot.mobile

import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import java.net.URLDecoder

/** 12-28: JD's home showed a red-packet popup that the phone could neither
 * recognise nor see (secure, black in captures) and the search-bar tap landed
 * on it. A results link skips the home page; the landing is still verified. */
class SearchLinkTest {
    private fun decode(s:String)=URLDecoder.decode(s,"UTF-8")

    @Test fun jdLinkCarriesTheExactQueryForTheProductList() {
        val url=requireNotNull(SearchLink.url(Store.JD,"小佩 饮水机 MAX2 耐高温版"))
        assertTrue(url.startsWith("openapp.jdmobile://virtual?params="))
        val params=JSONObject(decode(url.substringAfter("params=")))
        assertEquals("jump",params.getString("category"))
        assertEquals("productList",params.getString("des"))
        assertEquals("小佩 饮水机 MAX2 耐高温版",params.getString("keyWord"))
        assertFalse(url.contains(' '))
    }

    @Test fun taobaoLinkGoesThroughTheExportedRouter() {
        val url=requireNotNull(SearchLink.url(Store.TB,"小米手环11 NFC版 & 银色"))
        assertTrue(url.startsWith("tbopen://m.taobao.com/tbopen/index.html?action=ali.open.nav&module=h5&h5Url="))
        val inner=decode(url.substringAfter("h5Url="))
        assertTrue(inner.startsWith("https://s.m.taobao.com/h5?q="))
        assertEquals("小米手环11 NFC版 & 银色",decode(inner.substringAfter("q=")))
        // The '&' inside the query never splits the outer link's parameters.
        assertEquals(1,url.split("&h5Url=").size-1)
        assertFalse(url.substringAfter("h5Url=").contains('&'))
    }

    @Test fun noLinkForTmallOrAnUnusableQuery() {
        assertNull(SearchLink.url(Store.TM,"小米手环"))
        assertNull(SearchLink.url(Store.JD,"  "))
        assertNull(SearchLink.url(Store.JD,"a".repeat(61)))
        assertNull(SearchLink.url(Store.TB,"小米\n手环"))
    }

    @Test fun onlyAResultsPageForExactlyThisQueryCountsAsLanded() {
        val p=ComparePage(recordedSearchState("jd-results-091"),1)
        assertTrue(SearchLink.landed(p,Store.JD,"小米手环"))
        // Another, older search restored by the app never counts.
        assertFalse(SearchLink.landed(p,Store.JD,"小米"))
        assertFalse(SearchLink.landed(p,Store.TB,"小米手环"))
        assertFalse(SearchLink.landed(ComparePage(recordedSearchState("jd-home-045"),1),Store.JD,"小米手环"))
        assertFalse(SearchLink.landed(sampleCart(Store.JD,1),Store.JD,"小米手环"))
    }
}
