package com.dealpilot.mobile

import org.json.JSONObject
import java.net.URLEncoder

/** Open the target store's search results for the confirmed query directly,
 * skipping its home page (red-packet popups, rotating hints, a covered search
 * bar) and the typing steps. The landing is still verified locally: only a
 * results page showing exactly this query counts as this task's search.
 * Otherwise the caller falls back to the home search. */
internal object SearchLink {
    fun url(store:Store, query:String):String? {
        val q=query.trim()
        if (q.isEmpty() || q.length>60 || q.any { it.isISOControl() }) return null
        return when (store) {
            // JD's public deep link router; it lands on com.jd.lib.search.view.Activity.ProductListActivity.
            Store.JD -> "openapp.jdmobile://virtual?params="+enc(JSONObject().put("category","jump")
                .put("des","productList").put("keyWord",q).put("from","search").toString())
            // MainSearchResultActivity is not exported; tbopen is Taobao's exported router.
            Store.TB -> "tbopen://m.taobao.com/tbopen/index.html?action=ali.open.nav&module=h5&h5Url="+
                enc("https://s.m.taobao.com/h5?q="+enc(q))
            Store.TM -> null
        }
    }

    /** Only a results page for exactly this query proves the link worked. */
    fun landed(p:ComparePage, store:Store, query:String):Boolean =
        p.pkg==store.pkg && p.window>=0 && p.state.optBoolean("screenReady") && !p.protected && !p.blocked &&
            p.resultsHeader && !p.isCartSurface() && !p.detail && !p.sheet && !p.suggestions &&
            p.resultQueryMatches(query)==true

    private fun enc(s:String)=URLEncoder.encode(s,"UTF-8").replace("+","%20")
}
