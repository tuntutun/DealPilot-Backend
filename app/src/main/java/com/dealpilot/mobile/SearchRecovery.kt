package com.dealpilot.mobile

import org.json.JSONArray
import org.json.JSONObject

/** A navigation turn sends only categorical evidence. The model never names
 * a node or a point. The final binding is repeated on the dispatch tree. */
internal object SearchBinding {
    private val resource=Regex("(?i)(?:(?:jd|tb|tmall|home|header|main|top)_?)*search_?(?:box|bar|view|layout|container|entry)")
    private val risks=Regex("直播|视频|拍照|扫码|热搜|领券|语音|识图|店内|本店|搜索历史|订单|授权|同意|广告")
    private fun allowed(p:ComparePage)=p.window>=0 && p.globalSearch && p.state.optBoolean("screenReady") &&
        !p.state.optBoolean("truncated") && !p.state.optBoolean("protectedShop") && !p.protected && !p.blocked &&
        !p.isCartSurface() && !p.sheet && !p.suggestions && !p.detail && p.searchField==null &&
        !ComparePopup.modal(p) && !GuidedSurface.popupClose(p.state) && !GuidedSurface.offerSurface(p.state) &&
        p.nodes.none { it.optBoolean("editable") } &&
        p.cells.none { it.label in setOf("订单详情","订单确认","交易详情","我的订单","确认收货","收银台") }

    fun home(p:ComparePage):Boolean {
        if (!allowed(p) || p.resultsHeader || p.pkg!=Store.TB.pkg && p.find(ReadAction.SEARCH)!=null) return false
        if (p.pkg==Store.JD.pkg) return JdHomeSearch.selectedMain(p)
        if (p.pkg !in setOf(Store.TB.pkg,Store.TM.pkg) || !SearchEntryGuard.hasNavigation(p.state)) return false
        val selected=p.cells.singleOrNull { it.rect.top>p.height*.78 &&
            (it.selected || it.label.endsWith("已选中")) } ?: return false
        return selected.rect.right<=p.width*.31 &&
            selected.label.replace(Regex("[,， ]"),"") in setOf("首页","首页已选中","首页首页已选中")
    }

    private fun button(p:ComparePage,n:JSONObject)=n.optBoolean("enabled") && n.optBoolean("clickable") &&
        n.isNull("checked") && !n.optBoolean("selected") && !n.optBoolean("editable") &&
        Box(0,0,p.width,p.height).contains(n.box()) && n.box().height in 1..p.height/10

    fun bar(p:ComparePage):JSONObject? {
        if (!home(p) || p.find(ReadAction.SEARCH)!=null) return null
        val n=p.nodes.singleOrNull {
            val b=it.box()
            button(p,it) && b.top>=p.height*.023 && b.bottom<p.height*.25 && b.width>=p.width*.5 &&
                (p.label(it) in setOf("全站搜索","搜商品","搜索京东商品","搜索淘宝商品") ||
                    resource.matches(it.optString("resourceId").substringAfterLast('/')) && p.label(it) in setOf("","搜索"))
        } ?: return null
        // No fallback around a previously rejected gesture, shortcut or overlapping control.
        if (p.nodes.any { other ->
            val label=p.label(other)
            other!==n && other.box().overlaps(n.box()) &&
                (other.optBoolean("clickable") || risks.containsMatchIn(label) ||
                    ComparePage.unsafe.containsMatchIn(label) || ComparePage.personal.containsMatchIn(label))
        }) return null
        return n
    }

    fun agrees(n:JSONObject,lines:List<Cell>):Boolean {
        val inside=lines.filter { it.rect.overlaps(n.box()) }
        return inside.any { n.box().contains(it.rect) && it.label in setOf("搜索","搜索商品","全站搜索","搜商品","搜索京东商品","搜索淘宝商品") } &&
            inside.none { risks.containsMatchIn(it.text) || ComparePage.localSearch.containsMatchIn(it.text) ||
                ComparePage.unsafe.containsMatchIn(it.text) || ComparePage.personal.containsMatchIn(it.text) }
    }

    fun back(p:ComparePage):JSONObject? {
        if (!allowed(p) || !p.resultsHeader || p.listings().isEmpty() || p.jdMainFrame ||
            p.cells.none { it.y<p.height*.28 && it.label.contains("搜索栏内容") }) return null
        return p.nodes.singleOrNull { button(p,it) && p.label(it)=="返回" &&
            it.box().right<p.width*.18 && it.box().bottom<p.height*.2 }
    }

