package com.dealpilot.mobile

import android.accessibilityservice.AccessibilityService
import android.app.SearchManager
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.net.Uri
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityNodeInfo
import android.widget.Toast
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import org.json.JSONArray
import org.json.JSONObject

/** All mutable state is confined to the accessibility service's main thread. */
internal class QuickShopping(
    private val service: AccessibilityService,
    private val root: () -> AccessibilityNodeInfo?,
    private val capture: suspend () -> Bitmap
) {
    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.Main)
    private val controller get() = (service.application as MobileApplication).controller
    private val prefs = service.getSharedPreferences("dp_quick_v1", Context.MODE_PRIVATE)
    private val ledger = QuickLedger(JSONObject(prefs.getString("state","{}") ?: "{}")) {
        prefs.edit().putString("state",it).commit()
    }
    private val window = QuickWindow(service,::action)
    private var routes = JSONObject()
    private var configError = false
    private var regular = false
    private var refresh: Job? = null
    private var coupons: QuickCoupons? = null
    private var job: Job? = null
    private var pilot: QuickRunner? = null
    private var message = ""
    private var login = false
    private var expanded = false
    private var comparing = false
    private var capturing = false
    private val busy get() = regular || controller.bridge.owner == "AGENT"
    private val trace = QuickTrace(service)
    private val paused get() = coupons?.paused == true || pilot?.paused == true
    private fun ready() = !busy && !paused && coupons?.stop != true && coupons?.skip != true &&
        pilot?.stop != true && pilot?.skip != true && (coupons != null || pilot != null)
    private val ui: QuickSurface by lazy {
        QuickSurface(service,root,capture,{ hidden ->
            capturing = hidden
            if (hidden) window.hide() else sync()
        },::ready,trace)
    }
    private val installed get() = QuickPolicy.apps.filterValues { service.packageManager.getLaunchIntentForPackage(it) != null }.keys
    private fun available(sites: Set<String>) = QuickPolicy.ids.filter {
        it.substringBefore('-') in sites && routes.has(it)
    }
    private fun updateRoutes(input: JSONObject) {
        if (coupons != null) return
        val incoming = input.optJSONObject("routes") ?: return
        configError = input.optBoolean("configError")
        routes = JSONObject()
        for (id in QuickPolicy.ids) {
            val route = incoming.optJSONObject(id) ?: continue
            if (QuickPolicy.route(id, route)) routes.put(id,route)
        }
    }
    private fun status(): JSONObject {
        val sites = installed
        return JSONObject().put("ok",true).put("protocol",1).put("enabled",ledger.enabled)
            .put("installed",JSONArray(sites.toList())).put("available",JSONArray(available(sites)))
            .put("selected",JSONArray(ledger.selected.toList())).put("locked",JSONArray(ledger.locked().toList()))
            .put("pending",JSONArray(ledger.pending().toList())).put("total",ledger.total)
            .put("history",ledger.history).put("running",coupons != null).put("comparing",comparing)
            .put("automation",true).put("overlayAllowed",android.provider.Settings.canDrawOverlays(service))
            .put("latest",ledger.latest).put("message",message).put("configError",configError)
    }
    private fun error(text:String) = JSONObject().put("protocol",1).put("ok",false).put("message",text)

    fun request(input: JSONObject): JSONObject {
        updateRoutes(input)
        val cmd = input.optString("action")
        if (cmd == "status") return status()
        if (cmd == "stop") {
            stopRun()
            return status()
        }
        if (cmd == "select") {
            if (coupons != null) return error("领取中，稍后再修改范围")
            if (!ledger.select(QuickLedger.strings(input.getJSONArray("ids")))) return error("领取范围未保存")
            return status()
        }
        if (cmd == "orb") {
            if (!ledger.setEnabled(input.getBoolean("enabled"))) return error("设置未保存")
            sync()
            return status()
        }
        if (busy || job != null || comparing) return error("请先结束当前任务")
        if (root()?.packageName?.toString() != service.packageName) return error("请先回到手机上的 DP 首页")
        when (cmd) {
            "claim" -> if (!startCoupons()) return error("没有待领取的活动，请检查领取范围")
            "visit" -> {
                val site = input.optString("site")
                if (site !in QuickPolicy.shops || ledger.latest?.optJSONObject("prices")?.has(site) != true ||
                    !open(site,null)) return error("无法打开已核价的平台")
            }
            "compare", "rerun" -> {
                val record = if (cmd == "rerun") {
                    val rows = ledger.history
                    ledger.latest?.takeIf { it.optString("id") == input.getString("id") }
                        ?: (0 until rows.length()).map { rows.getJSONObject(it) }.firstOrNull { it.optString("id") == input.getString("id") }
                        ?: return error("未找到这次比价")
                } else null
                val site = input.optString("site")
                if (site !in QuickPolicy.shops || site !in installed) return error("请先安装所选购物应用")
                if (record != null) {
                    startCompare(site,record.getString("target"),record.optString("query"))
                } else {
                    comparing = true
                    expanded = false
                    message = "选好商品规格后点悬浮球开始比价"
                    if (!open(site,null)) {
                        comparing = false
                        return error("无法打开所选购物应用")
                    }
                }
            }
            else -> return error("不支持此操作")
        }
        return status()
    }

    fun event(event: AccessibilityEvent) {
        coupons?.event(event)
        if ((ledger.enabled || comparing || coupons != null) &&
            event.eventType in setOf(AccessibilityEvent.TYPE_WINDOW_STATE_CHANGED, AccessibilityEvent.TYPE_WINDOWS_CHANGED) &&
            event.packageName?.toString() != service.packageName && !capturing) sync()
    }
    fun taskChanged(state: JSONObject) {
        val active = !state.isNull("active_task_id") && state.optString("active_task_id").isNotBlank()
        val queued = (state.optJSONArray("queued_task_ids")?.length() ?: 0) > 0
        regular = active || queued
        if (busy && (job != null || comparing || refresh != null)) close()
        if (ledger.enabled || comparing || coupons != null || busy) sync()
    }
    fun close() {
        refresh?.cancel()
        refresh = null
        stopRun()
        expanded = false
        comparing = false
        window.hide()
    }
    private fun open(site: String, url: String?): Boolean {
        val foreground = root()?.packageName?.toString()
        if (busy || (foreground != service.packageName && QuickPolicy.site(foreground) == null)) return false
        val pkg = QuickPolicy.apps[site] ?: return false
        val intent = if (url == null) service.packageManager.getLaunchIntentForPackage(pkg)
            else Intent(Intent.ACTION_VIEW, Uri.parse(url)).setPackage(pkg)
        return intent != null && runCatching { service.startActivity(intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)); true }.getOrDefault(false)
    }
    // Ask only the chosen app for standard in-app search. Never open a browser as a fallback.
    private fun findSame(site: String, query: String): Boolean {
        val pkg = root()?.packageName?.toString()
        if (!ready() || site !in QuickPolicy.shops || query.isBlank() ||
            (pkg != service.packageName && QuickPolicy.site(pkg) == null)) return false
        val search = Intent(Intent.ACTION_SEARCH).setPackage(QuickPolicy.apps.getValue(site))
            .putExtra(SearchManager.QUERY,query).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
        return runCatching { service.startActivity(search); true }.getOrElse { open(site,null) }
    }

    private fun returnHome() {
        runCatching { service.startActivity(MainActivity.taskIntent(service,null)) }
    }
    private fun fromOrb(site: String) {
        if (refresh != null || busy || job != null) return
        expanded = false
        refresh = scope.launch {
            try {
                val fresh = withContext(Dispatchers.IO) { controller.server.call("quick_catalog",timeoutMs=10_000) }
                if (busy || job != null || !ledger.enabled || QuickPolicy.site(root()?.packageName?.toString()) != site) return@launch
                if (fresh.optBoolean("ok") && fresh.has("routes")) {
                    updateRoutes(fresh)
                    if (startCoupons()) return@launch
                }
                Toast.makeText(service,"请回到 DP 查看可用领取范围",Toast.LENGTH_SHORT).show()
                returnHome()
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                Toast.makeText(service,"连接失败，未开始领取",Toast.LENGTH_SHORT).show()
            } finally {
                refresh = null
            }
        }
    }

    private fun startCoupons(): Boolean {
        if (busy || job != null || comparing) return false
        val queue = QuickPolicy.queue(available(installed),ledger.selected,ledger.locked())
        if (queue.isEmpty()) return false
        trace.start("coupons-"+System.currentTimeMillis())
        val runner = QuickCoupons(ledger,ui,::open) { line, waiting ->
            message = line
            login = waiting
            sync()
        }
        coupons = runner
        expanded = false
        message = "准备领取"
        job = scope.launch {
            try {
                delay(120)
                runner.run(queue,routes)
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                runner.stop = true
            } finally {
                coupons = null
                job = null
                expanded = false
                login = false
                message = when {
                    runner.stop -> "已结束领取"
                    ledger.pending().isNotEmpty() -> "部分回执未确认，今天不重复领取"
                    queue.any { it !in ledger.locked() } -> "有未领取成功的活动，可手动重试"
                    else -> "已完成今日领取"
                }
                window.hide()
                val pkg = root()?.packageName?.toString()
                if (isActive && !busy && QuickPolicy.site(pkg) != null) returnHome()
            }
        }
        return true
    }

    private fun startCompare(site: String, prior: String = "", term: String = "") {
        if (busy || job != null || site !in QuickPolicy.shops) return
        val order = listOf(site) + (QuickPolicy.shops.intersect(installed) - site)
        val id = System.currentTimeMillis().toString()
        trace.start("compare-$id")
        comparing = true
        expanded = false
        message = "准备比价"
        val runner = QuickRunner(ui,::findSame,{ line -> message = line; sync() }) { target,query,prices,skipped ->
            ledger.record(id,target,prices,skipped,query)
        }
        pilot = runner
        job = scope.launch {
            try {
                delay(120)
                runner.run(order,prior,term)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                trace.note("runner_error",site,e.javaClass.simpleName)
                runner.identificationFailure = "未能完成商品识别，请重试"
            } finally {
                job = null
                pilot = null
                val retry = !runner.stop && isActive && !busy && runner.identificationFailure.isNotEmpty()
                comparing = retry
                expanded = retry
                message = when {
                    retry -> runner.identificationFailure
                    runner.stop -> "已结束比价"
                    ledger.latest?.optString("id") != id -> "本次未完成比价"
                    ledger.latest?.optJSONObject("prices")?.length() == 0 -> "未核实购物车实付，请查看各平台原因"
                    else -> "已完成比价，按购物车结算价排序"
                }
                if (retry) sync() else {
                    window.hide()
                    if (isActive && !busy && QuickPolicy.site(root()?.packageName?.toString()) != null) returnHome()
                }
            }
        }
    }

    private fun stopRun() {
        ui.invalidate()
        coupons?.stop = true
        pilot?.stop = true
        comparing = false
        expanded = false
        message = ""
        job?.cancel()
    }
    private fun action(cmd: String) {
        if (busy) { window.hide(); return }
        val site = QuickPolicy.site(root()?.packageName?.toString())
        when (cmd) {
            "menu" -> if (comparing && site != null && job == null) startCompare(site) else expanded = true
            "expand" -> expanded = true
            "fold" -> expanded = false
            "hide" -> { expanded = false; ledger.setEnabled(false) }
            "pause" -> {
                ui.invalidate()
                val pause = !paused
                coupons?.paused = pause
                pilot?.paused = pause
                expanded = false
            }
            "skip" -> {
                ui.invalidate()
                coupons?.apply { skip = true; paused = false }
                pilot?.apply { skip = true; paused = false }
                expanded = false
            }
            "stop" -> stopRun()
            "claim" -> if (site != null && !comparing) fromOrb(site)
            "read" -> if (site != null) startCompare(site)
        }
        sync()
    }

    private fun sync(): Boolean {
        if (busy || capturing) { window.hide(); return false }
        val site = QuickPolicy.site(root()?.packageName?.toString())
        val running = pilot != null || coupons != null
        if (site == null || !running && (!ledger.enabled && !comparing || comparing && site !in QuickPolicy.shops)) {
            window.hide()
            return false
        }
        if (running) {
            val title = if (paused) "已暂停 · 手动操作后继续" else message
            if (!expanded) return window.show(title,listOf("expand" to "操作"))
            return window.show(title,listOf(
                "pause" to if (paused) "继续" else if (login) "手动接管" else "暂停并接管",
                "skip" to "跳过当前平台",
                "stop" to if (coupons != null) "结束领取" else "结束比价",
                "fold" to "收起"
            ))
        }
        if (!expanded) return window.show("")
        if (comparing) return window.show(message,listOf(
            "read" to "重新识别并比价","fold" to "收起","stop" to "结束比价"
        ))
        val items = mutableListOf<Pair<String,String>>()
        if (site in QuickPolicy.shops) items += "read" to "一键商品比价"
        items += "claim" to "一键领优惠"
        items += "fold" to "收起"
        items += "hide" to "隐藏悬浮球"
        return window.show("DealPilot · 快捷购物",items)
    }
}
