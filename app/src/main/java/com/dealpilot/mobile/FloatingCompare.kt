package com.dealpilot.mobile

import android.content.Context
import android.graphics.Rect
import android.os.SystemClock
import android.provider.Settings
import android.view.accessibility.AccessibilityEvent
import kotlinx.coroutines.*
import org.json.JSONObject
import java.io.File
import java.time.LocalDate

/** Main-thread coordinator. Revocation happens locally, before any network cancellation. */
internal data class CompareGate(val state: String, val task: String? = null) {
    companion object {
        fun read(status: JSONObject): CompareGate {
            if (!status.optBoolean("ready")) return CompareGate("waiting")
            val active = status.optString("active_task_id").takeUnless { status.isNull("active_task_id") || it.isBlank() }
            if (active != null && status.optString("active_task_status") != "PAUSED")
                return CompareGate("chat",active)
            if ((status.optJSONArray("queued_task_ids")?.length() ?: 0)>0) return CompareGate("queued")
            return CompareGate("ready")
        }
    }
}

internal class FloatingCompare(private val service: MobileService, private val phone: PhoneAccessibilityService) {
    private val controller get() = (service.application as MobileApplication).controller
    private val prefs = service.getSharedPreferences("dp_compare_read",Context.MODE_PRIVATE)
    private val scope = CoroutineScope(SupervisorJob()+Dispatchers.Main)
    private val window = CompareWindow(service,::action)
    fun pinnedRibbon() = window.pinnedRibbon()
    private val enabled get() = prefs.getBoolean("enabled",false)
    private var gate = CompareGate("waiting")
    private val busy get() = gate.state != "ready" || controller.bridge.owner == "AGENT"
    val homeState get() = when {
        gate.state != "ready" -> gate.state
        busy -> "waiting"
        active != null -> "running"
        else -> "ready"
    }
    val pausableTask get() = gate.task
    val ownsOverlay get() = enabled && !busy && Settings.canDrawOverlays(service)
    private var active: CompareRun? = restoreComparison(CompareHistory.current(service),null,CompareClock(SystemClock::elapsedRealtime))
    private var syncing:Job?=null
    private var heartbeat:Job?=null
    private var pauseCall:Job?=null
    private var checked=false
    private var nextSync=0L
    private var lastContact=0L
    private val liveness=CompareLiveness()
    private var waiting=""
    private var repeatFrom:JSONObject?=null
    private var preferred:Store?=null
    private var needsRefresh=false
    private var last: CompareRun? = null
    private var job: Job? = null
    private var generation = 0
    private var expanded = active!=null
    private var minimized = false
    private var setup = false
    private var reviewed = ""
    private val journal = object : ReplayJournal {
        override fun previouslyAdded(run:CompareRun)=CompareHistory.previouslyAdded(service,run)
        override fun store(operation: String, site: Store, kind: String): Boolean =
            prefs.edit().putString("pending",operation).putString("pendingSite",site.title)
                .putString("pendingKind",kind).commit()
        override fun clear(operation: String) {
            if (prefs.getString("pending","")==operation)
                prefs.edit().remove("pending").remove("pendingSite").remove("pendingKind").commit()
        }
    }
    private var hidden = false
    private var tip = ""
    private var finishNote = ""
    private var lastStopped = false
    private var expected: ExpectedEvent? = null
    private var homeAcknowledged=false

    fun cartInspection(site:Store,p:ComparePage):Boolean = active?.let {
        it.current==site && it.target==site && it.step in setOf(CompareStep.INVENTORY,CompareStep.RESTORE,
            CompareStep.RECONCILE,CompareStep.CART_TARGET,CompareStep.CART_TARGET_TOTAL) &&
            it.replay?.cartArrival?.inspection(site,p)==true
    }==true
    private var memory: List<String> = emptyList()
    private var memoryWindow = -1
    private var memorySite: Store? = null
    private var memoryQty = 0
    private var observe: Job? = null
    private var needsRestart = false
    private var lastTick = 0L

    private fun rememberSelection(site: Store, windowId: Int) {
        observe?.cancel()
        observe = scope.launch {
            delay(270)
            if (!enabled || busy || active != null || !phone.compareReady() || phone.compareStore() != site) return@launch
            val p = runCatching { phone.comparePage(site).page }.getOrNull() ?: return@launch
            if (p.window != windowId || !p.detail || p.protected || p.cart) return@launch
            if (p.sheet || p.selected.isNotEmpty()) {
                memoryWindow = windowId
                memorySite = site
                memory = p.selected
                memoryQty = p.qty
            }
        }
    }

    /** Called before scroll/selection processing, including when already
     * paused. A verification window can arrive over a just-opened live room. */
    fun platformStop(stop:ComparePlatformStop,windowId:Int) {
        val r=active ?: return
        if (phone.compareSafety.current(r)!=stop) return
        stop.rejectLanding(r)
        trace(r,"platform_stop reason="+stop.code+" window="+windowId+" id="+(r.candidate?.optInt("id") ?: 0))
        if (r.pause.isEmpty()) {
            shotReason=stop.code
            hold(stop.hint)
            return
        }
        if (job?.isActive==true) invalidate() // cancel a pending cold recovery
        if (stop.replaces(r.pause,r.interrupted,!r.replay?.pending.isNullOrEmpty())) {
            r.pause=stop.hint
            r.event("pause",r.pause)
            CompareHistory.save(service,r)
        }
        render()
    }

    private fun refusePlatform(stop:ComparePlatformStop?):Boolean {
        if (stop==null) return false
        toast(stop.hint)
        return true
    }

    private var jdOverlay:JdOverlayScroll?=null

    fun jdSearchShot(window:Int,mask:CompareMask) {
        val r=active ?: return
        if (r.current==Store.JD && r.target==Store.JD && r.step==CompareStep.SEARCH && r.pause.isEmpty() &&
            r.searchState.requireHome && !r.searchState.entrySent)
            jdOverlay=JdOverlayScroll(window,mask,SystemClock.uptimeMillis())
    }

