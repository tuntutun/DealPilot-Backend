package com.dealpilot.mobile

import kotlinx.coroutines.*
import org.json.JSONArray
import org.json.JSONObject

internal fun JSONObject.rankFailure()=opt("ok")==false &&
    optString("error")=="model" && optString("issue") in setOf("schema","invalid_json") &&
    opt("retryRank") is Boolean && !has("result") && !has("nextAction") &&
    optInt("calls")>0 && optString("requestId").isNotBlank()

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

    protected data class Decision(val result:JSONObject,val readAgain:Boolean=false,val pickerTrace:JSONObject?=null)

    protected suspend fun turn(stage:String,context:JSONObject,images:List<String>,allowRead:Boolean?):Decision {
        val step=run.step
        val revision=run.revision
        val key=stage to (run.candidate?.getInt("id") ?: 0)
        val planned=run.toolPlan && allowRead!=null
        // Leave room for the follow-up model turn. Keep the same task-wide limits.
        val limit=run.stageLimit(stage)
        val offered=allowRead==true && key !in run.observations && run.calls<limit-1 && run.clock.remaining>24000
        if (stage=="sku_view") {
            if (!run.canReadPicker) throw CompareExit("剩余次数不足以复核规格和购物车，未继续点击")
        } else if (run.calls>=limit) throw CompareExit("本阶段识别次数已用完，未继续操作")
        val started=System.nanoTime()
        val payload=run.token().put("stage",stage).put("context",context).put("crops",JSONArray(images))
        if (run.cartVision) payload.put("cartVision",1)
        if (planned) payload.put("toolPlan",1).put("allowRead",offered)
        val priorCalls=run.calls
        var answer=request("compare_vision",payload)
        if (stage=="rank" && planned && run.cartVision && answer.rankFailure()) {
            // No page action or candidate ID is consumed by a format correction.
            ui.validateDecision(key,step,revision,"INSPECT",false,false)
            val used=answer.getInt("calls")
            if (used!=priorCalls+1 || used<run.calls || used>=limit || run.clock.remaining<=24000 ||
                !answer.getBoolean("retryRank"))
                throw CompareExit(target.title+"候选排序未通过校验，未打开商品")
            run.calls=used
            log("rank_invalid issue="+answer.optString("issue")+" retry=1")
            status("正在重新核对"+target.title+"候选商品")
            answer=request("compare_vision",payload)
            if (answer.optInt("calls")!=used+1 || answer.opt("ok")!=true || answer.has("retryRank"))
                throw CompareExit(target.title+"候选排序仍不完整，未打开商品")
        }
        run.calls = answer.getInt("calls")
        if (stage=="sku_view") run.recordPickerRead(answer)
        val elapsed=(System.nanoTime()-started)/1_000_000
        log("model $stage ${answer.optString("requestId")} calls=${run.calls} requestMs=$elapsed "+
            "providerMs="+answer.optLong("providerMs",-1)+" images="+images.size)
        if (stage=="panel" && planned && run.cartVision && answer.has("retryPanel")) {
            ui.validateDecision(key,step,revision,"EVALUATE",false,false)
            val field=answer.optString("field").takeIf { it.matches(Regex("[a-zA-Z]{1,32}")) } ?: "structure"
            log("panel_invalid field=$field retry="+answer.optBoolean("retryPanel"))
            if (!answer.optBoolean("retryPanel") || key in run.observations || run.calls>=run.callLimit)
                throw CompareHold("本件规格结果仍不完整，请核对后继续","panel_unresolved")
            run.observations.add(key)
            return Decision(answer,true)
        }
        val retry=stage=="selection" && answer.optBoolean("retrySelection")
        if (planned) {
            val action=answer.optString("nextAction")
            if (action=="RECAPTURE" && (context.opt("checkOcclusion")!=true ||
                    answer.opt("ok")!=true || answer.has("result") || run.calls!=priorCalls+1))
                throw CompareHold("京东商品遮挡状态未确认，未打开商品","rank_obscured")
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
        return Decision(answer.getJSONObject("result"),pickerTrace=answer.optJSONObject("pickerTrace"))
    }

    /** Re-nominate a selected row after back, without navigation or opening any controls. */
    protected suspend fun checkReturnedSource(frame:CartFrame):CartFocus? {
        if (!run.returnCheck || run.step!=CompareStep.CART_SOURCE || run.clock.onTarget ||
            run.calls>=run.stageLimit("cart_locate") || !run.cartRead.returning(source)) return null
        val revision=run.revision
        val page=ui.readCartEntry(source,log)
        if (page.pkg!=source.pkg || page.window!=frame.page.window || !page.isCartSurface() ||
            page.sheet || page.detail || page.protected || page.blocked) return null
        status("正在重新定位"+source.title+"原勾选行，不再打开规格")
        val (scene,decision)=run.observeCurrent(page) {
            val scene=ui.cartScene(source,page)
            val context=scene.context(1).put("returnCheck",true)
            scene to model("cart_locate",context,listOf(ui.encode(scene.photo)))
        } ?: return null
        if (revision!=run.revision || run.pause.isNotBlank() || run.interrupted ||
            run.step!=CompareStep.CART_SOURCE || run.current!=source || !run.cartRead.returning(source) ||
            scene.window!=page.window || scene.site!=source) return null
        val focus=scene.choice(decision,rowRead=true,returnCheck=true)
        log("cart_return action="+decision.optString("action")+" bound="+(focus!=null)+" frame="+page.frame)
        return focus
    }

    protected suspend fun cartSelection(site: Store): CartEvidence {
        if (ui.pendingCartRead(site)) return ui.cartEvidence(site,status)
        var page=cartEntry(site)
        if (!run.cartVision || site==target && run.calls>=run.callLimit-1) {
            run.cartRead.focus=null
            return ui.cartEvidence(site,status,page)
        }
        val rev=run.revision
        val rowRead=run.rowRead && site!=target
        var issue="unclear"
        for (attempt in 1..2) {
            if (run.calls>=run.callLimit-1) break
            status("正在看"+site.title+"购物车，区分店铺和勾选商品")
            run.cartRead.focus=null
            val look=run.observeCurrent(page) {
                val scene=ui.cartScene(site,page)
                scene to model("cart_locate",scene.context(attempt,rowRead),listOf(ui.encode(scene.photo)))
            }
            if (look==null) {
                issue="scroll"
                if (attempt==1) page=cartEntry(site,ui.next(site))
                continue
            }
            val (scene,output)=look
            if (run.revision!=rev || run.pause.isNotBlank() || site!=run.current || run.interrupted ||
                scene.window!=page.window || scene.site!=site)
                throw CompareHold("购物车已切换，请重新核对","focus_stale")
            val action=output.optString("action")
            val focus=scene.choice(output,rowRead)
            log("cart_vision attempt=$attempt action=$action bound="+(focus!=null)+" frame="+page.frame)
            if (action=="STOP") throw CompareHold("请只勾选本次要比的一行商品","cart_multiple")
            if (focus!=null) {
                run.cartRead.focus=focus
                try {
                    // The input screenshot predates a network round trip. Reacquire locally.
                    return ui.cartEvidence(site,status,null)
                } catch (e:CompareHold) {
                    if (!e.observation.startsWith("focus_") || ui.pendingCartRead(site)) throw e
                    issue=e.observation
                    log("cart_vision reobserve reason=$issue")
                }
            }
            if (attempt==1 && run.calls<run.callLimit-1) page=cartEntry(site,ui.next(site))
        }
        throw CompareHold(when(issue) {
            "focus_arrow" -> "已找到商品，规格入口位置变化，请露出当前选项"
            else -> "没能确认唯一勾选的商品和已选规格，请让该行完整显示"
        },"cart_vision_$issue")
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
            if (evidence.panelPhotos.isNotEmpty()) put("panelPages",evidence.panelPhotos.size)
            if (evidence.row.summaryOnly) put("rowOnly",true)
            if (evidence.detailTitles.isNotEmpty()) put("detailTitles",JSONArray(evidence.detailTitles))
        }

    /** One selection turn while the source sheet is open. Only DONE is a selection. */
    protected suspend fun judgeSheet(evidence:CartEvidence, choices:List<String>):SheetStep {
        run.reference=ui.encode(evidence.rowPhoto)
        val context=cartContext(evidence).put("sheetActions",true).put("sheetChoices",JSONArray(choices))
        status("正在看"+source.title+"规格面板 · 底部结算"+evidence.row.qty+"件")
        val decision=turn("selection",context,listOf(run.reference)+panelImages(evidence),null)
        if (decision.readAgain) {
            log("sheet_action fallback")
            return SheetStep.Fallback
        }
        val result=decision.result
        val action=result.optString("sheetAction")
        log("sheet_action action="+action.ifBlank { "DONE" }+" pages="+maxOf(1,evidence.panelPhotos.size)+
            " choices="+choices.joinToString("/")+" reason="+result.optString("sheetReason").take(60))
        return when (action) {
            "" -> SheetStep.Done(result)
            "SCROLL" -> if ("SCROLL" in choices) SheetStep.Scroll else SheetStep.Stop("规格面板太长，请手动核对已选规格后继续","sheet_scroll_limit")
            "WAIT" -> if ("WAIT" in choices) SheetStep.Wait else SheetStep.Stop("规格面板一直没有加载好，请核对后继续","sheet_wait_limit")
            "NOT_SHEET" -> SheetStep.Stop("当前不是该商品的规格面板，请核对后继续","sheet_not_found")
            else -> SheetStep.Stop("没能看清已选规格，请核对规格面板后继续","sheet_unclear")
        }
    }

    /** One selection turn on the source row before any sheet is opened. Only DONE is a selection. */
    protected suspend fun judgeRow(evidence:CartEvidence, choices:List<String>):SheetStep {
        run.reference=ui.encode(evidence.rowPhoto)
        val context=cartContext(evidence).put("rowActions",true).put("rowChoices",JSONArray(choices))
        status("正在看"+source.title+"购物车行内规格 · 底部结算"+evidence.row.qty+"件")
        val decision=turn("selection",context,listOf(run.reference)+panelImages(evidence),null)
        if (decision.readAgain) {
            log("row_action fallback")
            return SheetStep.Fallback
        }
        val result=decision.result
        val action=result.optString("rowAction")
        log("row_action action="+action.ifBlank { "DONE" }+" choices="+choices.joinToString("/")+
            " reason="+result.optString("rowReason").take(60))
        return when (action) {
            "" -> SheetStep.Done(result)
            "OPEN_SPEC" -> if ("OPEN_SPEC" in choices) SheetStep.OpenSheet
                else SheetStep.Stop("没能从购物车行读清已选规格，请核对后继续","row_unclear")
            else -> SheetStep.Stop("没能从购物车行读清已选规格，请核对后继续","row_unclear")
        }
    }

    protected fun panelImages(evidence:CartEvidence)=
        evidence.panelPhotos.ifEmpty { listOf(evidence.sheetPhoto) }.map(ui::encode)

    protected fun detailImages(evidence:CartEvidence):List<String> =
        evidence.detailPhoto?.takeIf { evidence.detailTitles.isNotEmpty() }?.let { listOf(ui.encode(it)) }.orEmpty()

    protected fun verifySelection(item: JSONObject, evidence: CartEvidence) {
        if (item.optString("origin")!="selected" || item.specs().isEmpty() || item.optString("item").isBlank() ||
            item.optInt("qty")!=evidence.row.qty || run.legacySpecConflict(evidence.selected,item.specs()) ||
            run.legacySpecConflict(listOf(evidence.row.sku),item.specs()))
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
            if (read.note=="底部结算件数与目标不一致") break
            if (read.note == "请只勾选这件商品") throw CompareHold("请在${site.title}只勾选这件商品后继续")
            if (read.note == "还没确认车里有没有" && !ui.act(site,p,ReadAction.FORWARD)) break
            delay(550)
            p = ui.page(site)
        }
        return null to note
    }
}
