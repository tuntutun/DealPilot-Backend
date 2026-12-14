package com.dealpilot.mobile

import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.withTimeoutOrNull
import org.json.JSONObject

/** Only a verified, isolated cart total can enter history. One add dispatch per platform. */
internal class OfferRun(val site:String, val origin:Boolean) {
    var submitted=false
    var added=false
    var armed=false
    var detailAdd=false
    var openedCoupon=false
    var claimed=false
    var selections=0
    private var last=""
    private var repeats=0
    val previous=mutableListOf<String>()
    var stage=if(origin)"核对所选商品" else "搜索同款"
    val context get()=listOf(stage,if(armed)"已按加购，正在等待确认" else "",
        if(claimed)"已尝试领券" else "",previous.takeLast(6).joinToString(" → ")).joinToString(" ")
    fun authorize(op:String,page:String):Boolean {
        if (added && op !in setOf("cart","back","dismiss","wait","skip","manual","quote","mark","unmark","scroll"))return false
        if (submitted && op=="add")return false
        if (op=="confirm_add" && (!armed || !detailAdd || page!="sku"))return false
        if (op=="free" && (claimed || page !in setOf("detail","sku","coupon") || page=="coupon" && !openedCoupon))return false
        if (op=="coupon" && (claimed || openedCoupon))return false
        if (op in setOf("mark","unmark") && (page!="cart" || selections>=6))return false
        return true
    }
    fun stalled(key:String):Boolean {
        repeats=if(last==key)repeats+1 else 0
        last=key
        return repeats>=2
    }
    fun note(op:String,label:String="",page:String="") {
        previous.add((op+" "+label).take(47))
        when(op) {
            "add" -> {submitted=true;armed=true;detailAdd=page=="detail";stage="确认是否加购成功，未弹出规格确认时直接进购物车"}
            "confirm_add","added" -> {added=true;armed=false;stage="打开购物车"}
            "free" -> {claimed=true;stage="领取后继续加购"}
            "coupon" -> {openedCoupon=true;stage="找商品免费券，无法领就返回"}
            "result" -> stage="核实同款和规格"
            "variant","options" -> stage="选中目标规格和数量"
            "cart" -> stage="隔离目标行并核对结算合计"
            "mark","unmark" -> selections++
            "submit","type" -> stage="从结果中找同款"
        }
    }
}