    fun event(e: AccessibilityEvent) {
        val r = active
        if (r!=null && r.pause.isEmpty() && e.eventType==AccessibilityEvent.TYPE_WINDOWS_CHANGED) r.changes.signal()
        if (!enabled || busy || e.packageName?.toString() == service.packageName) return
        val pkg = e.packageName?.toString() ?: return
        val site = Store.entries.firstOrNull { it.pkg == pkg }
        val state = e.eventType == AccessibilityEvent.TYPE_WINDOW_STATE_CHANGED
        if (r == null) {
            if (entryArmed && (state || e.eventType==AccessibilityEvent.TYPE_VIEW_CLICKED ||
                e.eventType==AccessibilityEvent.TYPE_VIEW_TEXT_CHANGED ||
                e.eventType==AccessibilityEvent.TYPE_VIEW_SCROLLED && (e.scrollDeltaX!=0 || e.scrollDeltaY!=0)))
                entryArmed=false
            if (state && (memorySite != site || e.windowId != memoryWindow)) {
                memory = emptyList()
                memoryQty = 0
            }
            if (site != null && (e.eventType == AccessibilityEvent.TYPE_VIEW_CLICKED ||
                e.eventType == AccessibilityEvent.TYPE_VIEW_TEXT_CHANGED)) rememberSelection(site,e.windowId)
            return
        }
        // Invalidate navigation landmarks even if the user switches or
        // edits options while paused. A later read must start afresh.
        if (state || e.eventType==AccessibilityEvent.TYPE_VIEW_CLICKED ||
            e.eventType==AccessibilityEvent.TYPE_VIEW_TEXT_CHANGED ||
            e.eventType==AccessibilityEvent.TYPE_VIEW_SCROLLED &&
                (e.action!=0 || window.touching() || r.pause.isNotEmpty()))
            r.visit.picker?.progress?.clear()
        if (r.pause.isNotEmpty()) return
        if (site==r.current) r.changes.signal()
        if (state) {
            jdOverlay=null
            if (r.searchState.arrival.taobao.pending) {
                hold("页面已切换，请确认位置后继续")
                return
            }
            r.visit.destination(site,e.windowId,e.className?.toString(),e.eventTime)
            r.replay?.cartArrival?.destination(site,e.windowId,e.className?.toString(),e.eventTime)
            if (site==Store.JD && r.current==Store.JD && r.step==CompareStep.SEARCH)
                r.searchState.jdReturn.destination(e.windowId)
            if (site==null && phone.compareLaunching(r,pkg)) {
                trace(r,"launch window transient route="+r.searchState.dispatched)
                r.changes.signal()
                return
            }
            if (site != r.current && !(r.step == CompareStep.OPEN && site == r.source) &&
                phone.compareStore() != r.current) hold("已切换页面，点继续前请回到"+r.current.title)
            return
        }
        if (e.eventType !in setOf(AccessibilityEvent.TYPE_VIEW_CLICKED,AccessibilityEvent.TYPE_VIEW_SCROLLED,
                AccessibilityEvent.TYPE_VIEW_TEXT_CHANGED)) return
        if (e.eventType==AccessibilityEvent.TYPE_VIEW_SCROLLED && site==null && r.current==Store.JD &&
            r.step==CompareStep.SEARCH && r.searchState.requireHome && !r.searchState.entrySent &&
            e.action==0 && !window.touching() && jdOverlay?.matches(pkg,e.windowId,e.scrollDeltaX,e.scrollDeltaY,
                e.eventTime,SystemClock.uptimeMillis()) { main -> phone.jdOverlayMask(main,e.windowId) }==true) {
            jdOverlay=null
            trace(r,"jd_system_scroll recheck layer="+e.windowId+" dy="+e.scrollDeltaY)
            r.changes.signal()
            return
        }
        if (e.eventType==AccessibilityEvent.TYPE_VIEW_SCROLLED && site==Store.TB && r.current==site &&
            r.target==site && r.platformPlan && r.step in setOf(CompareStep.OPEN,CompareStep.SEARCH) &&
            r.searchState.dispatched==SearchLaunch.HOME &&
            r.searchState.requireHome && !r.searchState.entrySent && !r.searchState.submitted && r.searchState.types==0 &&
            (expected==null || expected?.home==true || expected?.type==AccessibilityEvent.TYPE_WINDOW_STATE_CHANGED) &&
            phone.compareSafety.current(r)==null && r.searchState.arrival.taobao.defer(e.windowId,
                e.scrollDeltaX,e.scrollDeltaY,e.eventTime,SystemClock.uptimeMillis(),
                input=e.action!=0 || window.touching(),offset=e.fromIndex>0 || e.scrollY>0)) {
            trace(r,"tb_home_scroll recheck window="+e.windowId+" dy="+e.scrollDeltaY)
            return
        }
        if (e.eventType==AccessibilityEvent.TYPE_VIEW_SCROLLED && site==r.current &&
            !(site==Store.TB && r.platformPlan) && e.action==0 && !window.touching() &&
            r.step in setOf(CompareStep.OPEN,CompareStep.SEARCH) &&
            r.searchState.arrival.deferScroll(e.windowId,e.scrollDeltaX,e.scrollDeltaY,e.eventTime,SystemClock.uptimeMillis())) {
            trace(r,"search launch_scroll recheck window="+e.windowId)
            return
        }
        if (e.eventType==AccessibilityEvent.TYPE_VIEW_SCROLLED && e.action==0 && !window.touching() &&
            (r.step==CompareStep.INVENTORY && !r.written && r.replay?.pending.isNullOrEmpty() ||
                r.cartFlow && r.step==CompareStep.RECONCILE && r.replay?.kind=="add") &&
            r.current==site && r.target==site && phone.compareSafety.current(r)==null &&
            r.replay?.cartArrival?.passive(site,e.windowId,e.scrollDeltaX,e.scrollDeltaY,e.eventTime,
                SystemClock.uptimeMillis())==true) {
            trace(r,"cart_refresh recheck window="+e.windowId+" dy="+e.scrollDeltaY)
            return
        }
        if (e.eventType==AccessibilityEvent.TYPE_VIEW_SCROLLED && site==Store.JD && e.action==0 &&
            !window.touching() && r.visit.optionTap!=null && phone.compareSafety.current(r)==null &&
            expected?.let { it.site==site && it.type==AccessibilityEvent.TYPE_VIEW_CLICKED &&
                it.window==e.windowId && SystemClock.elapsedRealtime()<=it.until }==true &&
            phone.compareForegroundWindow(site,e.windowId) &&
            r.visit.optionTap?.reflow(r,e.windowId,e.scrollDeltaX,e.scrollDeltaY,
                e.eventTime,SystemClock.uptimeMillis())==true) {
            trace(r,"sku_layout recheck=true window="+e.windowId+" dy="+e.scrollDeltaY)
            return
        }
        if (e.eventType==AccessibilityEvent.TYPE_VIEW_SCROLLED && e.action==0 && !window.touching() &&
            r.passiveCandidateRefresh(site,e.windowId,e.scrollDeltaX,e.scrollDeltaY,e.eventTime,
                SystemClock.uptimeMillis(),phone.compareSafety.current(r),allowShift=true,
                foreground={ phone.compareForegroundWindow(Store.JD,e.windowId) })) {
            trace(r,"candidate_refresh window="+e.windowId+" dx=0 dy="+e.scrollDeltaY)
            return
        }
        if (e.eventType==AccessibilityEvent.TYPE_VIEW_SCROLLED && r.current==r.target &&
            site==r.current && phone.compareSafety.current(r)==null &&
            r.searchState.stationaryRefresh(r.step,site,e.scrollDeltaX,e.scrollDeltaY,
                e.action!=0 || window.touching()) {
                phone.compareForegroundWindow(r.current,e.windowId) ||
                    r.step==CompareStep.SEARCH && phone.compareStore()==r.current &&
                    r.searchState.departedHomeRefresh(e.windowId,e.eventTime,SystemClock.uptimeMillis())
            }) {
            trace(r,"search_refresh recheck window="+e.windowId+" submitted="+r.searchState.submitted)
            r.changes.signal()
            return
        }
        if (e.eventType==AccessibilityEvent.TYPE_VIEW_SCROLLED && r.current==Store.JD &&
            e.action==0 && !window.touching() && e.scrollDeltaX==0 &&
            r.searchState.refreshDuringEntry(r.step,site,r.source,e.scrollDeltaY) &&
            (site==r.source && phone.compareStore()==r.current || site==r.current && r.step==CompareStep.OPEN &&
                phone.compareForegroundWindow(r.current,e.windowId))) {
            trace(r,"refresh scroll window="+e.windowId+" dy="+e.scrollDeltaY)
            r.changes.signal()
            return
        }
        if (e.eventType==AccessibilityEvent.TYPE_VIEW_SCROLLED && r.current==Store.JD &&
            r.searchState.jdReturn.deferScroll(site,r.step,e.windowId,e.scrollDeltaX,e.scrollDeltaY,
                e.eventTime,SystemClock.uptimeMillis())) {
            trace(r,"jd_return recheck window="+e.windowId+" dy="+e.scrollDeltaY)
            return
        }
        if (e.eventType==AccessibilityEvent.TYPE_VIEW_CLICKED && r.current==Store.JD &&
            r.searchState.assist.deferClick(site,r.step,e.windowId)) {
            trace(r,"search manual_click recheck window="+e.windowId)
            return
        }
        if (e.eventType==AccessibilityEvent.TYPE_VIEW_TEXT_CHANGED && site==r.current &&
            passiveTextRefresh(e.source?.isEditable,e.className?.toString())) {
            trace(r,"passive_text recheck window="+e.windowId+" class="+e.className)
            r.changes.signal()
            return
        }
        val received=SystemClock.uptimeMillis()
        val region = if (expected?.type!=e.eventType) null else e.source?.let { node ->
            val b = Rect().also { node.getBoundsInScreen(it) }
            Box(b.left,b.top,b.right,b.bottom)
        }
        if (expected?.accepts(pkg,e.eventType,SystemClock.elapsedRealtime(),region,e.text.firstOrNull()?.toString().orEmpty(),
                e.windowId,e.eventTime,received,e.scrollDeltaX,e.scrollDeltaY,
                touching=window.touching() || expected?.scroll!=null && e.action!=0 &&
                    r.visit.picker!=null) == true) {
            expected?.takeIf { it.scroll!=null && SystemClock.elapsedRealtime()>it.until }?.let {
                trace(r,"scroll tail window="+e.windowId+" dy="+e.scrollDeltaY+" callbackMs="+(received-e.eventTime))
            }
            // A tab and its accessibility wrapper may both acknowledge the HOME
            // tap. Accept one repeat on the same bound area, never renew expiry.
            if (expected?.home==true && !homeAcknowledged && !r.searchState.entrySent)
                homeAcknowledged=true
            else if (e.eventType != AccessibilityEvent.TYPE_VIEW_SCROLLED) expected=null
            return
        }
        if (r.cartFlow && r.step in setOf(CompareStep.INVENTORY,CompareStep.RECONCILE) &&
            e.eventType==AccessibilityEvent.TYPE_VIEW_CLICKED && expected?.type==e.eventType &&
            site==r.current && !window.touching() && phone.compareSafety.current(r)==null &&
            expected?.cart?.deferDetached(site,e.windowId,region,e.eventTime,received)==true) {
            expected=null
            trace(r,"cart_callback detached=true wait_for_arrival=true")
            return
        }
        if (site == r.source && e.eventType == AccessibilityEvent.TYPE_VIEW_CLICKED && !r.clock.onTarget &&
            r.step == CompareStep.READ) {
            needsRestart = true
            memory = emptyList()
            memoryQty = 0
        }
        if (e.eventType==AccessibilityEvent.TYPE_VIEW_SCROLLED &&
            r.invalidateOnScroll(site,e.windowId,e.action!=0 || window.touching(),e.scrollDeltaX,e.scrollDeltaY)) {
            trace(r,"observe_scroll recheck window="+e.windowId+" dy="+e.scrollDeltaY)
            return
        }
        if (e.eventType==AccessibilityEvent.TYPE_VIEW_SCROLLED && r.step==CompareStep.NEXT && r.visit.detailSent)
            trace(r,"candidate_refresh refused window="+e.windowId+" touching="+window.touching()+
                " action="+e.action+" callbackMs="+(received-e.eventTime)+" panel="+r.visit.hasPanel)
        val system=pkg=="android" || pkg=="com.android.systemui"
        trace(r,"interrupt type=${e.eventType} current=${site==r.current} expected=${expected?.type} regionMatch=${region!=null && region==expected?.box} dy=${e.scrollDeltaY} window=${e.windowId} expectedWindow=${expected?.window} dx=${e.scrollDeltaX} system=$system lateMs=${expected?.let { SystemClock.elapsedRealtime()-it.until }}")
        hold(when {
            e.eventType!=AccessibilityEvent.TYPE_VIEW_SCROLLED -> "检测到点击或输入，已暂停"
            r.step==CompareStep.SEARCH && r.current==Store.TB && !r.searchState.entrySent &&
                r.searchState.requireHome -> "淘宝首页搜索入口还没稳定，未点击。请等页面稳定后继续"
            r.step==CompareStep.NEXT && r.visit.detailSent -> "商品页还在变化，已暂停核对。请停留在该商品后继续"
            else -> "页面发生滚动，请确认位置后继续"
        })
    }

