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
    private var active: CompareRun? = null
    private var last: CompareRun? = null
    private var job: Job? = null
    private var generation = 0
    private var expanded = false
    private var minimized = false
    private var setup = false
    private var add = "off"
    private var mark = false
    private var reviewed = ""
    private val journal = object : ReplayJournal {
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
    private var expected: ExpectedEvent? = null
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

    fun event(e: AccessibilityEvent) {
        if (!enabled || busy || e.packageName?.toString() == service.packageName) return
        val pkg = e.packageName?.toString() ?: return
        val site = Store.entries.firstOrNull { it.pkg == pkg }
        val state = e.eventType == AccessibilityEvent.TYPE_WINDOW_STATE_CHANGED
        val r = active
        if (r == null) {
            if (state && (memorySite != site || e.windowId != memoryWindow)) {
                memory = emptyList()
                memoryQty = 0
            }
            if (site != null && (e.eventType == AccessibilityEvent.TYPE_VIEW_CLICKED ||
                e.eventType == AccessibilityEvent.TYPE_VIEW_TEXT_CHANGED)) rememberSelection(site,e.windowId)
            return
        }
        if (r.pause.isNotEmpty()) return
        if (site==r.current) r.changes.signal()
        if (state) {
            if (site != r.current && phone.compareStore() != r.current &&
                !(r.step == CompareStep.OPEN && site == r.source)) hold("已切换页面，点继续前请回到"+r.current.title)
            return
        }
        if (e.eventType !in setOf(AccessibilityEvent.TYPE_VIEW_CLICKED,AccessibilityEvent.TYPE_VIEW_SCROLLED,
                AccessibilityEvent.TYPE_VIEW_TEXT_CHANGED)) return
        val region = e.source?.let { node ->
            val b = Rect().also { node.getBoundsInScreen(it) }
            Box(b.left,b.top,b.right,b.bottom)
        }
        if (expected?.accepts(pkg,e.eventType,SystemClock.elapsedRealtime(),region,e.text.firstOrNull()?.toString().orEmpty()) == true) {
            if (e.eventType != AccessibilityEvent.TYPE_VIEW_SCROLLED) expected = null
            return
        }
        if (site == r.source && e.eventType == AccessibilityEvent.TYPE_VIEW_CLICKED && !r.clock.onTarget &&
            r.step == CompareStep.READ) {
            needsRestart = true
            memory = emptyList()
            memoryQty = 0
        }
        trace(r,"interrupt type=${e.eventType} current=${site==r.current} expected=${expected?.type} regionMatch=${region!=null && region==expected?.box}")
        hold("检测到手动操作，已暂停")
    }

    fun taskChanged(status: JSONObject) {
        gate = CompareGate.read(status)
        if (busy) yieldToChat()
    }
    fun yieldToChat() {
        if (active != null) finish("已有对话任务，悬浮比价已结束")
        window.hide()
    }

    private fun invalidate() {
        generation++
        job?.cancel()
        job = null
        expected = null
        hidden = false
    }

    fun disconnect() {
        if (active != null) finish("屏幕辅助已断开，比价结束")
        invalidate()
        observe?.cancel()
        window.hide()
        scope.cancel()
        if (phone.comparison === this) phone.comparison = null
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
    fun tick() {
        val r = active
        if (!enabled || busy || !Settings.canDrawOverlays(service)) {
            if (r != null) finish("权限或任务状态变化，比价结束")
            if (enabled && !Settings.canDrawOverlays(service)) {
                prefs.edit().putBoolean("enabled",false).putString("notice","请重新允许上层显示").apply()
            }
            memory = emptyList()
            memoryQty = 0
            window.hide()
            return
        }
        if (r != null) {
            if (!phone.compareReady() && r.pause.isEmpty()) hold("解锁后点继续")
            if (r.clock.expiredPause()) finish("暂停已超过 5 分钟")
            else if (r.pause.isEmpty() && r.clock.remaining <= 0) timeout(r)
        }
        if (!phone.compareReady()) window.hide()
        else if (SystemClock.elapsedRealtime()-lastTick > 900) {
            lastTick = SystemClock.elapsedRealtime()
            render()
        }
    }

    private fun blocked(site: Store) = prefs.getString("blocked_"+site.code,"") == LocalDate.now().toString()
    private fun start(cart: Boolean) {
        if (active != null || !allowed()) return
        val site = phone.compareStore()
        if (site == null) { tip = if (cart) "请先打开淘宝、天猫或京东的购物车" else "请先打开商品详情"; return }
        val other = site.other { service.packageManager.getLaunchIntentForPackage(it.pkg) != null }
        if (other == null) {
            tip = if (site == Store.JD) "未检测到淘宝或天猫" else "未检测到京东"
            return
        }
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
            run.replay = CartReplay(add,mark,journal,reviewed)
            reviewed = ""
        }
        setup = false
        minimized = false
        active = run
        last = null
        tip = ""
        expanded = false
        needsRestart = false
        trace(run,if (cart) "start cartReplay add=$add check=$mark" else "start detail")
        drive(run)
    }

    private fun cancelRemote(r: CompareRun,action: String) {
        val data = r.token().put("action",action)
        scope.launch(Dispatchers.IO) { runCatching { controller.server.call("compare_control",data,timeoutMs=5000) } }
    }
    private fun finish(note: String) {
        val r = active ?: return
        invalidate()
        active = null
        r.revision++
        cancelRemote(r,"stop")
        trace(r,"end "+note)
        r.cards.clear()
        r.cartRow = null
        r.reference = ""
        finishNote = note
        last = r
        expanded = true
        memory = emptyList()
        memoryQty = 0
        prefs.edit().putString("last",r.result(note,System.currentTimeMillis())).putLong("saved",System.currentTimeMillis()).apply()
        render()
    }

    private fun hold(note: String) {
        val r = active ?: return
        if (r.pause.isNotEmpty()) return
        invalidate()
        r.revision++
        r.replay?.proof = null
        r.clock.pause()
        r.pause = note
        trace(r,"pause "+note)
        cancelRemote(r,"pause")
        expanded = true
        render()
    }
    private fun timeout(r: CompareRun) {
        if (!r.clock.onTarget && r.selection != null && !needsRestart) {
            invalidate()
            r.firstNote = "原店核价超时"
            r.step = CompareStep.OPEN
            r.clock.switch()
            r.revision++
            drive(r,"target")
        } else finish("时间到了，保留已核结果")
    }

    private fun drive(r: CompareRun, control: String? = null) {
        val owner = ++generation
        fun guard() {
            if (generation != owner || r !== active || r.pause.isNotEmpty()) throw CancellationException()
            if (!allowed()) throw CompareHold("已暂停，请确认权限和当前页面")
            if (r.clock.remaining <= 0) throw CompareExit("时间到了")
        }
        val ui = CompareTools(phone,::guard,{ on ->
            if (owner==generation) { hidden = on; if (on) window.hide() else render() }
        },{ expected = it },{ site ->
            prefs.edit().putString("blocked_"+site.code,LocalDate.now().toString()).apply()
        },{ trace(r,it) },r.changes,observedSearch=r.replay!=null)
        suspend fun request(fn: String, data: JSONObject): JSONObject {
            guard()
            val timeout = minOf(r.clock.remaining,if (fn == "compare_vision") 29000L else 9000L)
            val answer = withContext(Dispatchers.IO) {
                controller.server.call(fn,data,timeoutMs=timeout.coerceAtLeast(1))
            }
            guard()
            if (answer.has("calls")) r.calls = maxOf(r.calls,answer.getInt("calls"))
            if (!answer.optBoolean("ok")) {
                if (answer.optString("error")=="pending" && answer.optString("operation").matches(Regex("[0-9a-f]{32}"))) {
                    val site = Store.entries.firstOrNull { it.code==answer.optString("target") } ?: r.target
                    journal.store(answer.getString("operation"),site,"unknown")
                }
                trace(r,"request "+answer.optString("requestId")+" "+answer.optString("error")+" "+answer.optString("issue"))
                throw CompareExit(when(answer.optString("error")) {
                    "busy" -> "已有任务在运行，请稍后再试"
                    "limit" -> "本机 10 分钟最多 2 次，每天最多 10 次"
                    "pending" -> "上次操作待确认，请先核对目标购物车"
                    "scope" -> "当前选择或授权已变化，已停止操作"
                    "model" -> if (answer.optString("issue")=="insufficient_identity")
                        "原商品名称不完整，补看后仍无法确认，未用残缺型号搜索"
                    else if (r.cartMode && r.step in setOf(CompareStep.CART_SOURCE,CompareStep.CART_TARGET)) "未能确认"+r.current.title+"购物车的已选规格，未用默认款替代" else "未能确认商品或选项，已停止"
                    "budget" -> "已达到本轮时间或识别次数上限"
                    "stale" -> "本轮已失效，请重新比价"
                    else -> "当前版本暂不支持悬浮比价"
                })
            }
            if (answer.optInt("protocol")!=2 || answer.optString("task")!=r.id ||
                answer.optInt("revision")!=r.revision) throw CompareExit("任务版本已变，已停止")
            return answer
        }
        job = scope.launch {
            try {
                if (control != null) request("compare_control",r.token().put("action",control))
                val done = CompareHarness(r,ui,::request,{ text ->
                    guard()
                    r.status = text
                    trace(r,"progress")
                    render()
                },{ trace(r,it) }).execute()
                if (owner==generation) finish(done)
            } catch (e: TimeoutCancellationException) {
                if (owner == generation) hold("系统截图超时，请稍后继续")
            } catch (e: CancellationException) { throw e }
            catch (e: Exception) {
                if (owner != generation) return@launch
                trace(r,"exception "+e.javaClass.simpleName)
                when {
                    r.clock.remaining<=0 -> timeout(r)
                    e is CompareHold -> {
                        if (e.observation.isNotEmpty()) trace(r,"hold "+e.observation)
                        if (r.step == CompareStep.READ && e.hint.contains("变化") ||
                            r.step == CompareStep.CART_SOURCE_TOTAL && e.restart) needsRestart = true
                        if (r.step == CompareStep.CART_TARGET_TOTAL) {
                            r.step = CompareStep.CART_TARGET
                            r.cartRow = null
                            r.panel = null
                        }
                        hold(e.hint)
                    }
                    e is CompareExit -> finish(e.hint)
                    e is java.io.IOException -> finish(if (r.step==CompareStep.START && e.message?.contains("HTTP")==true)
                        "当前版本暂不支持悬浮比价" else "网络中断，保留已核结果")
                    else -> finish("暂时读不到这一页，请检查"+r.current.title+"当前页面")
                }
            }
        }
    }

    private fun action(command: String) {
        val r = active
        when (command) {
            "menu","expand" -> { minimized = false; expanded = true; tip = "" }
            "fold" -> { minimized = true; expanded = false; setup = false; reviewed = ""; tip = "" }
            "read" -> { setup = true; tip = ""; add = "off"; mark = false }
            "scope" -> add = when (add) { "off" -> "same"; "same" -> "near"; else -> "off" }
            "mark" -> mark = !mark
            "reviewed" -> reviewed = prefs.getString("pending","").orEmpty()
            "begin" -> if (setup) start(true)
            "cancelSetup" -> { setup = false; tip = "" }
            "detail" -> start(false)
            "pause" -> hold("已暂停，你可以接手")
            "stop" -> finish("已结束")
            "resume" -> if (r != null && r.pause.isNotEmpty() && allowed()) {
                if (r.cartMode && r.step == CompareStep.CART_SOURCE) needsRestart = true
                if (r.step==CompareStep.RESTORE && r.replay?.locked==false) r.step=CompareStep.INVENTORY
                if (r.cartMode && r.step == CompareStep.CART_TARGET_TOTAL) {
                    r.step = CompareStep.CART_TARGET
                    r.panel = null
                    r.cartRow = null
                }
                if (r.clock.expiredPause()) { finish("暂停已超过 5 分钟"); return }
                if (needsRestart && !r.clock.onTarget) { restart(); return }
                invalidate()
                r.pause = ""
                r.clock.resume()
                r.revision++
                expanded = false
                drive(r,if (r.step == CompareStep.START) null else "resume")
            }
            "skip" -> if (r != null && r.canSkip) {
                invalidate()
                r.skip("手动跳过")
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
            "adjust" -> { expanded=true; last=null; tip="" }
            "hide" -> {
                if (active != null) finish("已关闭")
                prefs.edit().putBoolean("enabled",false).remove("notice").apply()
                window.hide()
            }
            "history" -> {
                val age = System.currentTimeMillis() - prefs.getLong("saved",0)
                tip = prefs.getString("last","暂无比价记录").orEmpty() +
                    if (age>600000) "\n历史记录，请重新核价" else ""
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
        r.replay?.identified=false
        r.reselected = true
        r.sourceShop = ""
        r.first = null
        r.reference = ""
        r.step = if (r.cartMode) CompareStep.CART_SOURCE else CompareStep.READ
        r.cartRow = null
        r.panel = null
        needsRestart = false
        expanded = false
        drive(r,"reselect")
    }

    private fun visit(site: Store) {
        invalidate()
        val ticket = generation
        val ui = CompareTools(phone,{ if (!allowed() || ticket != generation || active != null) throw CancellationException() },
            { hide -> if (ticket == generation) { hidden=hide; render() } },{}, {}, {})
        job = scope.launch {
            try {
                ui.launch(site)
                val p = ui.page(site)
                if (!p.cart && !ui.act(site,p,ReadAction.CART)) throw CompareHold("请在"+site.title+"点购物车")
                ui.waitPage(site) { it.cart }
            } catch (e: CancellationException) { throw e }
            catch (_: Exception) {
                android.widget.Toast.makeText(service,"请在"+site.title+"打开购物车",android.widget.Toast.LENGTH_SHORT).show()
            }
        }
    }

    private fun render() {
        if (hidden || !allowed()) { window.hide(); return }
        val r = active
        val done = last
        val actions = mutableListOf<Pair<String,String>>()
        val pending = prefs.getString("pending","").orEmpty()
        val title = when {
            minimized -> ""
            r != null -> {
                val note = if (r.pause.isNotEmpty()) r.pause else r.status
                val subtotal = r.first?.let { "\n"+r.source.title+"已核 ¥"+CompareResult.money(it.cents) }.orEmpty()
                if (!expanded) {
                    actions += "expand" to "操作"
                } else {
                    if (r.pause.isEmpty()) actions += "pause" to "暂停并接管"
                    else actions += "resume" to when {
                        needsRestart && !r.clock.onTarget -> "按当前选择重比"
                        r.step in setOf(CompareStep.CART_SOURCE,CompareStep.CART_TARGET,CompareStep.RECONCILE,CompareStep.INVENTORY) -> "重读"+r.current.title+"购物车"
                        else -> "继续"
                    }
                    if (!r.cartMode && !r.clock.onTarget && r.pause.isNotEmpty() && r.step != CompareStep.START && !needsRestart)
                        actions += "restart" to "按当前选择重比"
                    if (r.canSkip) actions += "skip" to "跳过这件"
                    if (!r.cartMode && r.selection != null) actions += "platform" to "跳过这个平台"
                    actions += "stop" to "结束比价"
                }
                val saved = if (r.cartMode && r.clock.onTarget && !note.contains(r.itemText))
                    "\n"+r.source.title+"已选 "+r.itemText else ""
                note+saved+subtotal
            }
            !expanded -> ""
            done != null -> {
                if (done.first != null) actions += "source" to "查看"+done.source.title+"购物车"
                if (done.second != null) actions += "target" to "查看"+done.target.title+"购物车"
                actions += "adjust" to "再比一单"
                done.result(finishNote,System.currentTimeMillis())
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
                val scope = when (add) { "same" -> "仅同款"; "near" -> "同款和近似款"; else -> "关闭" }
                actions += "scope" to "自动加购 · $scope  ›"
                actions += "mark" to ("只勾选目标行 · "+if (mark) "开启" else "关闭")
                actions += "begin" to "按以上选择开始"
                actions += "cancelSetup" to "返回"
                tip.ifBlank { "只对本次有效，点选可切换。自动搜索、选规格和件数。不会改原购物车、领券或下单。" }
            }
            else -> {
                actions += "read" to "标品比价"
                actions += "detail" to "非标品 · 从详情页比价"
                if (prefs.contains("last")) actions += "history" to "看已有结果"
                actions += "hide" to "关闭悬浮球"
                tip.ifBlank { "只在当前购物车勾选要比的一行。\n我会从灰色箭头读出规格和件数，去另一家搜同款。" }
            }
        }
        val badge = when {
            r != null && r.pause.isNotEmpty() -> "暂停"
            r != null -> "比价中"
            done != null -> "结果"
            else -> "比价"
        }
        if (!window.show(title,actions,badge)) {
            notice("未能显示悬浮球，请重新开启上层显示")
            prefs.edit().putBoolean("enabled",false).apply()
            if (r != null) finish("悬浮窗已关闭")
        }
    }
}
