package com.dealpilot.mobile

import kotlinx.coroutines.channels.Channel
import kotlinx.coroutines.delay
import kotlinx.coroutines.withTimeoutOrNull

/** Retain just a wake-up, never the event, input text, screenshot or node handles. */
internal class ObservationPulse {
    private val changed=Channel<Unit>(Channel.CONFLATED)
    fun signal() { changed.trySend(Unit) }
    suspend fun awaitChange() {
        delay(120)
        withTimeoutOrNull(260) { changed.receive() }
    }
}

/** Survives a pause. A dispatched search is never repeated on resume. */
internal class SearchProgress {
    var types=0
    var submitted=false
    var readBack=false
}

internal class ObservedSearch(
    private val site: Store, private val ui: ComparePort, private val state: SearchProgress,
    private val status: (String)->Unit, private val log: (String)->Unit
) {
    suspend fun execute(q: String) {
        val started=System.nanoTime()
        var opened=false
        var home=false
        var focused=false
        var typedAt=-10
        var submittedHere=false
        var matches=0
        var buttons=0
        var imeTried=false
        val manual="搜索词已填好，请点键盘上的搜索，看到结果后点继续"
        val results="请在${site.title}打开“$q”的搜索结果后点继续"
        for (i in 1..22) {
            val p=ui.next(site)
            val field=p.searchField
            val value=field?.optString("value").orEmpty()
            val ready=value==q && field?.optBoolean("hintShown")==false
            val submit=p.find(ReadAction.SUBMIT)
            val ime=p.find(ReadAction.IME)
            val empty=p.cells.any { it.label.contains("没有找到相关") || it.label.contains("无搜索结果") }
            val list=!p.suggestions && (empty || p.listings().isNotEmpty())
            val ms=(System.nanoTime()-started)/1000000
            log("search frame=${p.frame} sample=$i ms=$ms field=${field!=null} focused=${field?.optBoolean("focused")} "+
                "readBack=$ready submit=${submit!=null} ime=${ime!=null} sent=${state.submitted} results=$list")
            if (!p.globalSearch) throw CompareHold("请打开${site.title}首页的全站搜索框")
            if (list) {
                val match=p.resultQueryMatches(q)
                if (match==true || match==null && submittedHere) return
                if (i>=4) throw CompareHold(results)
                continue
            }
            if (state.submitted) continue
            if (field==null) {
                if (opened || state.readBack || state.types>0 || p.resultsHeader) continue
                val entry=p.find(ReadAction.SEARCH)
                if (entry!=null && !p.cart && !p.detail) {
                    opened=ui.act(site,p,ReadAction.SEARCH,entry,q)
                } else if (!home && p.find(ReadAction.HOME)!=null) {
                    home=ui.act(site,p,ReadAction.HOME,q=q)
                } else if (!home && i>=3 && p.detail && !p.sheet) {
                    ui.back(site)
                    home=true
                }
                continue
            }
            if (p.cart || p.headedCart || p.detail || p.resultsHeader) continue
            if (!ready) {
                matches=0
                if (state.readBack) throw CompareHold(results)
                if (i-typedAt<5) continue
                val hint=field.optBoolean("hintShown") || value.startsWith("搜索京东商品") ||
                    value in setOf("搜索","搜索宝贝","搜索商品")
                if (value.isNotBlank() && !hint) throw CompareHold("搜索框里有其他内容，请清空后点继续")
                if (!field.optBoolean("focused")) {
                    if (!focused) focused=ui.act(site,p,ReadAction.FOCUS,field,q)
                } else if (state.types<2) {
                    state.types++
                    typedAt=i
                    ui.act(site,p,ReadAction.TYPE,field,q)
                } else break
                continue
            }
            if (!state.readBack) status("已确认搜索词，正在提交${site.title}搜索")
            state.readBack=true
            matches++
            val op=when {
                submit!=null && buttons<2 -> { buttons++; ReadAction.SUBMIT }
                ime!=null && matches>=3 && !imeTried -> { imeTried=true; ReadAction.IME }
                matches>=7 -> throw CompareHold(manual)
                else -> continue
            }
            // Set first so cancellation after dispatch cannot cause a second submission.
            state.submitted=true
            val sent=try { ui.act(site,p,op,q=q) } catch (hold: CompareHold) {
                // A visibility or binding hold happens before performAction. A cancellation
                // has no such guarantee, so leave submitted=true if cancellation escapes.
                state.submitted=false
                throw hold
            }
            if (sent) {
                submittedHere=true
                status("已提交，正在等${site.title}搜索结果")
            } else state.submitted=false
        }
        throw CompareHold(when {
            state.submitted -> "已提交搜索，请等结果出现后点继续"
            state.readBack -> manual
            state.types>0 -> results
            else -> "请打开${site.title}首页的全站搜索框后点继续"
        })
    }
}