    fun taskChanged(status: JSONObject) {
        gate = CompareGate.read(status)
        if (busy) yieldToChat()
    }
    fun yieldToChat() {
        if (active?.pause?.isEmpty()==true) hold(if (gate.state=="waiting") "服务连接中断，已暂停" else "对话选购正在使用手机，已暂停比价")
        window.hide()
    }

    private fun invalidate() {
        generation++
        jdOverlay=null
        heartbeat?.cancel()
        heartbeat=null
        waiting=""
        job?.cancel()
        job = null
        expected = null
        jdOverlay=null
        active?.visit?.cancelLanding()
        active?.searchState?.arrival?.cancel()
        active?.searchState?.jdReturn?.cancel()
        active?.searchState?.assist?.cancel()
        hidden = false
    }

    fun disconnect() {
        active?.let { r ->
            r.interrupted=true
            r.pause="屏幕辅助已断开，恢复后请核对原选择"
            r.event("interrupt",r.pause)
            CompareHistory.save(service,r)
        }
        invalidate()
        observe?.cancel()
        window.hide()
        scope.cancel()
        if (phone.comparison === this) phone.comparison = null
    }

    private val snapshots by lazy { CompareSnapshots(File(service.filesDir,"compare-runs"),BuildConfig.DEBUG) }
    private var shotReason=""

    /** Keep the pictures behind a pause or stop (debug builds only, local files). */
    private fun failureShot(r:CompareRun, reason:String, note:String) {
        if (!BuildConfig.DEBUG) return
        val code=reason
        scope.launch {
            val screen=runCatching { phone.failureScreen() }.getOrNull()
            val dir=withContext(Dispatchers.IO) {
                runCatching { snapshots.dump(r.id,code,note,screen).also { snapshots.prune() } }.getOrNull()
            }
            if (dir!=null) trace(r,"snapshot reason=$code dir=$dir screen="+(screen!=null))
        }
    }

    private fun trace(r: CompareRun, detail: String) {
        val line = JSONObject().put("ts",System.currentTimeMillis()).put("task",r.id).put("epoch",r.revision)
            .put("step",r.step.name).put("site",r.current.code).put("candidate",r.index+1).put("event",detail.take(180))
        runCatching {
            val dir = File(service.filesDir,"compare-runs")
            dir.mkdirs()
            File(dir,r.id+".jsonl").appendText(line.toString()+"\n")
        }
    }

    private fun notice(message: String) {
        prefs.edit().putString("notice",message).apply()
    }
    private fun allowed() = enabled && Settings.canDrawOverlays(service) && !busy && phone.compareReady()
    private fun overdue(r:CompareRun):CompareInterruption? {
        if (!r.accepted || r.pause.isNotEmpty() || lastContact<=0L) return null
        return liveness.check(SystemClock.uptimeMillis(),SystemClock.elapsedRealtime()-lastContact)
    }

    private fun expired(r:CompareRun,failure:CompareInterruption) {
        trace(r,"interrupted reason="+failure.causeCode+" ms="+failure.elapsed)
        val duringLaunch=r.searchState.launchSent && !r.searchState.entrySent &&
            r.step in setOf(CompareStep.OPEN,CompareStep.SEARCH)
        if (duringLaunch) trace(r,"launch interrupted site="+r.target.code+" step="+r.step)
        interrupt(r,if (duringLaunch && failure.causeCode=="main_delayed")
            "切换到${r.target.title}时比价长时间未响应，已暂停。请回到比价界面核对进度" else failure.hint)
    }

    fun tick() {
        val now=SystemClock.elapsedRealtime()
        val late=active?.let { overdue(it) }
        liveness.tick(SystemClock.uptimeMillis())
        if (late!=null) {
            active?.let { expired(it,late) }
            return
        }
        if (controller.url!=null && now>=nextSync && syncing?.isActive!=true &&
            (CompareHistory.stopRequest(service)!=null || !checked || active?.interrupted==true || needsRefresh))
            sync()
        val r = active
        if (!enabled || busy || !Settings.canDrawOverlays(service)) {
            if (r!=null && r.pause.isEmpty())
                hold(if (!enabled || !Settings.canDrawOverlays(service)) "悬浮球已关闭，重新开启后可继续" else "连接或任务状态变化，已暂停")
            if (r?.clock?.expiredPause()==true) finish("暂停已超过 5 分钟")
            if (enabled && !Settings.canDrawOverlays(service)) {
                prefs.edit().putBoolean("enabled",false).putString("notice","请重新允许上层显示").apply()
            }
            memory = emptyList()
            memoryQty = 0
            window.hide()
            return
        }
        if (r != null) {
            if (r.pause.isEmpty() && !phone.compareReady()) hold("解锁后点继续")
            if (r.clock.expiredPause()) finish("暂停已超过 5 分钟")
            else if (r.pause.isEmpty() && r.clock.remaining <= 0) timeout(r)
        }
        if (!phone.compareReady()) window.hide()
        else if (SystemClock.elapsedRealtime()-lastTick > 900) {
            lastTick = SystemClock.elapsedRealtime()
            render()
        }
    }

    private fun target(site:Store):Store? {
        fun installed(s:Store)=service.packageManager.getLaunchIntentForPackage(s.pkg)!=null
        return preferred?.takeIf { site==Store.JD && it!=Store.JD && installed(it) } ?: site.other(::installed)
    }

