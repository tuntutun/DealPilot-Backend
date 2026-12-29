package com.dealpilot.mobile

import org.json.JSONObject
import java.net.URLEncoder

/** Open the target store's search results for the confirmed query directly,
 * skipping its home page (red-packet popups, rotating hints, a covered search
 * bar) and the typing steps. An unreadable title needs independent verification
 * by the normal search-header reader before any cards can be collected. */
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

    enum class Landing { EXACT, VERIFY_HEADER, WAIT, OTHER }

    /** A sort bar alone may be a loading frame. Only a recognisable wrong
     * destination can trigger home fallback after the observation budget. */
    fun landing(p:ComparePage,store:Store,query:String):Landing {
        if (p.pkg!=store.pkg || p.window<0 || !p.state.optBoolean("screenReady") || p.blocked || p.protected ||
            p.state.optBoolean("protectedShop") || ComparePopup.modal(p))
            return Landing.WAIT
        if (!p.globalSearch || p.isCartSurface() || p.detail || p.sheet || p.suggestions ||
            !p.resultsHeader && !p.emptySearchResults) {
            if (p.state.optBoolean("truncated")) return Landing.WAIT
            return if (p.isCartSurface() || p.detail || p.suggestions || p.searchField!=null ||
                p.find(ReadAction.SEARCH)!=null || p.find(ReadAction.HOME)!=null || SearchBinding.home(p))
                Landing.OTHER else Landing.WAIT
        }
        val match=p.resultQueryMatches(query)
        if (match==false) return Landing.OTHER
        if (!p.emptySearchResults && p.listings().isEmpty()) return Landing.WAIT
        // Reaching the node limit below a readable query and card need not
        // suppress that evidence. A header crop still requires a complete tree.
        if (match==true) return Landing.EXACT
        return if (SearchHeader.available(p,true)) Landing.VERIFY_HEADER else Landing.WAIT
    }

    private fun enc(s:String)=URLEncoder.encode(s,"UTF-8").replace("+","%20")
}
