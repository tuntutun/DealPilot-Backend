package com.dealpilot.mobile

import kotlin.math.abs
import org.json.JSONArray
import org.json.JSONObject

internal fun ComparePage.addFailed()=cells.any {
    it.label in setOf("加入购物车失败","加购失败","加入购物车失败，请稍后重试")
}

internal fun pendingAddHold(site:Store)=CompareHold(
    "加购已发出，请打开"+site.title+"购物车，露出对应商品后继续，不会重复加购","add_pending")

/** The photos and OCR anchors are read-only. Neither success button is a tap target. */
internal class AddLanding(val page:ComparePage, words:List<Cell>, val crops:List<ByteArray>) {
    private val w=page.width
    private val h=page.height
    private val labels=words.filter { it.rect.width>0 && it.rect.height>0 &&
        Box(0,0,w,h).contains(it.rect) }.groupBy { it.label.filterNot(Char::isWhitespace) }
    private fun find(vararg keys:String,where:(Cell)->Boolean)=keys.flatMap { labels[it].orEmpty() }
        .firstOrNull(where)
    private val heading=find("加入购物车成功","已加入购物车","加购成功") {
        it.y in h/18..h*30/100 && it.x in w/4..w*3/4
    }
    private val left=find("继续逛","继续逛逛") { it.y in h*78/100..h*95/100 && it.x<w/2 }
    private val right=find("去购物车结算") { it.y in h*78/100..h*95/100 && it.x>w/2 }
    private val safe=page.state.optBoolean("screenReady") && !page.state.optBoolean("truncated") &&
        !page.resultsHeader && !page.protected && !page.blocked && !page.addFailed() &&
        words.none { Regex("提交订单|确认订单|立即支付|确认支付|加购失败|加入购物车失败").containsMatchIn(it.text) }
    val cart=page.isCartSurface() && !page.sheet
    val visualCart=safe && !page.isCartSurface() && !page.sheet && !page.detail && CartSurface.visual(words,w,h)
    val success=safe && !visualCart && !page.isCartSurface() && heading!=null && left!=null && right!=null &&
        left.rect.right<right.rect.left && abs(left.y-right.y)<h/35
    val toolbar=if (safe && !page.isCartSurface() && page.detail && (!page.sheet || page.inlineSpecs) &&
        !ComparePopup.modal(page) && left==null && right==null)
        page.find(ReadAction.CART)?.box() else null
    val readable=cart || page.addFailed() || safe && crops.size==2 &&
        (success || toolbar!=null || labels.keys.count { it.isNotBlank() }>=2)

    fun same(old:AddLanding):Boolean {
        fun close(a:Cell?,b:Cell?)=if (a==null || b==null) a==b else
            a.label==b.label && abs(a.x-b.x)<w/40 && abs(a.y-b.y)<h/60
        return readable && old.readable && page.frame>old.page.frame && page.identity==old.page.identity &&
            page.sheet==old.page.sheet && page.detail==old.page.detail && cart==old.cart &&
            visualCart==old.visualCart && success==old.success && toolbar==old.toolbar && close(heading,old.heading) &&
            close(left,old.left) && close(right,old.right) &&
            (cart || success || toolbar!=null || labels.keys==old.labels.keys)
    }
}

internal suspend fun resolveAddLanding(r:CompareRun,ui:ComparePort,
        request:suspend (String,JSONObject)->JSONObject,log:(String)->Unit,
        delay:suspend (Long)->Unit={ kotlinx.coroutines.delay(it) }):ComparePage {
    val site=r.target
    val replay=requireNotNull(r.replay)
    val operation=replay.pending
    val revision=r.revision
    fun guard() {
        if (!r.postAddVision || r.current!=site || r.step!=CompareStep.RECONCILE ||
            !r.written || !replay.locked || replay.kind!="add" || operation.isEmpty() ||
            r.replay!==replay || replay.outcome.isNotEmpty() || replay.pending!=operation || replay.cartArrival.sent || r.revision!=revision ||
            r.interrupted || r.pause.isNotBlank()) throw pendingAddHold(site)
    }
    suspend fun stable():AddLanding {
        var last:AddLanding?=null
        return awaitCartRead("after_add",{ System.nanoTime()/1_000_000 },log,{ delay(150) },
                hint=pendingAddHold(site).hint) {
            guard()
            val previous=last
            last=null
            val seen=ui.addLanding(site) ?: return@awaitCartRead null
            guard()
            if (seen.page.pkg!=site.pkg || seen.page.protected || seen.page.blocked) throw pendingAddHold(site)
            if (seen.page.addFailed()) return@awaitCartRead seen
            if (!seen.readable) return@awaitCartRead null
            last=seen
            seen.takeIf { previous!=null && it.same(previous) }
        }
    }
    guard()
    delay(320)
    while (true) {
        val seen=stable()
        // Already in the cart: send only the masked row area to cart_row.
        if (seen.cart || seen.page.addFailed()) return seen.page
        if (replay.landingReads>=3 || r.calls>=r.stageLimit("after_add")) throw pendingAddHold(site)
        val choices=buildList {
            if (seen.success && !replay.dismissalSent) add("DISMISS_SUCCESS")
            if (seen.toolbar!=null) add("OPEN_CART")
            if (seen.visualCart) add("IN_CART")
            add("WAIT")
            add("STOP")
        }
        val context=JSONObject().put("operation",operation).put("attempt",++replay.landingReads)
            .put("choices",JSONArray(choices))
        val before=r.calls
        val answer=request("compare_vision",r.token().put("cartVision",1).put("stage","after_add")
            .put("context",context).put("crops",JSONArray(seen.crops.map(ui::encode))))
        guard()
        if (answer.optInt("calls")!=before+1 || r.calls>before+1) throw pendingAddHold(site)
        r.calls=before+1
        val result=answer.getJSONObject("result")
        val action=result.optString("action")
        if (result.length()!=1 || action !in choices) throw pendingAddHold(site)
        log("model after_add action=$action calls="+r.calls+" nodes="+seen.page.nodes.size)
        when (action) {
            "STOP" -> throw pendingAddHold(site)
            "WAIT" -> delay(350)
            "DISMISS_SUCCESS" -> {
                // A changed frame cannot spend the Back. Never repeat an attempted dispatch.
                ui.dismissAddSuccess(site,seen) {
                    guard()
                    if (replay.dismissalSent) throw pendingAddHold(site)
                    replay.dismissalSent=true
                }
            }
            "IN_CART" -> {
                val current=stable()
                if (current.cart || current.page.addFailed()) return current.page
                if (current.same(seen) && replay.cartArrival.directCart(site,current)) {
                    val cart=ui.readCartEntry(site,log)
                    guard()
                    if (cart.window==current.page.window && cart.isCartSurface() && !cart.sheet) return cart
                    throw pendingAddHold(site)
                }
            }
            "OPEN_CART" -> {
                val current=stable()
                if (current.cart || current.page.addFailed() || current.same(seen)) return current.page
                log("after_add changed=true")
            }
        }
    }
}