    private fun blocked(site: Store) = prefs.getString("blocked_"+site.code,"") == LocalDate.now().toString()
    private fun blockToday(site:Store) {
        prefs.edit().putString("blocked_"+site.code,LocalDate.now().toString()).apply()
    }
    private fun start(cart: Boolean) {
        if (active != null || !allowed()) return
        val site = phone.compareStore()
        if (site == null) { tip = if (cart) "请先打开淘宝（含天猫）或京东的购物车" else "请先打开商品详情"; return }
        val other = target(site)
        if (!checked || CompareHistory.stopRequest(service)!=null || needsRefresh) {
            tip="正在确认上次比价状态，请稍后点开始"
            sync()
            return
        }
        if (repeatFrom?.optString("source")?.let { it!=site.code }==true) {
            tip="请先回到原平台的购物车"
            return
        }
        if (other == null) {
            tip = if (site == Store.JD) "未检测到淘宝或天猫" else "未检测到京东"
            return
        }
        if (refusePlatform(phone.compareSafety.current(site) ?: phone.compareSafety.current(other))) return
        if (blocked(site) || blocked(other)) { tip = "平台今天已限制访问，请明天再试"; return }
        if (controller.url == null) { tip = "请先在 DP 连接服务"; return }
        invalidate()
        observe?.cancel()
        val same = memorySite == site && memoryWindow == phone.rootInActiveWindow?.windowId
        val run = CompareRun(site,other,CompareClock(SystemClock::elapsedRealtime),
            if (!cart && same) memory else emptyList(), if (!cart && same) memoryQty else 0, cart)
        if (cart) {
            val previous = prefs.getString("pending","").orEmpty()
            if (previous.isNotBlank() && previous != reviewed) {
                tip = "请先核对上次操作"
                return
            }
            run.replay = CartReplay.start(journal,reviewed)
            run.previousId=repeatFrom?.optString("id").orEmpty()
            run.resumeSelection=repeatFrom?.takeIf { it.optInt("qty")>0 && it.optJSONArray("specs")?.length()!=0 }
            reviewed = ""
        }
        setup = false
        minimized = false
        preferred=null
        repeatFrom=null
        active = run
        last = null
        tip = ""
        expanded = false
        needsRestart = false
        trace(run,if (cart) "start cartReplay add=${run.replay?.add} check=${run.replay?.check}" else "start detail")
        drive(run)
    }

    private fun sync() {
        if (syncing?.isActive==true) return
        nextSync=SystemClock.elapsedRealtime()+4500
        syncing=scope.launch {
            val before=active
            val stop=CompareHistory.stopRequest(service)
            if (stop!=null) {
                val reply=call("compare_control",stop)
                if (reply?.optBoolean("ok")==true && reply.optString("task")==stop.optString("task")) {
                    CompareHistory.acknowledge(service,stop.getString("task"))
                    if (stop.optBoolean("review")) last?.takeIf { it.id==stop.optString("task") }?.let(::reviewFinished)
                }
            }
            if (before!=null && !before.interrupted || before!==active) return@launch
            val status=call("compare_status",JSONObject().put("protocol",2)) ?: return@launch
            if (!status.optBoolean("ok") || status.optInt("protocol")!=2 || active!==before) return@launch
            val remote=status.optString("task")
            if (stop!=null) {
                if (remote==stop.optString("task")) {
                    CompareHistory.alignStop(service,remote,status.optInt("revision")+1)
                    return@launch
                }
                CompareHistory.acknowledge(service,stop.getString("task"))
            }
            if (CompareHistory.stopRequest(service)!=null) return@launch
            checked=true
            needsRefresh=false
            val pending=status.optJSONObject("pending")
            if (pending!=null && comparisonId.matches(pending.optString("operation"))) {
                storeOf(pending.optString("target"))?.let { journal.store(pending.getString("operation"),it,pending.optString("kind")) }
            }
            if (before!=null && before.id!=remote) {
                before.event("interrupt","上次比价已失效，保留已核金额")
                CompareHistory.finish(service,before.record(if (before.first==null && before.second==null) "failed" else "partial",
                    "上次比价已失效，请按原规格重新比价"),null)
                active=null
            }
            if (remote.isNotEmpty()) {
                val restored=restoreComparison(CompareHistory.current(service),status,CompareClock(SystemClock::elapsedRealtime)) ?: return@launch
                if (before!=null && before.id==remote) {
                    before.revision=restored.revision
                    before.calls=maxOf(before.calls,restored.calls)
                    if (!before.written && !before.dispatchedVisitPending() && restored.dispatchedVisitPending()) {
                        before.visit.block()
                        before.pause=restored.pause
                        CompareHistory.save(service,before)
                    }
                    if (!before.written && restored.written) {
                        before.written=true
                        before.pause=restored.pause
                        CompareHistory.save(service,before)
                    }
                } else {
                    active=restored
                    last=null
                    setup=false
                    minimized=false
                    expanded=true
                    CompareHistory.save(service,restored)
                }
            }
            render()
        }
    }

    private suspend fun call(fn:String,payload:JSONObject):JSONObject? = withContext(Dispatchers.IO) {
        try { controller.server.call(fn,payload,timeoutMs=4000) }
        catch (e: CancellationException) { throw e }
        catch (_: Exception) { null }
    }

    private fun pulse(r:CompareRun) {
        lastContact=SystemClock.elapsedRealtime()
        heartbeat?.cancel()
        heartbeat=scope.launch {
            while (r===active && r.pause.isEmpty()) {
                delay(5000)
                val revision=r.revision
                val reply=call("compare_control",r.token().put("action","heartbeat").put("checkpoint",r.checkpoint()))
                if (r!==active || r.revision!=revision || r.pause.isNotEmpty()) continue
                val failure=overdue(r)
                if (failure!=null) { expired(r,failure); return@launch }
                if (reply?.optBoolean("ok")==true && reply.optString("task")==r.id &&
                    reply.optBoolean("authorizationValid") && reply.optInt("revision")==revision) {
                    lastContact=SystemClock.elapsedRealtime()
                    r.clock.align(reply)
                    r.calls=maxOf(r.calls,reply.optInt("calls"))
                } else if (reply!=null || SystemClock.elapsedRealtime()-lastContact>=10000L) {
                    trace(r,"interrupted reason="+if (reply==null) "heartbeat_unanswered" else "heartbeat_rejected")
                    interrupt(r,if (reply==null) "比价服务未响应，已暂停，请核对后继续" else "比价状态已变化，请核对后继续")
                    return@launch
                }
            }
        }
    }

    private fun interrupt(r:CompareRun,note:String) {
        if (r!==active) return
        invalidate()
        if (!r.accepted) {
            active=null
            tip=note
            needsRefresh=true
        } else {
            r.interrupted=true
            r.cartRead.clear()
            r.clock.pause()
            r.pause=note
            r.event("interrupt",note)
            failureShot(r,"interrupt",note)
            CompareHistory.save(service,r)
        }
        expanded=true
        nextSync=0
        render()
    }

    private fun cancelRemote(r: CompareRun,action: String) {
        val data = r.token().put("action",action).put("checkpoint",r.checkpoint())
        pauseCall=scope.launch {
            val reply=call("compare_control",data)
            if (r===active && r.pause.isNotEmpty() && reply?.optBoolean("ok")!=true)
                interrupt(r,"暂停已生效，服务连接恢复后请核对原选择")
        }
    }
    // The first result has already been rendered and the shopping lease released.
    // Never block sync, rewrite another task or recreate a deleted history row.
    private fun reviewFinished(r:CompareRun) {
        val payload=r.reviewRequest(false) ?: return
        scope.launch {
            val reply=withContext(Dispatchers.IO) {
                runCatching { controller.server.call("compare_control",payload,timeoutMs=9000) }.getOrNull()
            }
            if (reply==null || !CompareHistory.applyReview(service,r,reply)) {
                trace(r,"review unavailable")
                return@launch
            }
            trace(r,"review verdict="+r.secondOpinion?.name)
            if (last===r && active==null) {
                saveResult(r,finishNote)
                render()
            }
        }
    }

    private fun finish(note: String, stopped:Boolean=false) {
        val r = active ?: return
        invalidate()
        active = null
        r.revision++
        trace(r,"end "+note)
        if (!r.accepted) {
            expanded=true
            minimized=false
            tip=note
            notice(note)
            needsRefresh=true
            nextSync=0
            render()
            return
        }
        r.event("end",note)
        val stop=r.token().put("action","stop")
        if (r.reviewRequest(stopped)!=null) stop.put("review",true)
        CompareHistory.finish(service,r.record(r.finalState(stopped),note),stop)
        nextSync=0
        sync()
        r.cartRead.clear()
        r.cards.clear()
        r.cartRow = null
        r.reference = ""
        minimized=false
        finishNote = note
        lastStopped = stopped
        last = r
        expanded = true
        memory = emptyList()
        memoryQty = 0
        if (r.first!=null || r.second!=null) saveResult(r,note)
        render()
    }

    private fun saveResult(r:CompareRun,note:String) {
        val now=System.currentTimeMillis()
        prefs.edit().putString("last",r.result(note,now)).putLong("saved",now).apply()
    }

