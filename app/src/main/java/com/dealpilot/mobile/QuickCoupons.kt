package com.dealpilot.mobile

import android.view.accessibility.AccessibilityEvent
import kotlinx.coroutines.CancellationException
import org.json.JSONObject

/** A user-started batch only. The activity catalog owns both the entry and the allowed free action. */
internal class QuickCoupons(
    private val ledger: QuickLedger,
    private val ui: ShoppingScreen,
    private val open:(String,String?)->Boolean,
    private val progress:(String,Boolean)->Unit
) {
    var paused=false
    var skip=false
    var stop=false
    private var waitingFor:String?=null
    private var transient:String?=null
    private val failure=setOf("领取失败","领取失败，请重试","网络异常，领取失败")
    private val success=setOf("领取成功","领取成功！","领券成功","已全部领取","已领取")
    fun event(event:AccessibilityEvent) {
        if (waitingFor==null || event.eventType!=AccessibilityEvent.TYPE_NOTIFICATION_STATE_CHANGED ||
            event.packageName?.toString()!=waitingFor || event.parcelableData is android.app.Notification) return
        event.text.map { it.toString().trim() }.firstOrNull { it in failure || it in success || QuickPolicy.count(it)!=null }
            ?.let { transient=it }
    }

    private suspend fun receipt(frame:QuickFrame,button:QuickChoice,id:String) {
        repeat(3) {
            ui.settle(if(it==0) 340 else 480)
            val result=ui.frame(frame.site,"receipt",false)
            val labels=(result.labels-frame.labels)+listOfNotNull(transient)
            val counts=labels.mapNotNull(QuickPolicy::count).distinct()
            val changed=result.choices.any { row ->
                row.label=="已领取" && kotlin.math.abs(row.x-button.x)<frame.width/12 &&
                    kotlin.math.abs(row.y-button.y)<frame.width/20
            }
            val ok=changed || labels.any { label -> label in success && label!="已领取" }
            val failed=labels.any { label -> label in failure }
            if (!failed && (ok || counts.size==1)) {
                ledger.finish(id,counts.singleOrNull())
                ui.note("claimed",frame.site,counts.singleOrNull()?.toString() ?: "quantity_unknown")
                return
            }
            if (failed && !ok && counts.isEmpty()) {
                ledger.finish(id,null,true)
                ui.note("claim_failed",frame.site)
                return
            }
        }
        ui.note("receipt_pending",frame.site)
    }

    suspend fun run(queue:List<String>,routes:JSONObject) {
        for ((index,id) in queue.withIndex()) {
            if (stop) return
            skip=false
            val site=id.substringBefore('-')
            val title="${QuickPolicy.names[site]} ${index+1}/${queue.size}"
            val route=routes.getJSONObject(id)
            if (id in ledger.locked() || !QuickPolicy.route(id,route)) continue
            try {
                while(paused && !stop && !skip) ui.settle(130)
                if (stop || skip) continue
                progress("$title · 打开会场",false)
                ui.note("campaign",site,id)
                runEntry(site,id,route,title)
            } catch(e:CancellationException) { throw e }
            catch(e:Exception) {
                ui.note("campaign_stop",site,(e as? QuickProblem)?.code ?: e.javaClass.simpleName)
            } finally { waitingFor=null; transient=null }
        }
    }

    private suspend fun runEntry(site:String,id:String,route:JSONObject,title:String) {
        val marker=route.getString("page")
        val link=route.optString("url").ifBlank { null }
        if (!open(site,link)) {ui.note("open_failed",site);return}
        var fallback=false
        var dismissed=false
        var entered=link!=null
        var login=false
        var backs=0
        for (attempt in 0 until 8) {
            ui.settle(if(attempt==0) 1280 else 640)
            while(paused && !skip && !stop)ui.settle(140)
            if(skip||stop)return
            if(ui.site()!=site) { if(attempt<3)continue else return }
            val f=try {ui.frame(site,"campaign_frame")} catch(e:QuickProblem) {
                if(e.code=="changed" || e.code=="focus")continue
                throw e
            }
            if(f.labels.any { it in QuickRules.gates }) {
                if(login)return
                login=true
                for (n in 10 downTo 1) {
                    if(skip||stop)return
                    progress("$title · 请登录，${n} 秒后跳过",true)
                    ui.settle(1000)
                    if(paused)break
                }
                progress(title,false)
                continue
            }
            if(!dismissed) {
                val ad=f.exact("关闭广告","跳过广告","暂不升级")
                if(ad!=null && ui.tap(f,ad,"dismiss")) {dismissed=true;continue}
            }
            val approved=route.getString("action")
            val plan=JSONObject().put("pageMarker",marker)
            var target=f.campaignButton(marker,approved)
            if (target==null && f.hasMarker(marker) && f.has("已领取","已全部领取") &&
                (entered || f.has("限时加补券"))) {
                // No new quantity. Never infer a count from the number of visible coupon cards.
                val section=f.choices.firstOrNull { it.label=="限时加补券" }
                if (f.has("已全部领取") && f.labels.none { it in QuickPolicy.free } || section!=null && f.choices.any { it.label=="已领取" &&
                        it.x>section.x && kotlin.math.abs(it.y-section.y)<f.width/18 }) {
                    if(ledger.begin(id)) ledger.finish(id,null)
                    ui.note("already_claimed",site)
                    return
                }
            }
            if(target==null && !entered && !f.has("限时加补券")) {
                val entry=f.exact(marker) ?: f.exact("领券","领券大厅","天天领券")
                if(entry!=null && ui.tap(f,entry,"entry",plan)) {
                    entered=true
                    progress("$title · 查找一键领取",false)
                    continue
                }
                if(backs<2 && f.has("加入购物车","商品详情","去结算","购物车","我的订单","搜索") &&
                    !f.hasMarker(marker) && !f.has("提交订单","确认订单","付款","支付密码")) {
                    backs++; ui.back(site); continue
                }
            }
            if(target==null && !fallback && attempt>=1) {
                fallback=true
                progress("$title · 核对领取按钮",false)
                val result=ui.think(f,JSONObject().put("kind","campaign").put("campaign","$marker · $approved"))
                val c=f.target(result)
                when(result.optString("action")) {
                    "free" -> if(c!=null && c.label in QuickPolicy.free && f.campaignButton(marker,c.label)==c) target=c
                    "entry" -> if(c!=null && !entered && ui.tap(f,c,"entry",plan)) {entered=true;continue}
                    "dismiss" -> if(c!=null && !dismissed && ui.tap(f,c,"dismiss")) {dismissed=true;continue}
                    "manual","claimed","skip" -> {ui.note("no_claim",site,result.optString("reason"));return}
                }
            }
            val button=target ?: continue
            if (skip||stop||paused||button.label !in QuickPolicy.free)return
            progress("$title · 领取中",false)
            val sent=ui.tap(f,button,"free",plan) {
                if(skip||stop||paused||!ledger.begin(id)) false else {
                    waitingFor=QuickPolicy.apps.getValue(site)
                    true
                }
            }
            if (sent) {receipt(f,button,id);return}
            if (id in ledger.locked())return // Ambiguous dispatch. Do not issue a second click.
        }
        ui.note("campaign_unavailable",site)
    }
}
