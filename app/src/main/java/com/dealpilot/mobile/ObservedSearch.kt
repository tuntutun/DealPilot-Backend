package com.dealpilot.mobile

import java.util.concurrent.atomic.AtomicBoolean
import kotlinx.coroutines.delay
import org.json.JSONObject

/** Retain just a wake-up, never the event, input text, screenshot or node handles. */
internal class ObservationPulse(private val wait:suspend (Long)->Unit = { delay(it) }) {
    private val changed = AtomicBoolean(false)
    fun signal() { changed.set(true) }

    // Only one consumer. No queue, receive loop or timeout job on the UI thread.
    // Keep the original 120 ms debounce and 380 ms maximum observation interval.
    suspend fun awaitChange() {
        wait(120)
        repeat(4) {
            if (changed.getAndSet(false)) return
            wait(65)
        }
        changed.set(false)
    }
}

/** Survives a pause. A dispatched search is never repeated on resume. */
internal class SearchProgress {
    var types=0
    var submitted=false
    var readBack=false
    var adAttempted=false
    val jdReturn=JdSearchReturn()
    val assist=JdSearchAssist()
}

/** Retry only the same navigation control on the same, still-visible screen. */
internal class EntryAttempt {
    private var target: Pair<Int,Box>?=null
    private var repeats=0
    private var lastSample=0
    var attempts=0
        private set
    fun allow(page: ComparePage, node: JSONObject, sample: Int): Boolean {
        val key=page.window to node.box()
        if (sample!=lastSample+1 || key!=target) repeats=0
        lastSample=sample
        if (attempts>0) {
            if (attempts>=2 || page.pkg!=Store.JD.pkg || target!=null && key!=target) return false
            if (target!=null && ++repeats<5) return false
        }
        target=key
        attempts++
        return true
    }
    fun dispatched(site:Store, sent:Boolean) {
        // Other platforms retain the existing behaviour when a stale binding prevented a tap.
        if (!sent && site!=Store.JD) attempts=0
        if (!sent && site==Store.JD && attempts==1) target=null
    }
}