    /** shot=false for a pause the user asked for; those are not failures. */
    private fun hold(note: String, shot:Boolean=true) {
        val reason=shotReason.ifEmpty { "pause" }
        shotReason=""
        val r = active ?: return
        if (r.pause.isNotEmpty()) return
        if (!r.accepted) { interrupt(r,note); return }
        invalidate()
        r.revision++
        r.replay?.proof = null
        r.replay?.pickerWindow = null
        r.clock.pause()
        // The heartbeat was cancelled by invalidate(). A ticker can run before
        // drive() joins the pause RPC. Do not charge paused time to its lease.
        lastContact=0
        r.pause = note
        trace(r,if (r.step==CompareStep.CONFIRM_SOURCE) "await_source_confirmation" else "pause "+note)
        r.event("pause",note)
        if (shot && r.step!=CompareStep.CONFIRM_SOURCE) failureShot(r,reason,note)
        CompareHistory.save(service,r)
        minimized=false
        cancelRemote(r,"pause")
        expanded = true
        render()
    }
    private fun timeout(r: CompareRun) {
        if (r.replay==null && !r.clock.onTarget && r.selection != null && !needsRestart) {
            invalidate()
            r.firstNote = "原店核价超时"
            r.replay?.priceVerified=false
            r.step = CompareStep.OPEN
            r.clock.switch()
            r.revision++
            drive(r,"target")
        } else {
            failureShot(r,"timeout","时间到了")
            finish("时间到了，保留已核结果")
        }
    }

    private fun drive(r: CompareRun, control: String? = null) {
        jdOverlay=null
        r.visit.uptime=SystemClock::uptimeMillis
        val owner = ++generation
        liveness.tick(SystemClock.uptimeMillis())
        if (control!=null) trace(r,"drive control=$control")
        fun guard() {
            if (generation != owner || r !== active || r.pause.isNotEmpty()) throw CancellationException()
            if (!allowed()) throw CompareHold("已暂停，请确认权限和当前页面")
            phone.compareSafety.current(r)?.let { throw CompareHold(it.hint,it.code) }
            overdue(r)?.let { throw it }
            if (r.clock.remaining <= 0) throw CompareExit("时间到了")
        }
        val ui = CompareTools(phone,::guard,{ on ->
            if (owner==generation) { hidden = on; if (on) window.hide() else render() }
        },{
            homeAcknowledged=false
            expected = it
            if (r.step==CompareStep.OPEN && r.searchState.requireHome && it.type==AccessibilityEvent.TYPE_WINDOW_STATE_CHANGED) {
                val now=SystemClock.uptimeMillis()
                r.searchState.arrival.begin(now)
                if (r.target==Store.TB && r.platformPlan) r.searchState.arrival.taobao.begin(now)
            }
        },::blockToday,{ trace(r,it) },r.changes,observedSearch=true,cartFlow=r.cartRead,overlay=window,
            activePicker={ r.visit.picker?.window.takeIf { r.panelScan } },homeRefresh=r.searchState.arrival.taobao,cartArrival=r.replay?.cartArrival,
            awaitLaunchWindow=window::awaitLaunchWindow,launchSent={ r.searchState.dispatched=it },
            query={r.activeQuery},awaitRelease=window::awaitRelease,waiting={ message ->
            if (owner==generation) {
                waiting=message
                if (message.isNotEmpty()) r.event("waiting",message)
                render()
            }
        })
        suspend fun request(fn: String, data: JSONObject): JSONObject {
            guard()
            val transition=fn=="compare_control" && data.optString("action") in setOf("skip","target")
            if (transition) heartbeat?.cancel()
            val navigating=fn=="compare_vision" && data.optString("stage")=="navigation"
            val planning=fn=="compare_vision" && data.optString("stage") in setOf("platform","popup")
            val timeout = minOf(r.clock.remaining,when {
                navigating -> 7000L
                planning -> 8000L
                fn=="compare_vision" -> 29000L
                else -> 9000L
            })
            val answer = withContext(Dispatchers.IO) {
                controller.server.call(fn,data,timeoutMs=timeout.coerceAtLeast(1))
            }
            if (fn=="compare_vision") snapshots.sent(r.id,data.optString("stage"),answer.optString("requestId"),data.optJSONArray("crops"))
            if (fn=="compare_vision" && BuildConfig.DEBUG) runCatching {
                val reply=answer.optJSONObject("result")?.let { value ->
                    val diagnostic=answer.optJSONObject("pickerTrace")
                    if (diagnostic==null) value else JSONObject(value.toString()).put("pickerTrace",diagnostic)
                } ?: JSONObject(answer.toString()).apply { remove("crops") }
                withContext(Dispatchers.IO) { snapshots.record(r.id,data.optString("stage"),data.optJSONObject("context"),reply,ui.lastSeen) }
            }
            guard()
            if (answer.has("calls")) r.calls = maxOf(r.calls,answer.getInt("calls"))
            // A rejected platform plan may carry an authenticated, counted
            // receipt. Let the planner re-observe once after the same checks as success.
            val planError=if (planning) answer.platformIssue() else null
            val rankError=fn=="compare_vision" && data.optString("stage")=="rank" &&
                r.cartVision && r.toolPlan && answer.rankFailure()
            if (rankError) {
                val field=answer.optString("field").takeIf { it.matches(Regex("[a-zA-Z]{1,32}")) } ?: "structure"
                trace(r,"rank request="+answer.optString("requestId").take(40)+" field=$field retry="+answer.optBoolean("retryRank"))
            }
            if (!answer.optBoolean("ok") && planError==null && !rankError) {
                if (answer.optString("error")=="pending" && answer.optString("operation").matches(Regex("[0-9a-f]{32}"))) {
                    val site = Store.entries.firstOrNull { it.code==answer.optString("target") } ?: r.target
                    journal.store(answer.getString("operation"),site,"unknown")
                }
                trace(r,"request "+answer.optString("requestId")+" "+answer.optString("error")+" "+answer.optString("issue")+
                    if (answer.has("field")) " field="+answer.optString("field") else "")
                if (r.accepted && answer.optString("error") in setOf("stale","busy","paused")) {
                    interrupt(r,if (answer.optString("error")=="busy") rejectionMessage(answer) else "上次连接已断开，核对原选择后继续")
                    throw CancellationException()
                }
                if (planning && data.optString("stage")=="popup" && answer.optString("error")=="model")
                    throw CompareHold("未能判断"+r.target.title+"弹窗，请核对后继续","popup_unavailable")
                if (planning && answer.optString("error")=="model")
                    throw CompareHold("没能确认搜索下一步，请核对当前页面后继续","plan_unavailable")
                if (navigating && answer.optString("error")=="model")
                    throw CompareHold("没能确认全站搜索入口，请核对首页后继续","navigation_unavailable")
                throw CompareExit(when(answer.optString("error")) {
                    "busy","limit" -> rejectionMessage(answer)
                    "pending" -> "上次操作待确认，请先核对目标购物车"
                    "scope" -> "当前选择或授权已变化，已停止操作"
                    "model" -> if (r.checkRankOcclusion && answer.optString("issue")=="occluded") "京东商品仍被遮挡，未打开商品，请清除遮挡后重新比价"
                    else if (r.step==CompareStep.CART_SOURCE && answer.optString("issue") in setOf("schema","invalid_json","action"))
                        "商品识别结果格式有误，请重新识别"
                    else if (r.step==CompareStep.CART_SOURCE && answer.optString("issue")=="incomplete_or_qty")
                        "商品信息不完整或件数不一致，请核对购物车"
                    else if (r.step==CompareStep.CART_SOURCE && answer.optString("issue")=="provider")
                        "商品识别服务未能返回结果，请稍后重试"
                    else if (answer.optString("issue")=="insufficient_identity")
                        "商品名和已选规格不足以生成搜索词，请核对原商品"
                    else if (r.cartMode && r.step in setOf(CompareStep.CART_SOURCE,CompareStep.CART_TARGET)) "未能确认"+r.current.title+"购物车的已选规格，未用默认款替代" else "未能确认商品或选项，已停止"
                    "budget" -> "已达到本轮时间或识别次数上限"
                    "stale" -> "本轮已失效，请重新比价"
                    else -> "当前版本暂不支持悬浮比价"
                })
            }
            if (answer.optInt("protocol")!=2 || answer.optString("task")!=r.id ||
                answer.optInt("revision")!=r.revision) throw CompareExit("任务版本已变，已停止")
            if (planError!=null) trace(r,"platform plan request="+answer.optString("requestId").take(40)+" error="+planError.name)
            lastContact=SystemClock.elapsedRealtime()
            r.clock.align(answer)
            if (transition) pulse(r)
            if (fn=="start_compare") {
                r.accepted=true
                prefs.edit().remove("notice").apply()
                pulse(r)
            }
            return answer
        }
        ui.coverJudge={ q ->
            if (!r.coverPlan || r.current!=r.target) null else try {
                val answer=request("compare_vision",r.token().put("stage","cover").put("cartVision",1)
                    .put("context",q.context()).put("crops",org.json.JSONArray(listOf(CompareImages.encoded(q.photo)))))
                r.calls=maxOf(r.calls,answer.optInt("calls"))
                trace(r,"model cover "+answer.optString("requestId")+" calls="+r.calls)
                answer.optJSONObject("result")?.optString("action")?.takeIf { it in q.choices }
            } catch (e:CompareExit) {
                trace(r,"model cover unavailable")
                null
            }
        }
        job = scope.launch {
            try {
                if (control != null) {
                    pauseCall?.join()
                    lastContact=0
                    val payload=r.token().put("action",control)
                    if (control=="target") payload.put("checkpoint",r.checkpoint())
                    val allowAdd=control=="resume" && r.allowAddRequested
                    r.allowAddRequested=false
                    if (allowAdd) payload.put("allowAdd",true).put("checkpoint",r.checkpoint())
                    if (control=="recover") payload.put("add","off").put("check",false)
                    val reply=request("compare_control",payload)
                    if (control=="recover") r.capabilities(reply)
                    if (control=="resume") r.alignPlatformTurns(reply)
                    if (allowAdd && reply.optInt("addAllowed")==1 && r.canReallowAdd) {
                        r.replay?.reauthorize()
                        trace(r,"allow_add granted")
                        r.event("resume","已按你的确认重新允许自动加购")
                    }
                    if (control=="reselect") r.observations.clear()
                    if (control !in setOf("skip","target")) pulse(r)
                }
                val done = MainComparisonAgent(r,ui,::request,{ text ->
                    guard()
                    r.status = text
                    r.event("progress",text)
                    trace(r,"progress")
                    CompareHistory.save(service,r)
                    render()
                },{ detail ->
                    trace(r,detail)
                    when {
                        detail.startsWith("candidate_dispatch ") && r.replay?.pickerPending==true ->
                            CompareHistory.save(service,r)
                        detail=="accepted" -> r.event("start",r.source.title+" → "+r.target.title)
                        detail.startsWith("quote ") -> r.event("price",r.current.title+"已核价",detail.split(" ").getOrNull(2)
                            ?.toLongOrNull()?.let { "¥"+CompareResult.money(it) }.orEmpty())
                        detail.startsWith("sku_opened ") -> r.event("action","已打开规格窗")
                        detail.startsWith("sku_pick ") -> r.event("action","已点选规格，正在复核")
                        detail.startsWith("sent ") -> r.event("action",if (detail.startsWith("sent add")) "已发出加购，等待核对" else "已发出勾选，等待核对")
                        detail.startsWith("add_confirmed ") -> r.event("action","已在购物车找到加购商品")
                        detail.startsWith("receipt ") -> r.event("receipt","已收到购物车操作回执",r.replay?.status().orEmpty())
                    }
                    if (detail.startsWith("model ")) {
                        val stage=when (detail.split(" ").getOrNull(1)) {
                            "selection" -> "读取已选规格"
                            "rank" -> "对照候选商品"
                            "sku_entry" -> "核对商品与规格入口"
                            "sku_view" -> "查看规格窗和库存"
                            "page_identity" -> "核对京东搜索卡和当前商品"
                            "panel" -> "核对候选规格"
                            "preadd" -> "加购前复核"
                            else -> "核对目标购物车"
                        }
                        r.event("model",stage,"本单已识别 "+r.calls+" 次")
                    }
                    if (detail.startsWith("candidate_dispatch ") || detail=="accepted" || detail=="source total" || detail.startsWith("dispatch ") ||
                        detail.startsWith("receipt ") || detail.startsWith("saved source")) CompareHistory.save(service,r)
                }).execute()
                if (owner==generation) finish(done)
            } catch (e: TimeoutCancellationException) {
                if (owner == generation) hold("这一步等待超时，请确认当前页面再继续")
            } catch (e: CancellationException) { throw e }
            catch (e: Exception) {
                if (owner != generation) return@launch
                trace(r,"exception "+e.javaClass.simpleName)
                when {
                    e is CompareInterruption -> expired(r,e)
                    r.clock.remaining<=0 -> timeout(r)
                    e is CompareHold -> {
                        if (e.observation.isNotEmpty()) trace(r,"hold "+e.observation)
                        r.holdCode=e.observation.substringBefore(' ')
                        shotReason=e.observation.substringBefore(' ').ifEmpty { "hold" }
                        if (r.candidate!=null && r.step in setOf(CompareStep.NEXT,CompareStep.PANEL) &&
                            (e.hint.contains("登录") || e.hint.contains("验证")))
                            if (e.hint.contains("验证") && !e.hint.contains("登录")) r.visit.blockForCheck() else r.visit.block()
                        if (e.restart) r.cartRead.clear()
                        if (r.step == CompareStep.READ && e.hint.contains("变化") ||
                            r.step == CompareStep.CART_SOURCE_TOTAL && e.restart) needsRestart = true
                        if (r.step == CompareStep.CART_TARGET_TOTAL) {
                            r.step = CompareStep.CART_TARGET
                            r.cartRow = null
                            r.panel = null
                        }
                        hold(e.hint)
                    }
                    e is CompareExit -> {
                        failureShot(r,"exit",e.hint)
                        finish(e.hint)
                    }
                    e is java.io.IOException -> {
                        val failure=overdue(r)
                        if (failure!=null && failure.causeCode=="main_delayed") expired(r,failure)
                        else {
                            trace(r,"interrupted reason=io_error type="+e.javaClass.simpleName)
                            interrupt(r,"连接或读写失败，保留已核结果，请检查连接后继续")
                        }
                    }
                    else -> {
                        failureShot(r,"error_"+e.javaClass.simpleName,e.javaClass.simpleName)
                        finish("暂时读不到这一页，请检查"+r.current.title+"当前页面")
                    }
                }
            }
        }
    }