internal class QuickRunner(
    private val ui:ShoppingScreen,
    private val switch:(String,String)->Boolean,
    private val progress:(String)->Unit,
    private val onResult:(String,String,JSONObject,JSONObject)->Unit
) {
    var paused=false
    var skip=false
    var stop=false
    private val prices=JSONObject()
    private val skipped=JSONObject()
    private var reference:ByteArray?=null
    var target=""
    var query=""
    var identificationFailure=""
    private var title=""
    private fun stage(copy:String) { progress("$title · $copy") }

    suspend fun run(order:List<String>, prior:String="",term:String="") {
        target=prior
        query=term.ifBlank { prior.take(55) }
        val source=order.first()
        if (prior.isBlank()) {
            title=QuickPolicy.names.getValue(source)
            if(!identify(source))return
        }
        for ((index,site) in order.withIndex()) {
            if(stop)break
            skip=false
            val state=OfferRun(site,index==0 && prior.isEmpty())
            title="${QuickPolicy.names.getValue(site)} ${index+1}/${order.size}"
            val reason=try {
                while(paused && !skip && !stop)ui.settle(150)
                if(skip||stop)"已跳过"
                else if(!state.origin && !switch(site,query))"无法打开平台"
                else withTimeoutOrNull(210_000L){ handle(state) } ?: "本平台超时"
            } catch(e:CancellationException) { throw e }
            catch(e:QuickProblem) { e.message ?: "画面无法确认" }
            catch(e:Exception) { ui.note("failure",site,e.javaClass.simpleName); "未完成核价" }
            if(!prices.has(site))skipped.put(site,reason)
            ui.note("platform_result",site,reason+" "+prices.optJSONObject(site)?.optLong("minor"))
            onResult(target,query,prices,skipped)
        }
        reference=null
    }

    private suspend fun identify(site:String):Boolean {
        for(attempt in 0..1) {
            while(paused&&!skip&&!stop)ui.settle(150)
            if(stop||skip)break
            stage(if(attempt==0)"识别商品和规格" else "复核选中项")
            try {
                val f=ui.frame(site,"source")
                if (f.labels.any { it in QuickRules.gates }) {identificationFailure="请先完成登录或验证";break}
                val response=ui.think(f,JSONObject().put("kind","identify"))
                if(response.optString("action")=="identified" && response.optString("target").isNotBlank() &&
                    response.optString("query").isNotBlank()) {
                    identificationFailure=""
                    target=response.getString("target")
                    query=response.getString("query")
                    reference=f.jpeg
                    return true
                }
                identificationFailure=response.optString("reason").ifBlank { QuickRules.hint("incomplete") }
            } catch(e:QuickProblem) {
                ui.note("identify_error",site,e.code)
                identificationFailure=e.message.orEmpty()
                if(e.code !in setOf("changed","focus","capture","incomplete","format"))break
            }
            ui.settle(460)
        }
        return false
    }

    private suspend fun handle(state:OfferRun):String {
        val site=state.site
        stage(state.stage)
        ui.settle(if(state.origin) 300 else 1400)
        var turns=0
        var changes=0
        var manual=0
        var expectField=false
        while(turns<22) {
            while (paused && !skip && !stop) ui.settle(150)
            if(stop||skip)return "已跳过"
            if(ui.site()!=site) {
                if(changes++<4){ui.settle(650);continue}
                return "未到达目标平台"
            }
            try {
                if (expectField && ui.editing(site)) {
                    expectField=false
                    stage("输入搜索词")
                    if(!ui.type(site,query))return "未能确认搜索输入"
                    state.note("type")
                    ui.settle(1200)
                    continue
                }
                val frame=ui.frame(site,"shop")
                if(frame.labels.any { it in QuickRules.gates }) {
                    if(manual++>0)return "等待登录或验证"
                    stage("请手动验证，10 秒后跳过")
                    ui.settle(10000)
                    continue
                }
                turns++
                if (state.armed && frame.has("已加入购物车","加购成功","成功加入购物车","去购物车","查看购物车"))state.note("added")
                if (state.added && !frame.cartPage()) {
                    val cart=frame.exact("去购物车","查看购物车","去购物车看看")
                    if(cart!=null && ui.tap(frame,cart,"cart")){
                        state.note("cart");ui.settle(1050);continue
                    }
                }
                val dismiss=frame.exact("关闭广告","跳过广告","暂不升级")
                if (dismiss!=null && ui.tap(frame,dismiss,"dismiss")) {ui.settle(520);continue}
                stage(state.stage)
                val request=JSONObject().put("kind","shop").put("target",target).put("query",query)
                    .put("workflow",state.context).put("added",state.added)
                val plan=ui.think(frame,request,if(state.origin) null else reference)
                val page=plan.getString("page")
                val proposed=plan.getString("action")
                val op=if (proposed=="add" && state.armed && state.detailAdd && page=="sku") "confirm_add" else proposed
                val c=frame.target(plan)
                val reason=plan.optString("reason").take(48)
                if(page=="login")return "请先登录或验证"
                if(!state.authorize(op,page)) {
                    if(state.submitted && op=="add" && !state.added) {
                        state.stage="不要再次加购，直接打开购物车核实是否已有目标"
                        if(state.stalled("duplicate_add"))return "加购未确认，未重复加购"
                        continue
                    }
                    if(op in setOf("free","coupon") && state.claimed && page=="coupon") {
                        ui.back(site);ui.settle(680);continue
                    }
                    return "已暂停重复或不明确的操作"
                }
                if(state.stalled("$page/$op/${c?.label}"))return "页面没有进展"
                if(stop||skip||paused || frame.revision!=ui.revision)continue
                when(op) {
                    "manual" -> {
                        if(manual++>0)return reason.ifBlank { "待人工确认" }
                        stage(reason.take(18).ifBlank { "需要手动接管" })
                        ui.settle(10000)
                        continue
                    }
                    "skip" -> return reason.ifBlank { "没有可核实的同款" }
                    "wait" -> {ui.settle(790);continue}
                    "quote" -> {
                        val amount=plan.optLong("minor")
                        if(page!="cart" || amount<=0 || !plan.optBoolean("isolated") ||
                            !plan.optBoolean("matched") || !plan.optBoolean("selected"))return "无法确认购物车合计"
                        val live=ui.frame(site,"quote")
                        if (!frame.sameCart(live)) return "购物车画面变动，未计入本次排名"
                        prices.put(site,JSONObject().put("minor",amount).put("promotion",plan.optString("promotion")))
                        stage("已核对购物车")
                        return "已核实"
                    }
                    "back" -> {
                        if(page !in setOf("sku","detail","cart","coupon","search","results") || !ui.back(site))return "无法返回商品"
                    }
                    "type" -> {
                        if(page!="search" || !ui.type(site,query)) return "搜索框不可用"
                    }
                    "scroll" -> if(page !in setOf("results","cart","sku") || !ui.scroll(frame))return "无法继续查找"
                    else -> {
                        if(c==null)return "未找到可核验的按钮"
                        stage(when(op) {
                            "search","submit" -> "搜索同款"
                            "result" -> "打开候选商品"
                            "variant","options" -> "选择规格"
                            "free","coupon" -> "领取商品优惠"
                            "add","confirm_add" -> "加入购物车"
                            "cart","mark","unmark" -> "核对目标行"
                            else -> state.stage
                        })
                        if(!ui.tap(frame,c,op,plan,state.added,state.armed)) {
                            ui.note("tap_refused",site,op+" "+c.label.take(36))
                            if (op in setOf("add","confirm_add","free","unmark","mark"))return "控件变化，未重复操作"
                            state.previous.add("无法点击 $op，重新查找")
                            ui.settle(400)
                            continue
                        }
                        expectField=op=="search"
                    }
                }
                state.note(op,c?.label.orEmpty(),page)
                if(op=="cart" && state.armed)state.armed=false
                ui.settle(if(op=="search") 600 else 1150)
            } catch(e:QuickProblem) {
                ui.note("step_error",site,e.code)
                if (e.code !in setOf("changed","focus","action","format","control") || changes++>=3)throw e
                ui.settle(540)
            }
        }
        return "已达本平台步骤上限"
    }
}
