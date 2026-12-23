package com.dealpilot.mobile

import android.content.Context
import java.io.File

/** Debug-only, explicit one-shot check of the native JD entry. No query,
 * planner, visual fallback, result browsing or cart operations. */
internal object JdEntryProbe {
    private fun flag(context:Context)=File(context.cacheDir,"jd-entry-probe")
    fun enabled(context:Context)=BuildConfig.DEBUG &&
        System.currentTimeMillis()-flag(context).lastModified() in 0L..120_000L
    fun consume(context:Context)=enabled(context) && flag(context).delete()

    suspend fun run(ui:ComparePort,dispatched:()->Unit,log:(String)->Unit) {
        val p=ui.searchFrame(Store.JD,true)
        var reason="ok"
        val entry=JdHomeSearch.entry(p) { reason=it }
        val selected=JdHomeSearch.selectedMain(p)
        log("home window=${p.window} main=${p.jdMainFrame} selected=$selected native=$reason detail=${p.detail}")
        if (entry==null || !selected || p.detail || p.isCartSurface() || ComparePopup.modal(p) ||
            p.searchField!=null || p.jdEntryPoint(entry)==null)
            throw CompareHold("请确认京东首页和搜索栏","home_unconfirmed")
        var sent=false
        val accepted=ui.openSearch(Store.JD,p,entry,"") {
            sent=true
            dispatched()
            log("home_search dispatched window="+p.window)
        }
        if (!sent || !accepted) throw CompareHold("入口点击未确认","not_dispatched")
        val receipt=JdSearchAssist().apply { request(p.window); resume() }
        repeat(6) { i ->
            val fresh=ui.searchFrame(Store.JD,i==0)
            val field=fresh.searchField
            val focused=field?.optBoolean("focused")==true
            val empty=field!=null && (field.optBoolean("hintShown") || field.optString("value").isBlank())
            log("observe window=${fresh.window} editor=${field!=null} focused=$focused empty=$empty")
            if (fresh.pkg!=Store.JD.pkg || fresh.protected || fresh.blocked || ComparePopup.modal(fresh))
                throw CompareHold("已停止验证","unsafe_surface")
            if (focused && empty && receipt.ready(fresh)) {
                log("verified window=${fresh.window} focused=true empty=true")
                return
            }
        }
        throw CompareHold("未确认空白搜索框","no_editor_receipt")
    }
}