    fun pauseFromNotification():Boolean {
        if (active==null || busy) return false
        hold("通知栏已暂停比价",shot=false)
        return true
    }
    fun onDpHome() {
        if (active?.pause?.isEmpty()==true) hold("已回到 DP，继续时请先回到购物平台",shot=false)
    }
    fun control(command:String,id:String):Boolean {
        val r=active?.takeIf { it.id==id } ?: return false
        if (command=="resume") {
            if (!allowed() || refusePlatform(phone.compareSafety.current(r))) return false
            if (r.pause.isEmpty()) return true
            if (r.interrupted && r.written) {
                openPaused(r.target)
                return true
            }
            if (r.interrupted && r.dispatchedVisitPending()) {
                toast("上次打开候选后中断，请结束本次比价，避免重复点击")
                return false
            }
            val site=if (r.interrupted) r.source else r.current
            if (phone.compareStore()!=site) {
                openPaused(site)
                return true
            }
        }
        if (command !in setOf("pause","stop","resume")) return false
        action(command)
        return true
    }
    private fun openPaused(store:Store) {
        if (refusePlatform(phone.compareSafety.current(store))) return
        val intent=service.packageManager.getLaunchIntentForPackage(store.pkg)
        if (intent==null) { toast("未检测到"+store.title); return }
        expanded=true
        minimized=false
        runCatching { service.startActivity(intent.addFlags(android.content.Intent.FLAG_ACTIVITY_NEW_TASK)) }
            .onFailure { toast("请打开"+store.title+"后点浮窗继续") }
        render()
    }
    private fun toast(message:String) = android.widget.Toast.makeText(service,message,android.widget.Toast.LENGTH_SHORT).show()

    fun forget(id:String) {
        if (last?.id==id) last=null
        if (repeatFrom?.optString("id")==id) { repeatFrom=null; setup=false }
        render()
    }
    fun openPlatform(code:String,record:JSONObject?=null) {
        val requested=storeOf(code) ?: return
        if (active!=null || !allowed()) { toast("请先确认悬浮球已就绪，且没有未完成的比价"); return }
        fun installed(site:Store) = service.packageManager.getLaunchIntentForPackage(site.pkg)!=null
        val site=if (record==null) requested.entry(::installed) else requested.takeIf(::installed)
        if (site==null) {
            toast("未检测到"+if (requested==Store.TM) "天猫客户端" else requested.title)
            return
        }
        last=null
        setup=false
        reviewed=""
        tip=""
        repeatFrom=record
        preferred=record?.let { storeOf(it.optString("target")) }
        expanded=false
        minimized=false
        visit(site)
    }