    fun node(p:ComparePage,op:ReadAction)=when(op) {
        ReadAction.RECOVER_SEARCH -> bar(p)
        ReadAction.RETURN_RESULTS -> back(p)
        else -> null
    }

    fun rebind(old:ComparePage,n:JSONObject,fresh:ComparePage,op:ReadAction):JSONObject? {
        if (old.identity!=fresh.identity || node(old,op)!==n) return null
        if (op==ReadAction.RETURN_RESULTS && old.cells.filter { it.label.contains("搜索栏内容") }.map { it.label }!=
            fresh.cells.filter { it.label.contains("搜索栏内容") }.map { it.label }) return null
        return node(fresh,op)?.takeIf { BoundButton.same(n,it) }
    }
}

internal class SearchRecovery(private val session:ComparisonSession) {
    private val run get()=session.run
    private val ui get()=session.ui
    private val state get()=run.searchState
    private fun eligible()=run.navigationPlan && run.step==CompareStep.SEARCH && run.current==run.target &&
        run.brief?.task==run.id && !run.interrupted && run.pause.isEmpty() && run.replay?.locked==false &&
        run.replay?.pending.isNullOrEmpty() && !run.written && state.requireHome && !state.entrySent &&
        !state.submitted && !state.readBack && state.types==0 && !state.recoveryDone && run.calls<10 &&
        run.clock.remaining>7000

    suspend fun attempt(page:ComparePage):Boolean {
        if (!eligible() || page.pkg!=run.target.pkg) return false
        val revision=run.revision
        val back=SearchBinding.back(page)
        if (back==null && (!SearchBinding.home(page) || page.find(ReadAction.SEARCH)!=null)) return false
        val bar=if (back==null) SearchBinding.bar(page) else null
        val search=bar!=null && ui.searchEvidence(run.target,page,bar)
        if (!eligible() || run.revision!=revision) return false
        val facts=JSONObject().put("surface",if (back!=null) "old_results" else "home")
            .put("binding",when { back!=null -> "back"; search -> "search_bar"; else -> "none" })
            .put("ocrSearch",search).put("homeSelected",back==null)
        state.recoveryDone=true
        session.status("正在核对"+run.target.title+"搜索入口")
        val started=System.nanoTime()
        val reply=session.request("compare_vision",run.token().put("stage","navigation")
            .put("context",facts).put("crops",JSONArray()))
        run.calls=reply.getInt("calls")
        val action=reply.optString("nextAction")
        session.log("navigation action=$action window="+page.window+" binding="+facts.optString("binding")+
            " calls="+run.calls+" ms="+(System.nanoTime()-started)/1_000_000)
        if (run.revision!=revision || run.step!=CompareStep.SEARCH || run.interrupted || run.pause.isNotEmpty() ||
            run.current!=run.target || state.entrySent || state.submitted || state.types>0)
            throw CompareHold("任务状态已变化，未执行搜索操作","decision_changed")
        if (action=="OBSERVE_AGAIN" && !state.observedAgain) {
            state.observedAgain=true
            state.recoveryDone=false
            return true
        }
        val op=when {
            action=="OPEN_SEARCH" && search -> ReadAction.RECOVER_SEARCH
            action=="RETURN" && back!=null -> ReadAction.RETURN_RESULTS
            else -> {
                if (run.target==Store.JD && back==null) state.assist.request(page.window)
                throw CompareHold("未能确认全站搜索入口，请核对页面后继续","navigation_stop")
            }
        }
        val seed=back ?: bar ?: return false
        val fresh=ui.next(run.target)
        val n=SearchBinding.rebind(page,seed,fresh,op)
            ?: throw CompareHold("搜索页面已变化，未点击","navigation_changed")
        if (revision!=run.revision) throw CompareHold("比价进度已更新","decision_changed")
        if (!ui.navigate(run.target,fresh,op,n) {
            if (op==ReadAction.RECOVER_SEARCH) {
                state.entrySent=true
                state.requireHome=false
            }
            session.log("navigation dispatched op=$op window="+fresh.window)
        }) throw CompareHold("搜索入口已变化，未继续操作","navigation_changed")
        return true
    }
}