internal class ObservedSearch(
    private val site: Store, private val ui: ComparePort, private val state: SearchProgress,
    private val status: (String)->Unit, private val log: (String)->Unit
) {
    suspend fun execute(q: String) {
        val started=System.nanoTime()
        val entryAttempt=EntryAttempt()
        val homeAttempt=EntryAttempt()
        var backed=site==Store.JD && state.jdReturn.attempted
        var inspected=false
        var mainWindow:Int?=null
        var repeated=0
        var lastBlock:String?=null
        var assistedFrames=0
        var focused=false
        var typedAt=-10
        var submittedHere=false
        var popupWait=0
        var matches=0
        var buttons=0
        var imeTried=false
        val manual="搜索词已填好，请点键盘上的搜索，看到结果后点继续"
        val results="请在${site.title}打开“$q”的搜索结果后点继续"
        for (i in 1..22) {
            val observed=ui.next(site)
            if (state.assist.awaiting) {
                // During a manual hand-off no navigation, dismissal or typing may race a click.
                if (!state.assist.ready(observed)) {
                    if (++assistedFrames>=5) throw CompareHold("请打开京东首页的全站搜索框后点继续")
                    continue
                }
                log("search assisted window="+observed.window)
            }
            val p=mainWindow?.let { JdHomeSearch.afterMain(observed,it) } ?: observed
            if (site==Store.JD && state.jdReturn.pending) {
                val ready=state.jdReturn.observe(p)
                log("jd_return window="+p.window+" stable="+ready)
                if (!ready) continue
            }
            val field=p.searchField
            val value=field?.optString("value").orEmpty()
            val ready=value==q && field?.optBoolean("hintShown")==false
            val submit=p.find(ReadAction.SUBMIT)
            val ime=p.find(ReadAction.IME)
            val empty=p.cells.any { it.label.contains("没有找到相关") || it.label.contains("无搜索结果") }
            val list=!p.suggestions && (empty || p.listings().isNotEmpty())
            val ms=(System.nanoTime()-started)/1000000
            log("search frame=${p.frame} sample=$i ms=$ms field=${field!=null} focused=${field?.optBoolean("focused")} "+
                "readBack=$ready submit=${submit!=null} ime=${ime!=null} sent=${state.submitted} results=$list "+
                "window=${p.window} cart=${p.cart} detail=${p.detail} header=${p.resultsHeader}")
            if (ComparePopup.modal(p)) {
                val close=p.find(ReadAction.DISMISS_AD)
                if (close==null || state.types>0 || state.readBack || state.submitted)
                    throw CompareHold("请处理当前弹窗后继续搜索")
                if (!state.adAttempted) {
                    state.adAttempted=true
                    status("正在关闭搜索页广告")
                    val sent=ui.act(site,p,ReadAction.DISMISS_AD,close)
                    log("search ad_close sent=$sent window="+p.window)
                    if (!sent) throw CompareHold("广告关闭按钮已变化，请手动关闭后继续")
                } else if (++popupWait>=4) throw CompareHold("请手动关闭广告后继续搜索")
                continue
            }
            if (!p.globalSearch) throw CompareHold("请打开${site.title}首页的全站搜索框")
            if (list) {
                val match=p.resultQueryMatches(q)
                if (match==true || match==null && submittedHere) return
                if (i>=4) throw CompareHold(results)
                continue
            }
            if (state.submitted) continue
            if (field==null) {
                if (state.readBack || state.types>0 || p.resultsHeader || p.sheet) continue
                var reason="unconfirmed"
                val entry=if (site==Store.JD) JdHomeSearch.entry(p) { reason=it }?.takeIf {
                    (p.jdEntryPoint(it)!=null).also { safe -> if (!safe) reason="no_safe_point" }
                } else p.find(ReadAction.SEARCH)
                val home=p.find(ReadAction.HOME)
                if (site==Store.JD && entry==null && home==null && entryAttempt.attempts==0) {
                    val key="${p.window}/$reason/${p.confirmedHome}"
                    repeated=if (key==lastBlock) repeated+1 else 1
                    lastBlock=key
                    if (repeated==1) log("jd_entry blocked=$reason window=${p.window} recovery=${p.confirmedHome}")
                    if (repeated >= (if (mainWindow==p.window) 3 else 6)) {
                        if (mainWindow==p.window) state.assist.request(p.window)
                        break
                    }
                } else {
                    repeated=0
                    lastBlock=null
                }
                if (entry!=null && !p.cart && !p.detail) {
                    if (entryAttempt.allow(p,entry,i)) {
                        status(if (entryAttempt.attempts==1) "正在打开${site.title}搜索框" else "搜索框没打开，正在重新定位")
                        entryAttempt.dispatched(site,ui.act(site,p,ReadAction.SEARCH,entry,q))
                    }
                } else if (entryAttempt.attempts==0 && home!=null && !backed && !p.jdSearchHome) {
                    if (homeAttempt.allow(p,home,i)) {
                        status("正在回到${site.title}首页搜索")
                        homeAttempt.dispatched(site,ui.act(site,p,ReadAction.HOME,home,q))
                    }
                } else if (!backed && entryAttempt.attempts==0 &&
                    (homeAttempt.attempts==0 || site==Store.JD && p.jdMainFrame && JdHomeSearch.hasNavigation(p,p.cells)) &&
                    (i>=3 || site==Store.JD && repeated>=2 && p.jdMainFrame)) {
                    if (site==Store.JD) {
                        if (!inspected && JdSearchLanding.canInspect(p)) {
                            inspected=true
                            val decision=ui.inspectJdLanding(p)
                            log("jd_landing window="+p.window+" main="+p.jdMainFrame+
                                " nav="+JdHomeSearch.hasNavigation(p,p.cells)+" decision="+decision)
                            if (decision==JdLanding.MAIN) {
                                mainWindow=p.window
                                repeated=0
                                lastBlock=null
                            }
                            if (decision==JdLanding.PRODUCT && JdSearchLanding.detailBar(p)!=null) {
                                ui.leaveJdDetail(p,state.jdReturn)
                                backed=true
                            }
                        }
                    } else if (p.detail) {
                        ui.back(site)
                        backed=true
                    }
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
                    if (state.types==0) status("正在填写${site.title}搜索词")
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
            entryAttempt.attempts>0 -> "没能打开${site.title}搜索框，请点开首页搜索栏后继续"
            homeAttempt.attempts>0 -> "还没找到全站搜索栏，请回到${site.title}首页后继续"
            else -> "请打开${site.title}首页的全站搜索框后点继续"
        })
    }
}
