package com.dealpilot.mobile

import android.accessibilityservice.AccessibilityService
import android.app.SearchManager
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.graphics.Bitmap
import android.net.Uri
import android.util.Base64
import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityNodeInfo
import android.view.accessibility.AccessibilityWindowInfo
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
import java.io.ByteArrayOutputStream
import java.util.Locale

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
    private var lastAction = ""
    private var message = ""
    private var login = false
    private var expanded = false
    private var comparing = false
    private var target = ""
    private var historyId = ""
    private var prices = JSONObject()
    private var capturing = false
    private val busy get() = regular || controller.bridge.owner == "AGENT"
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
            .put("message",message).put("configError",configError)
    }
    private fun error(text:String) = JSONObject().put("protocol",1).put("ok",false).put("message",text)

    fun request(input: JSONObject): JSONObject {
        updateRoutes(input)
        val cmd = input.optString("action")
        if (cmd == "status") return status()
        if (cmd == "stop") {
            if (coupons != null) coupons?.stop = true else endComparison()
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
            "compare", "rerun" -> {
                val record = if (cmd == "rerun") {
                    val rows = ledger.history
                    (0 until rows.length()).map { rows.getJSONObject(it) }.firstOrNull { it.optString("id") == input.getString("id") }
                        ?: return error("未找到这次比价")
                } else null
                val site = input.optString("site")
                if (site !in QuickPolicy.shops || site !in installed) return error("请先安装所选购物应用")
                beginComparison(record?.getString("target").orEmpty())
                val opened = if (target.isBlank()) open(site,null) else findSame(site)
                if (!opened) { endComparison(); return error("无法打开所选购物应用") }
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
        coupons?.stop = true
        job?.cancel()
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
    private fun findSame(site: String): Boolean {
        if (busy || site !in QuickPolicy.shops || target.isBlank() || root() == null) return false
        val search = Intent(Intent.ACTION_SEARCH).setPackage(QuickPolicy.apps.getValue(site))
            .putExtra(SearchManager.QUERY,target).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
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
        val runner = QuickCoupons(ledger, {
            if (busy) null else root()?.takeIf { active ->
                val windows = service.windows
                val foreground = windows.singleOrNull { it.type == AccessibilityWindowInfo.TYPE_APPLICATION }
                foreground?.id == active.windowId && windows.none { it.type == AccessibilityWindowInfo.TYPE_INPUT_METHOD }
            }
        },::open,
            { line, waiting -> message = line; login = waiting; sync() },::read)
        coupons = runner
        expanded = true
        message = "准备领取"
        if (!sync()) { coupons = null; return false }
        job = scope.launch {
            try {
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

    private fun beginComparison(product: String) {
        target = product
        historyId = System.currentTimeMillis().toString()
        prices = JSONObject()
        expanded = true
        comparing = true
        message = if (product.isBlank()) "打开商品详情，选好规格后识别" else "仅勾选同款同规格商品，再核购物车"
    }
    private fun endComparison() {
        job?.cancel()
        comparing = false
        target = ""
        message = ""
        expanded = false
        prices = JSONObject()
        sync()
    }
    private fun safeFrame(site: String): Int? {
        if (busy || site !in QuickPolicy.apps) return null
        val active = root() ?: return null
        if (active.packageName?.toString() != QuickPolicy.apps[site] || !active.isVisibleToUser) return null
        val windows = service.windows
        val apps = windows.filter { it.type == AccessibilityWindowInfo.TYPE_APPLICATION }
        if (apps.singleOrNull()?.id != active.windowId || windows.any { it.type == AccessibilityWindowInfo.TYPE_INPUT_METHOD }) return null
        return active.windowId
    }

    private suspend fun read(site: String, input: JSONObject): JSONObject {
        val id = safeFrame(site) ?: return JSONObject()
        capturing = true
        window.hide()
        try {
            delay(180)
            if (id != safeFrame(site)) return JSONObject()
            val image = capture()
            val data = try {
                if (id != safeFrame(site)) return JSONObject()
                withContext(Dispatchers.Default) {
                    val bytes = ByteArrayOutputStream()
                    check(image.compress(Bitmap.CompressFormat.JPEG,85,bytes))
                    Base64.encodeToString(bytes.toByteArray(),Base64.NO_WRAP)
                }
            } finally { image.recycle() }
            if (id != safeFrame(site)) return JSONObject()
            capturing = false
            sync()
            return withContext(Dispatchers.IO) {
                controller.server.call("quick_vision",input.put("jpeg",data),timeoutMs=30_000)
            }
        } finally {
            capturing = false
        }
    }

    private fun readProduct(site: String) {
        if (busy || job != null || site !in QuickPolicy.shops) return
        if (!comparing) beginComparison("")
        val cart = target.isNotBlank()
        message = if (cart) "正在核对购物车结算价…" else "正在识别商品和规格…"
        job = scope.launch {
            try {
                val result = read(site,JSONObject().put("kind",if (cart) "cart" else "product").put("target",target))
                val amount = result.optLong("minor")
                message = when {
                    !result.optBoolean("ok") -> if (cart) "未核实同款或合计，请只勾选目标商品" else "未识别到完整规格，请选好后重试"
                    !cart -> {
                        target = result.getString("target")
                        "仅勾选该商品，打开购物车后核价"
                    }
                    amount > 0 -> {
                        prices.put(site,JSONObject().put("minor",amount).put("promotion",result.optString("promotion")))
                        ledger.record(historyId,target,prices)
                        "已核对"+QuickPolicy.names[site]+"购物车"
                    }
                    else -> "未读到结算价，暂不排名"
                }
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                message = "识别未完成，请检查连接后重试"
            } finally {
                job = null
                if (isActive) sync()
            }
        }
    }
    private fun action(cmd: String) {
        if (busy) { window.hide(); return }
        val site = QuickPolicy.site(root()?.packageName?.toString())
        when (cmd) {
            "menu" -> expanded = true
            "fold" -> expanded = false
            "hide" -> { expanded = false; ledger.setEnabled(false) }
            "pause" -> coupons?.let { it.paused = !it.paused }
            "skip" -> coupons?.apply { skip = true; paused = false }
            "stop" -> coupons?.let { it.stop = true; it.paused = false } ?: endComparison()
            "claim" -> if (site != null && !comparing) fromOrb(site)
            "copy" -> if (target.isNotBlank()) {
                service.getSystemService(ClipboardManager::class.java).setPrimaryClip(ClipData.newPlainText("同款商品",target))
                expanded = false
            }
            "read" -> if (site in QuickPolicy.shops) readProduct(requireNotNull(site))
            "restart" -> if (job == null) beginComparison("")
            "home" -> { endComparison(); returnHome() }
            else -> if (cmd.startsWith("open:") && cmd.substringAfter(':') in QuickPolicy.shops) {
                expanded = false
                val next = cmd.substringAfter(':')
                val opened = if (prices.has(next)) open(next,null) else findSame(next)
                if (!opened) { message = "未能打开该平台"; expanded = true }
            }
        }
        sync()
    }

    private fun sync(): Boolean {
        if (busy || capturing) { window.hide(); return false }
        val pkg = root()?.packageName?.toString()
        val site = QuickPolicy.site(pkg)
        val current = coupons
        if (current != null && pkg != null && site == null && pkg != service.packageName) current.stop = true
        if (current == null && (!ledger.enabled && !comparing || site == null) ||
            current != null && site == null && pkg != service.packageName) {
            window.hide()
            return false
        }
        if (!expanded) return window.show("")
        val items = mutableListOf<Pair<String,String>>()
        if (current != null) {
            items += "pause" to if (current.paused) "继续" else if (login) "手动接管" else "暂停"
            items += "skip" to "跳过"
            items += "stop" to "结束领取"
            items += "fold" to "收起"
            return window.show(if (current.paused) "已暂停 · 完成操作后继续" else message,items)
        }
        if (!comparing) {
            val canCompare = site in QuickPolicy.shops
            val campaign = canCompare && root()?.let { base ->
                QuickPolicy.ids.filter { it.startsWith("$site-") }.mapNotNull { routes.optJSONObject(it)?.optString("page") }
                    .distinct().any { title -> base.findAccessibilityNodeInfosByText(title).any { it.isVisibleToUser } }
            } == true
            if (canCompare && !campaign) items += "read" to "一键商品比价"
            items += "claim" to "一键领优惠"
            if (campaign) items += "read" to "一键商品比价"
            items += "fold" to "收起"
            items += "hide" to "隐藏悬浮球"
            return window.show("DealPilot · 快捷购物",items)
        }
        if (site !in QuickPolicy.shops) { window.hide(); return false }
        if (job == null) {
            items += "read" to if (target.isBlank()) "识别当前商品与规格" else "核对当前购物车"
            val ranks = QuickPolicy.ranks(prices)
            val lowest = ranks.firstOrNull()?.second ?: 0L
            for ((key,minor) in ranks) {
                val diff = if (ranks.size < 2) "" else if (minor == lowest) "  最低" else "  +¥"+money(minor-lowest)
                items += "open:$key" to (QuickPolicy.names[key]+"  ¥"+money(minor)+diff+
                    prices.getJSONObject(key).optString("promotion").takeIf { it.isNotBlank() }?.let { "\n$it" }.orEmpty())
            }
            if (target.isNotEmpty()) {
                for (key in (QuickPolicy.shops.intersect(installed) - ranks.map { it.first }.toSet() - site))
                    items += "open:$key" to "打开"+QuickPolicy.names[key]+"比同款"
                items += "copy" to "复制商品和规格"
                items += "restart" to "重新识别商品"
            }
        }
        items += "fold" to "收起"
        items += "stop" to "结束比价"
        return window.show(listOf(target.take(96),message).filter { it.isNotEmpty() }.joinToString("\n"),items)
    }
    private fun money(minor: Long) = String.format(Locale.ROOT,"%d.%02d",minor/100,minor%100)
}
