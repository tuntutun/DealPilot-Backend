package com.dealpilot.mobile

import kotlinx.coroutines.*
import kotlinx.coroutines.sync.withLock
import org.json.JSONArray
import org.json.JSONObject

internal typealias CompareHarness = MainComparisonAgent

/** Owns the original selection. Only the destination agent receives control after OPEN. */
internal class MainComparisonAgent(run:CompareRun, ui:ComparePort, request:suspend (String,JSONObject)->JSONObject,
                                  status:(String)->Unit, log:(String)->Unit):
    ComparisonAgent(ComparisonSession(run,ui,request,status,log)) {
    private val platform=when (target) {
        Store.JD -> JdReproductionAgent(session)
        Store.TB,Store.TM -> TaobaoReproductionAgent(session)
    }

    suspend fun execute():String = run.execution.withLock { drive() }

    private suspend fun drive():String {
        while (true) {
            currentCoroutineContext().ensureActive()
            when (run.step) {
            CompareStep.START -> {
                val permission=run.replay
                val start=run.token().put("source",source.code).put("target",target.code)
                    .put("enabled",true).put("installed",true)
                    .put("mode",if (permission!=null) "cartReplay" else if (run.cartMode) "cartSku" else "detail")
                if (permission!=null) start.put("observeCart",true).put("add",permission.add).put("check",permission.check)
                    .put("reviewed",permission.reviewed).put("pickerReadBudget",PICKER_READ_BUDGET).put("cartFlow",1).put("panelScan",1)
                    .put("imageMatch",1).put("visionPicker",1)
                run.capabilities(request("start_compare",start))
                run.accepted = true
                if (permission!=null && permission.reviewed.isNotEmpty()) permission.journal.clear(permission.reviewed)
                run.step = if (run.cartMode) CompareStep.CART_SOURCE else CompareStep.READ
                log("accepted")
                if (permission!=null) log("picker mode="+if (run.visionPicker) "vision" else "legacy")
                log("agent source site="+source.code)
            }
            CompareStep.CART_SOURCE -> {
                run.cartRead.judge = if (run.sheetActions) this::judgeSheet else null
                run.cartRead.rowJudge = if (run.rowRead) this::judgeRow else null
                run.cartRead.returnJudge = if (run.returnCheck) this::checkReturnedSource else null
                var evidence = try { cartSelection(source) } finally {
                    run.cartRead.judge=null
                    run.cartRead.rowJudge=null
                    run.cartRead.returnJudge=null
                }
                val row = evidence.row
                suspend fun identify():JSONObject {
                    run.reference = ui.encode(evidence.rowPhoto)
                    val images=listOf(run.reference)+panelImages(evidence)
                    status("正在核对"+source.title+"商品和已选规格 · 底部结算"+row.qty+"件")
                    return turn("selection",cartContext(evidence),images,false).result
                }
                // Selected while the sheet was open (sheetActions); otherwise ask now as before.
                var selected=evidence.selection ?: identify()
                if (selected.optBoolean("retrySelection") && run.replay!=null) {
                    log("selection retry issue="+selected.optString("issue")+" field="+selected.optString("field"))
                    if (run.cartFlow && selected.has("missingSpec")) {
                        status("正在补读来源商品的"+selected.getString("missingSpec"))
                        // Reacquire the same checked row. A newly visible arrow lets
                        // cartSelection read the actual options instead of the summary.
                        val fresh=cartSelection(source)
                        if (!row.sameProduct(fresh.row))
                            throw CompareHold("补读时勾选的商品、规格或件数已变，请重新核对","row_changed",true)
                        evidence=fresh
                        log("selection supplement summaryOnly="+fresh.row.summaryOnly)
                    }
                    selected=identify()
                    if (selected.has("missingSpec"))
                        throw CompareHold("请在"+source.title+"购物车露出已选的"+selected.getString("missingSpec")+"后继续","source_missing",true)
                    if (selected.optBoolean("retrySelection")) throw CompareExit("再次识别仍无法确认商品，请核实原购物车")
                }
                verifySelection(selected,evidence)
                if (run.replay!=null && selected.optString("query").isBlank())
                    throw CompareExit("未能生成搜索词，请核对原商品后重比")
                val stamp = listOf(row.shop,row.title,row.sku).joinToString("|") { it.keyText() }
                run.resumeSelection?.let { saved ->
                    if (!sameSelection(saved,JSONObject(selected.toString()).put("rowStamp",stamp)))
                        throw CompareHold("已选商品、规格或件数变了，请核对原商品或结束后再比")
                    run.resumeSelection=null
                }
                run.replay?.identified=selected.hasSourceIdentity()
                log("identity known="+selected.optBoolean("modelKnown")+" style="+selected.optBoolean("styleConfirmed")+
                    " queryChars="+selected.optString("query").length)
                run.rowStamp = stamp
                run.selection = selected
                run.cartRow = evidence.row
                log("saved source specs="+selected.specs().size+" qty="+row.qty)
                run.step = CompareStep.CART_SOURCE_TOTAL
            }
            CompareStep.CART_SOURCE_TOTAL -> {
                status("${source.title}已选 · ${run.itemText}\n正在核对购物车合计")
                run.first = cartPrice(source,run.selection!!)
                run.firstNote = if (run.first==null) "未读到稳定合计" else ""
                if (run.first==null) run.replay?.priceVerified=false
                log("source total")
                run.step = if (run.replay!=null) CompareStep.CONFIRM_SOURCE else CompareStep.OPEN
                if (run.advanceVerifiedSource()) {
                    log("source_verified target="+target.code)
                    run.event("progress","原购物车已核实，去"+target.title+"搜索")
                }
            }
            CompareStep.CONFIRM_SOURCE -> throw CompareHold(run.confirmationText,"confirm_source")
            CompareStep.READ -> {
                status("正在读${source.title}的商品和已选规格")
                val p = ui.page(source)
                val read = ui.product(source,p)
                val selected = p.selected.ifEmpty { if (run.reselected) emptyList() else run.memory }
                val qty = p.qty.takeIf { it>0 } ?: run.memoryQty.takeIf { p.selected.isEmpty() && !run.reselected } ?: 0
                run.reference = ui.encode(read.crop)
                val context = JSONObject().put("selected",JSONArray(selected)).put("qty",qty)
                    .put("visible",JSONArray(read.words))
                val selection = model("selection",context,listOf(run.reference))
                if (CompareResult.conflicts(selected,selection.specs())) throw CompareHold("请重新确认已选尺码")
                val latest = ui.page(source)
                if (latest.identity != p.identity || latest.selected != p.selected || latest.qty != p.qty)
                    throw CompareHold("已选商品有变化，请按当前选择重比")
                run.selection = selection
                run.step = CompareStep.SOURCE_CART
            }
            CompareStep.SOURCE_CART -> {
                status("核对${source.title}购物车 · "+run.itemText)
                val selected = run.selection!!
                val result = quote(source,selected,selected.optString("shop"))
                run.first = result.first
                run.firstNote = result.second
                run.step = CompareStep.OPEN
            }
            CompareStep.OPEN -> {
                if (run.replay!=null && run.brief==null) {
                    run.step=CompareStep.CONFIRM_SOURCE
                    continue
                }
                if (!run.clock.onTarget) {
                    run.clock.switch()
                    run.revision++
                    val before=System.nanoTime()
                    log("target control begin")
                    request("compare_control",run.token().put("action","target").put("checkpoint",run.checkpoint()))
                    log("target control ms="+(System.nanoTime()-before)/1000000)
                }
                val product=run.brief ?: SourceProduct.from(run)
                run.brief=product
                log("handoff from="+source.code+" to="+target.code+" revision="+product.revision+" priced="+(product.quote!=null))
                platform.start()
            }
            else -> platform.executeStep()?.let { return it }
            }
        }
    }
}