    private fun recover(r:CompareRun) {
        if (r.written) { openPaused(r.target); return }
        if (r.dispatchedVisitPending()) {
            toast("上次打开候选后中断，请结束本次比价，避免重复点击")
            return
        }
        if (phone.compareStore()!=r.source) { openPaused(r.source); return }
        if (pauseCall?.isActive==true || syncing?.isActive==true) { toast("正在核对任务状态，请稍后点继续"); return }
        invalidate()
        val owner=generation
        job=scope.launch {
            val status=call("compare_status",JSONObject().put("protocol",2))
            if (active!==r || generation!=owner) return@launch
            if (status==null || !status.optBoolean("ok") || status.optString("task")!=r.id || !status.optBoolean("canRecover")) {
                r.pause=when {
                    status==null -> "还没连上服务，连接后请重试"
                    status.optBoolean("written") -> "上次可能已操作购物车，请核对后结束"
                    status.optLong("leaseMs")>0 -> "正在确认旧连接已断开，${(status.optLong("leaseMs")+999)/1000} 秒后可继续"
                    else -> "上次任务不能继续，请结束后重新比价"
                }
                if (status?.optBoolean("written")==true) r.written=true
                CompareHistory.save(service,r)
                nextSync=0
                render()
                return@launch
            }
            val fresh=restoreComparison(CompareHistory.current(service),status,CompareClock(SystemClock::elapsedRealtime)) ?: return@launch
            if (fresh.written || fresh.dispatchedVisitPending()) {
                active=fresh
                CompareHistory.save(service,fresh)
                render()
                return@launch
            }
            fresh.revision=status.getInt("revision")+1
            fresh.interrupted=false
            fresh.pause=""
            fresh.clock.resume()
            fresh.step=if (fresh.cartMode) CompareStep.CART_SOURCE else CompareStep.READ
            if (fresh.cartMode) {
                fresh.reselected=true
                fresh.replay=CartReplay("off",false,journal)
            }
            fresh.event("resume","回到原平台重新核对，自动加购和勾选均已关闭")
            fresh.status="正在核对原选择"
            active=fresh
            needsRestart=false
            expanded=false
            CompareHistory.save(service,fresh)
            drive(fresh,"recover")
        }
    }

    private var probe:Job?=null
    private var entryArmed=false
    private fun entryIdle()=allowed() && active==null && !setup && !blocked(Store.JD) &&
        prefs.getString("pending","").isNullOrEmpty() && job?.isActive!=true

    private fun testJdEntry() {
        if (probe?.isActive==true || !entryIdle() || phone.compareStore()!=Store.JD ||
            refusePlatform(phone.compareSafety.current(Store.JD)) || !JdEntryProbe.consume(service)) return
        val owner=generation
        val id=java.util.UUID.randomUUID().toString().take(10)
        fun log(line:String) { android.util.Log.i("DPJdEntry","$id $line") }
        var dispatched=false
        fun guard() {
            if (!entryIdle() || owner!=generation || !dispatched && (!entryArmed || phone.compareStore()!=Store.JD))
                throw CompareHold("已停止验证","interrupted")
            phone.compareSafety.check(Store.JD)
        }
        probe=scope.launch {
            hidden=true
            entryArmed=true
            window.hide()
            log("begin version="+BuildConfig.VERSION_NAME)
            try {
                val ui=CompareTools(phone,::guard,{},{},::blockToday,::log,
                    observedSearch=true,awaitRelease=window::awaitRelease)
                withTimeout(10_000) {
                    delay(250)
                    JdEntryProbe.run(ui,{ dispatched=true; entryArmed=false },::log)
                }
            } catch (_:TimeoutCancellationException) { log("stop timeout") }
            catch (e:CancellationException) { throw e }
            catch (e:CompareHold) { log("stop hold="+e.observation) }
            catch (e:Exception) { log("stop error="+e.javaClass.simpleName) }
            finally {
                entryArmed=false
                hidden=false
                render()
            }
        }
    }

    private fun measureScreens() {
        if (!CompareProbe.enabled(service) || !allowed() || active!=null || probe?.isActive==true) return
        val site=phone.compareStore() ?: run { tip="请先打开购物页面"; return }
        if (refusePlatform(phone.compareSafety.current(site))) return
        probe=scope.launch {
            hidden=true
            window.hide()
            try {
                delay(250)
                val id=withTimeout(CompareProbe.timeout(service)) {
                    CompareProbe.run(phone,site) {
                        if (!allowed() || active!=null || !CompareProbe.enabled(service)) throw CompareHold("已停止对比")
                        phone.compareSafety.check(site)
                    }
                }
                tip="只读对比完成 · "+id
            } catch (_:TimeoutCancellationException) {
                tip="对比超时，请待页面稳定后重试"
            } catch (e:CancellationException) { throw e }
            catch (e:CompareHold) { tip=e.hint }
            catch (_:Exception) { tip="暂时无法对比当前窗口" }
            finally {
                hidden=false
                render()
            }
        }
    }

    private fun action(command: String) {
        val r = active
        if (r!=null && command in setOf("confirm","resume","allowAdd","assist","skip","platform","restart") &&
            refusePlatform(phone.compareSafety.current(r))) return
        when (command) {
            "menu","expand" -> {
                minimized = false
                expanded = command=="expand" || r==null || r.pause.isNotEmpty()
                tip = ""
            }
            "compact" -> { expanded=false; minimized=false }
            "fold" -> {
                JdEntryProbe.consume(service)
                minimized=true
                expanded=false
                setup=false
                repeatFrom=null
                preferred=null
                reviewed=""
                tip=""
            }
            "read","begin" -> {
                if (r != null) return
                setup = true
                tip = ""
                start(true)
            }
            "reviewed" -> if (setup) {
                reviewed = prefs.getString("pending","").orEmpty()
                start(true)
            }
            "cancelSetup" -> { setup = false; tip = ""; repeatFrom=null; preferred=null; reviewed="" }
            "probe" -> measureScreens()
            "jdEntryProbe" -> testJdEntry()
            "detail" -> start(false)
            "pause" -> hold("已暂停，你可以接手",shot=false)
            "stop" -> finish("已结束",true)
            "assist" -> r?.let { openPaused(it.target) }
            "confirm","resume","allowAdd" -> if (r != null && r.pause.isNotEmpty() && allowed()) {
                if (command=="allowAdd") {
                    if (r.holdCode!="add_off_after_resume" || !r.canReallowAdd) return
                    r.allowAddRequested=true
                    trace(r,"allow_add requested")
                }
                if (command=="confirm") {
                    if (r.clock.expiredPause()) { finish("暂停已超过 5 分钟"); return }
                    if (!r.confirmSource()) return
                    trace(r,"source_confirmed target="+r.target.code)
                    r.event("confirm","已确认商品，去"+r.target.title+"搜索")
                } else if (r.interrupted) { recover(r); return }
                else if (r.step==CompareStep.CONFIRM_SOURCE) {
                    minimized=false
                    expanded=true
                    render()
                    return
                }
                if (command!="confirm" && pauseCall?.isActive==true) { toast("正在同步暂停，请稍后继续"); return }
                if (phone.compareStore()!=r.current && r.step!=CompareStep.OPEN) { openPaused(r.current); return }
                if (r.cartMode && r.step == CompareStep.CART_SOURCE) needsRestart = true
                if (r.step==CompareStep.RESTORE && r.replay?.locked==false && r.replay?.inPlace!=true)
                    r.step=CompareStep.INVENTORY
                if (r.cartMode && r.step == CompareStep.CART_TARGET_TOTAL) {
                    r.step = CompareStep.CART_TARGET
                    r.panel = null
                    r.cartRow = null
                }
                if (r.clock.expiredPause()) { finish("暂停已超过 5 分钟"); return }
                if (needsRestart && !r.clock.onTarget) { restart(); return }
                invalidate()
                r.pause = ""
                r.holdCode = ""
                r.clock.resume()
                if (r.step==CompareStep.SEARCH && r.current==Store.JD) r.searchState.assist.resume()
                if (r.step in setOf(CompareStep.OPEN,CompareStep.SEARCH) && r.current==Store.TB && r.platformPlan && r.searchState.requireHome)
                    r.searchState.arrival.taobao.begin(SystemClock.uptimeMillis())
                trace(r,"resume step="+r.step)
                r.event("resume","继续比价")
                CompareHistory.save(service,r)
                r.revision++
                expanded = false
                drive(r,if (r.step == CompareStep.START) null else "resume")
            }
            "skip" -> if (r != null && r.canSkip) {
                invalidate()
                r.skip("手动跳过")
                CompareHistory.save(service,r)
                r.pause = ""
                r.clock.resume()
                expanded = false
                drive(r,"skip")
            }
            "platform" -> if (r != null && !r.cartMode) {
                if (r.clock.onTarget || r.selection == null) finish("已跳过当前平台")
                else {
                    invalidate()
                    r.firstNote = "已跳过"
                    r.pause = ""
                    r.clock.resume()
                    r.step = CompareStep.OPEN
                    expanded = false
                    r.revision++
                    drive(r,"resume")
                }
            }
            "restart" -> restart()
            "adjust" -> { expanded=true; last=null; tip=""; reviewed=""; repeatFrom=null }
            "hide" -> {
                if (active != null) finish("已关闭")
                prefs.edit().putBoolean("enabled",false).remove("notice").apply()
                window.hide()
            }
            "history" -> {
                expanded=false
                minimized=true
                runCatching { CompareHistory.route(service,last?.id) }.onFailure { toast("请回 DP 查看比价记录") }
            }
            "source","target" -> last?.let { previous ->
                val store = if (command=="source") previous.source else previous.target
                if (r == null && allowed()) {
                    expanded = false
                    visit(store)
                }
            }
        }
        render()
    }

