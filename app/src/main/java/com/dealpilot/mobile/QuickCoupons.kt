package com.dealpilot.mobile

import android.view.accessibility.AccessibilityEvent
import android.view.accessibility.AccessibilityNodeInfo
import kotlinx.coroutines.delay
import org.json.JSONArray
import org.json.JSONObject

/** No coordinate taps. Only a single, enabled leaf button on the configured page may be used. */
internal class QuickCoupons(
    private val ledger: QuickLedger,
    private val root: () -> AccessibilityNodeInfo?,
    private val open: (String, String?) -> Boolean,
    private val progress: (String, Boolean) -> Unit,
    private val read: suspend (String, JSONObject) -> JSONObject
) {
    var paused = false
    var skip = false
    var stop = false
    private var waitingFor: String? = null
    private var transient: String? = null
    private val failure = setOf("领取失败", "领取失败，请重试", "网络异常，领取失败")
    private val success = setOf("领取成功","领取成功！","领券成功","已全部领取")
    fun event(event: AccessibilityEvent) {
        val pkg = waitingFor ?: return
        if (event.eventType != AccessibilityEvent.TYPE_NOTIFICATION_STATE_CHANGED ||
            event.packageName?.toString() != pkg || event.parcelableData is android.app.Notification) return
        event.text.map { it.toString().trim() }.firstOrNull { it in failure || it in success || QuickPolicy.count(it) != null }
            ?.let { transient = it }
    }

    private data class Frame(val labels: Set<String>, val actions: List<Pair<String, AccessibilityNodeInfo>>)
    private fun observe(pkg: String): Frame? {
        val base = root()?.takeIf { it.packageName?.toString() == pkg } ?: return null
        val labels = mutableSetOf<String>()
        val actions = mutableListOf<Pair<String,AccessibilityNodeInfo>>()
        var remaining = 320
        var truncated = false
        fun walk(node: AccessibilityNodeInfo, depth: Int) {
            if (remaining-- <= 0 || depth > 36) { truncated = true; return }
            if (node.isVisibleToUser) {
                if (node.isPassword || node.isEditable) { truncated = true; return }
                val texts = listOfNotNull(node.text,node.contentDescription).map { it.toString().trim() }.filter { it.isNotBlank() }.distinct()
                labels.addAll(texts)
                if (node.packageName?.toString() == pkg && node.isClickable && node.isEnabled && node.childCount == 0 && texts.size == 1)
                    actions.add(texts.single() to node)
            }
            for (index in 0 until node.childCount) {
                if (remaining <= 0) { truncated = true; break }
                node.getChild(index)?.let { walk(it, depth+1) }
            }
        }
        walk(base,0)
        if (truncated && labels.none { it in QuickPolicy.login }) return null
        return Frame(labels, if (truncated) emptyList() else actions)
    }
    private fun click(pkg: String, frame: Frame, label: String): Boolean {
        if (paused || stop || skip || QuickPolicy.unsafe(frame.labels)) return false
        val node = frame.actions.singleOrNull { it.first == label }?.second ?: return false
        val live = root() ?: return false
        if (live.windowId != node.windowId || live.packageName?.toString() != pkg || !node.refresh() || node.packageName?.toString() != pkg ||
            !node.isVisibleToUser || !node.isEnabled || !node.isClickable || node.childCount != 0) return false
        val confirmed = listOfNotNull(node.text,node.contentDescription).map { it.toString().trim() }.filter { it.isNotBlank() }.distinct()
        return confirmed == listOf(label) && node.performAction(AccessibilityNodeInfo.ACTION_CLICK)
    }
    private suspend fun receipt(pkg: String, before: Set<String>, id: String) {
        repeat(12) {
            delay(300)
            val fresh = (observe(pkg)?.labels.orEmpty() - before) + listOfNotNull(transient)
            val counts = fresh.mapNotNull(QuickPolicy::count).distinct()
            if (counts.size == 1 && fresh.none { it in failure }) {
                ledger.finish(id,counts.single())
                return
            }
            if (fresh.any { it in failure } && counts.isEmpty() && fresh.none { it in success }) {
                ledger.finish(id,null,true)
                return
            }
            if (fresh.any { it in success } && fresh.none { it in failure }) {
                ledger.finish(id,null)
                return
            }
        }
        // No receipt. Keep this entry pending for the day, never double-dispatch.
    }

    suspend fun run(queue: List<String>, routes: JSONObject) {
        for ((index,id) in queue.withIndex()) {
            if (stop) return
            skip = false
            val site = id.substringBefore('-')
            val title = "一键领优惠  ·  "+QuickPolicy.names[site]+"  "+(index+1)+" / "+queue.size
            val route = routes.getJSONObject(id)
            if (id in ledger.locked() || !QuickPolicy.route(id,route)) continue
            progress(title,false)
            while (paused && !stop && !skip) delay(150)
            if (stop || skip) continue
            try {
                runEntry(site,id,route,title)
            } finally {
                waitingFor = null
                transient = null
            }
        }
    }

    private suspend fun runEntry(site: String, id: String, route: JSONObject, title: String) {
        val pkg = QuickPolicy.apps.getValue(site)
        val marker = route.getString("page")
        val link = route.optString("url").ifBlank { null }
        if (!open(site,link)) return
        var navigated = link != null
        var dismissed = false
        var retried = false
        var login = false
        var alternative: String? = null
        for (attempt in 0 until 22) {
            delay(420)
            while (paused && !skip && !stop) delay(150)
            if (stop || skip) return
            val frame = observe(pkg)
            if (frame == null) {
                if (!retried && attempt == 8 && !navigated && root()?.packageName?.toString() == pkg) {
                    retried = true
                    open(site,link)
                }
                continue
            }
            if (frame.labels.any { it in QuickPolicy.login }) {
                if (login) return
                login = true
                for (left in 10 downTo 1) {
                    if (stop || skip) return
                    progress("请手动登录，${left} 秒后跳过",true)
                    delay(1000)
                    if (paused) break
                    if (observe(pkg)?.labels?.any { it in QuickPolicy.login } == false) break
                }
                progress(title,false)
                continue
            }
            if (QuickPolicy.unsafe(frame.labels)) return
            if (!dismissed) {
                val close = frame.actions.singleOrNull { it.first in QuickPolicy.dismiss }
                if (close != null) {
                    dismissed = true
                    if (!click(pkg,frame,close.first)) return
                    continue
                }
            }
            if (!navigated) {
                if (frame.actions.any { it.first == marker }) {
                    if (!click(pkg,frame,marker)) return
                    navigated = true
                    continue
                }
                // Re-entered the same activity. A title alone never authorizes a click.
                if (marker in frame.labels && frame.actions.any { it.first in QuickPolicy.free }) navigated = true
            }
            if (!navigated || marker !in frame.labels) continue
            val buttons = frame.actions.filter { it.first in QuickPolicy.free }
            if (buttons.isEmpty()) continue
            if (buttons.size != 1 || frame.labels.any { it in success || it in failure || QuickPolicy.count(it) != null }) return
            val label = buttons.single().first
            if (label != route.getString("action") && label != alternative) {
                if (alternative != null) return
                progress("$title · 核对按钮",false)
                val result = try {
                    read(site,JSONObject().put("kind","coupon").put("page",marker).put("candidates",JSONArray(listOf(label))))
                } catch (e: kotlinx.coroutines.CancellationException) {
                    throw e
                } catch (_: Exception) {
                    return
                }
                if (!result.optBoolean("ok") || result.optString("label") != label) return
                alternative = label
                continue // Acquire a new live tree after the model round trip.
            }
            if (stop || skip || paused || !ledger.begin(id)) return
            waitingFor = pkg
            if (click(pkg,frame,label)) receipt(pkg,frame.labels,id)
            else ledger.finish(id,null,true)
            return
        }
    }
}
