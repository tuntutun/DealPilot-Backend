package com.dealpilot.mobile

import kotlinx.coroutines.*
import org.json.JSONArray
import org.json.JSONObject

/** Both roles share one serialized device and server lease, including the call budget. */
internal class ComparisonSession(val run:CompareRun, port:ComparePort,
    val request:suspend (String,JSONObject)->JSONObject, val status:(String)->Unit, val log:(String)->Unit) {
    val ui=ComparisonDevice(run,port)
}

internal abstract class ComparisonAgent(protected val session:ComparisonSession) {
    protected val run get()=session.run
    protected val ui get()=session.ui
    protected val source get()=run.source
    protected val target get()=run.target
    protected val request get()=session.request
    protected val status get()=session.status
    protected val log get()=session.log

    protected suspend fun model(stage:String,context:JSONObject,images:List<String>) =
        turn(stage,context,images,null).result

    protected data class Decision(val result:JSONObject,val readAgain:Boolean=false)

    protected suspend fun turn(stage:String,context:JSONObject,images:List<String>,allowRead:Boolean?):Decision {
        val step=run.step
        val revision=run.revision
        val key=stage to (run.candidate?.getInt("id") ?: 0)
        val planned=run.toolPlan && allowRead!=null
        // Leave room for the follow-up model turn. Keep the same task-wide limits.
        val offered=allowRead==true && key !in run.observations && run.calls<10 && run.clock.remaining>24000
        if (run.calls >= 11) throw CompareExit("达到识别次数上限")
        val started=System.nanoTime()
        val payload=run.token().put("stage",stage).put("context",context).put("crops",JSONArray(images))
        if (planned) payload.put("toolPlan",1).put("allowRead",offered)
        val answer = request("compare_vision",payload)
        run.calls = answer.getInt("calls")
        val elapsed=(System.nanoTime()-started)/1_000_000
        log("model $stage ${answer.optString("requestId")} calls=${run.calls} requestMs=$elapsed "+
            "providerMs="+answer.optLong("providerMs",-1)+" images="+images.size)
        val retry=stage=="selection" && answer.optBoolean("retrySelection")
        if (planned) {
            val action=answer.optString("nextAction")
            val again=ui.validateDecision(key,step,revision,action,offered,retry)
            log("decision stage=$stage id="+key.second+" action="+action.ifBlank { "retry" }+" revision=$revision")
            if (again || retry) {
                run.observations.add(key)
                return Decision(answer,true)
            }
        }
        if (retry) {
            log("selection retry "+answer.optString("issue"))
            return Decision(answer,true)
        }
        return Decision(answer.getJSONObject("result"))
    }

    protected suspend fun cartSelection(site: Store): CartEvidence {
        if (ui.pendingCartRead(site)) return ui.cartEvidence(site,status)
        return ui.cartEvidence(site,status,cartEntry(site))
    }

    protected suspend fun cartEntry(site:Store, first:ComparePage?=null):ComparePage {
        fun inCart(p: ComparePage) = p.isCartSurface()
        var page=first ?: ui.readCartEntry(site,log)
        if (!inCart(page) && run.reselected && site==source)
            page=ui.checkSparseEntry(site,page,log)
        if (!inCart(page)) {
            status("正在打开"+site.title+"购物车")
            if (page.sheet) throw CompareHold("请先收起规格面板，再打开"+site.title+"购物车")
            if (page.find(ReadAction.CART)==null) {
                log("cart_entry waiting nodes=${page.nodes.size} window=${page.window}")
                page=try { ui.waitPage(site) { inCart(it) || it.sheet || it.find(ReadAction.CART)!=null } }
                catch (e: CompareHold) {
                    if (!e.hint.contains("对应页面")) throw e
                    throw CompareHold("请打开"+site.title+"购物车，只勾选要核对的商品")
                }
            }
            if (page.sheet) throw CompareHold("请先收起规格面板，再打开"+site.title+"购物车")
            if (!inCart(page)) {
                if (!ui.act(site,page,ReadAction.CART))
                    throw CompareHold("请打开"+site.title+"购物车，露出已勾选的商品")
                page=ui.waitPage(site,::inCart)
            }
        }
        return page
    }

    protected fun cartContext(evidence: CartEvidence) = JSONObject().put("mode","cartSku")
        .put("qty",evidence.row.qty).put("title",evidence.row.title).put("shop",evidence.row.shop)
        .put("rowSpec",evidence.row.sku).put("selected",JSONArray(evidence.selected))
        .put("visible",JSONArray(evidence.visible)).put("titleEvidence",JSONArray(evidence.titles))
        .apply {
            if (evidence.detailTitles.isNotEmpty()) put("detailTitles",JSONArray(evidence.detailTitles))
        }

    protected fun detailImages(evidence:CartEvidence):List<String> =
        evidence.detailPhoto?.takeIf { evidence.detailTitles.isNotEmpty() }?.let { listOf(ui.encode(it)) }.orEmpty()

    protected fun verifySelection(item: JSONObject, evidence: CartEvidence) {
        if (item.optString("origin")!="selected" || item.specs().isEmpty() || item.optString("item").isBlank() ||
            item.optInt("qty")!=evidence.row.qty || CompareResult.conflicts(evidence.selected,item.specs()) ||
            CompareResult.conflicts(listOf(evidence.row.sku),item.specs()))
            throw CompareExit("未确认已选规格和件数，请核对购物车后重比")
    }

    protected suspend fun cartPrice(site: Store, item: JSONObject): Quote? {
        val row=requireNotNull(run.cartRow)
        val price=ui.cartTotal(site,row) ?: return null
        val target=CartTarget(row.shop.ifBlank { "购物车" },item.getString("item"),item.specs(),row.qty)
        log("quote "+site.code+" "+price+" qty="+row.qty)
        return Quote(target,price,System.currentTimeMillis())
    }

    protected suspend fun quote(site: Store, item: JSONObject, fallback: String): Pair<Quote?,String> {
        var p = ui.page(site)
        if (p.sheet && !p.cart) {
            ui.back(site)
            p = ui.page(site)
        }
        val shop = item.optString("shop").ifBlank { fallback }.ifBlank {
            if (p.cart) run.sourceShop.takeIf { site == source }.orEmpty()
            else p.cells.map { it.label }.filter { ComparePage.shopName.matches(it) }.distinct().singleOrNull().orEmpty()
        }
        if (site == source && shop.isNotBlank()) run.sourceShop = shop
        val row = CartTarget(shop,item.getString("item"),item.specs(),run.qty)
        if (!p.cart && !p.headedCart) {
            if (!ui.act(site,p,ReadAction.CART)) return null to "没找到购物车入口"
            p = ui.waitPage(site) { it.cart || it.headedCart }
        }
        if (shop.isBlank() || row.item.isBlank()) return null to "没确认店铺或商品标识"
        val stable = StableQuote()
        var note = "合计待核"
        for (i in 0..11) {
            if (!p.cart && !p.headedCart) throw CompareHold("请回到"+site.title+"购物车")
            val read = ui.readCart(site,p,row)
            stable.accept(read,System.currentTimeMillis())?.let { price ->
                log("quote ${site.code} ${price.cents} qty=${row.qty} frame=${p.frame}")
                return price to ""
            }
            note = read.note.ifBlank { "合计待核" }
            if (read.note.startsWith("车里有")) break
            if (read.note == "请只勾选这件商品") throw CompareHold("请在${site.title}只勾选这件商品后继续")
            if (read.note == "还没确认车里有没有" && !ui.act(site,p,ReadAction.FORWARD)) break
            delay(550)
            p = ui.page(site)
        }
        return null to note
    }
}