    private fun restart() {
        val r = active ?: return
        if (phone.compareStore() != r.source || r.clock.onTarget || !allowed()) {
            r.pause = if (r.cartMode) "请回到原购物车再按当前选择重比" else "请回到原商品详情后再按当前选择重比"
            return
        }
        invalidate()
        r.revision++
        r.clock.resume()
        r.pause = ""
        r.selection = null
        r.brief = null
        r.rowStamp=""
        r.replay?.apply { identified=false; priceVerified=true }
        r.reselected = true
        r.sourceShop = ""
        r.first = null
        r.firstNote = "待核"
        r.reference = ""
        r.step = if (r.cartMode) CompareStep.CART_SOURCE else CompareStep.READ
        r.cartRow = null
        r.panel = null
        needsRestart = false
        expanded = false
        drive(r,"reselect")
    }

    private fun visit(site: Store) {
        if (refusePlatform(phone.compareSafety.current(site))) return
        invalidate()
        val ticket = generation
        val ui = CompareTools(phone,{
            if (!allowed() || ticket != generation || active != null) throw CancellationException()
            phone.compareSafety.check(site)
        },
            { hide -> if (ticket == generation) { hidden=hide; render() } },{}, {}, {})
        job = scope.launch {
            try {
                ui.launch(site)
                val p = ui.page(site)
                if (!p.cart && !p.headedCart && !p.state.optBoolean("cartHeaderCandidate") && !ui.act(site,p,ReadAction.CART)) throw CompareHold("请在"+site.title+"点购物车")
                ui.waitPage(site) { it.cart || it.headedCart || it.state.optBoolean("cartHeaderCandidate") }
                if (repeatFrom!=null && ticket==generation) {
                    setup=true
                    expanded=true
                    render()
                }
            } catch (e: CancellationException) { throw e }
            catch (_: Exception) {
                if (!refusePlatform(phone.compareSafety.current(site))) toast("请在"+site.title+"打开购物车")
            }
        }
    }

    private fun render() {
        if (hidden || !allowed()) { window.hide(); return }
        val r = active
        val done = last
        var receipt: CompareReceipt? = null
        val actions = mutableListOf<Pair<String,String>>()
        val pending = prefs.getString("pending","").orEmpty()
        val title = when {
            r==null && JdEntryProbe.enabled(service) && entryIdle() && phone.compareStore()==Store.JD -> {
                actions += "jdEntryProbe" to "仅点一次京东搜索框"
                "验证京东首页入口。不会输入、提交搜索或操作购物车。"
            }
            minimized -> ""
            r != null -> {
                val stop=phone.compareSafety.current(r)
                val confirm=r.step==CompareStep.CONFIRM_SOURCE && !r.interrupted && r.pause.isNotEmpty()
                val note = stop?.hint ?: if (confirm) r.confirmationText else r.pause.ifBlank { waiting.ifBlank { r.status } }
                val subtotal = r.first?.let { "\n"+r.source.title+"已核 ¥"+CompareResult.money(it.cents) }.orEmpty()
                if (!expanded) {
                    actions += "expand" to "操作"
                    if (r.pause.isEmpty()) actions += "pause" to "暂停并接管"
                    actions += "stop" to "结束比价"
                } else {
                    if (r.pause.isEmpty()) {
                        actions += "pause" to "暂停并接管"
                        actions += "compact" to "收起详情"
                    }
                    else if (stop!=null) actions += "resume" to "处理后继续"
                    else if (r.interrupted && r.written) actions += "assist" to "去"+r.target.title+"核对"
                    else if (r.interrupted && r.dispatchedVisitPending()) {
                        // Ending is the only safe operation without the original page/receipt.
                    }
                    else if (confirm) actions += "confirm" to "确认并搜索"
                    else if (r.holdCode=="add_off_after_resume" && r.canReallowAdd) {
                        actions += "allowAdd" to "允许自动加购并继续"
                        actions += "resume" to "不加购，继续"
                    }
                    else actions += "resume" to when {
                        r.interrupted -> "继续上次"
                        r.cartRead.pending(r.current) -> "继续读取"
                        needsRestart && !r.clock.onTarget -> "按当前选择重比"
                        r.step in setOf(CompareStep.CART_SOURCE,CompareStep.CART_TARGET,
                            CompareStep.RECONCILE,CompareStep.INVENTORY) -> "重读"+r.current.title+"购物车"
                        else -> "继续"
                    }
                    if (stop==null && !r.interrupted) {
                        if (confirm) actions += "restart" to "重新识别"
                        if (!r.cartMode && !r.clock.onTarget && r.pause.isNotEmpty() && r.step != CompareStep.START && !needsRestart)
                            actions += "restart" to "按当前选择重比"
                        if (r.canSkip) actions += "skip" to "跳过这件"
                        if (!r.cartMode && r.selection != null) actions += "platform" to "跳过这个平台"
                    }
                    actions += "stop" to "结束比价"
                }
                val saved = if (r.cartMode && r.clock.onTarget && !note.contains(r.itemText))
                    "\n"+r.source.title+"已选 "+r.itemText else ""
                note+saved+subtotal+if (expanded) "\n任务 "+r.id.take(10) else ""
            }
            !expanded -> ""
            done != null -> {
                val result=CompareReceipt.from(done,System.currentTimeMillis(),finishNote,lastStopped)
                receipt=result
                for (price in result.prices) if (price.quote!=null) {
                    actions += price.command to price.store.title+"购物车"
                }
                actions += "history" to "核价明细"
                actions += "adjust" to "再比一单"
                result.headline
            }
            setup && pending.isNotBlank() && pending != reviewed -> {
                actions += "reviewed" to "我已核对购物车，开始新一单"
                actions += "cancelSetup" to "先不比了"
                val kind = when (prefs.getString("pendingKind","")) {
                    "add" -> "加购"; "check" -> "勾选"; else -> "操作"
                }
                "上次" + kind + "待确认。请先查看" + prefs.getString("pendingSite","") + "购物车，避免重复操作。"
            }
            setup -> {
                actions += "begin" to "开始比价"
                actions += "cancelSetup" to "返回"
                tip.ifBlank { "按购物车当前选择重比，含近似款。按需加购并只勾选目标行，不下单。" }
            }
            else -> {
                if (CompareProbe.enabled(service)) actions += "probe" to "只读截图对比"
                actions += "read" to "开始比价"
                actions += "detail" to "非标品 · 从详情页比价"
                actions += "history" to "比价记录"
                actions += "hide" to "关闭悬浮球"
                tip.ifBlank { "购物车只选一行，默认含近似款。\n按需加购并保留，只勾选目标行，不下单。" }
            }
        }
        val badge = when {
            r?.step==CompareStep.CONFIRM_SOURCE && !r.interrupted -> "待确认"
            r != null && r.pause.isNotEmpty() -> "暂停"
            r != null -> "比价中"
            done != null -> "结果"
            else -> "比价"
        }
        // The idle card only previews the direction. start() still checks both apps on tap.
        val preview = if (actions.any { it.first=="read" || it.first=="begin" }) phone.compareStore() else null
        if (!window.show(title,actions,badge,r?.step?.stage ?: -1,
                r?.source ?: done?.source ?: preview, r?.target ?: done?.target ?: preview?.let(::target),
                r?.let { CompareRibbon.from(it) } ?: done?.let { CompareRibbon.from(it,finished=true) },receipt)) {
            notice("未能显示悬浮球，请重新开启上层显示")
            prefs.edit().putBoolean("enabled",false).apply()
            if (r != null && r.pause.isEmpty()) hold("悬浮窗已关闭，请重新开启后继续")
        }
    }
}
