package com.dealpilot.mobile

import org.json.JSONArray
import org.json.JSONObject
import java.util.UUID

internal interface ReplayJournal {
    fun previouslyAdded(run:CompareRun):Boolean=false
    fun store(operation: String, site: Store, kind: String): Boolean
    fun clear(operation: String)
}

internal class CartReplay(add: String, check: Boolean, val journal: ReplayJournal, val reviewed: String = "",
                          val oneTap: Boolean = false) {
    var add=add
        private set
    var check=check
        private set
    /** Only after the server confirmed the user's own tap on 「允许自动加购」 after a cold resume. */
    fun reauthorize() {
        require(add=="off")
        add="near"
        check=true
    }
    companion object {
        // Only a fresh tap on the labelled start action opts into this policy.
        fun start(journal: ReplayJournal, reviewed: String) =
            CartReplay("near", true, journal, reviewed, oneTap = true)
    }
    val cartArrival=CartArrival()
    var visual:PickerRoute?=null
    var viaPicker=false
    var inPlace=false
    var targetFocus:CartRowFocus?=null
    var addIssued=false
    var landingReads=0
    var rowReads=0
    var dismissalSent=false
    var plainPicker=false
    var priorReview=false
    var pickerPending=false
    fun pickerSent() {
        pickerPending=true
        note="已点加购入口，结果待核"
    }
    fun sheetSeen() {
        if (pickerPending) note="已展开规格，尚未确认加购"
        pickerPending=false
    }
    var pickerRequirement:String?=null
    var pickerWindow:Int?=null
    var replanOptions=false
    var identified = false
    var priceVerified = true
    var plan: JSONObject? = null
    var labels = listOf<String>()
    var window = -1
    var proof: DetailProof? = null
    var locked = false
    var pending = ""
    var kind = ""
    var outcome = ""
    var marked = false
    var markTried = false
    var note = "未加购"
    val near get() = plan?.let {
        it.optString("match")!="same" || !it.optBoolean("equivalent") || it.optString("specGap").isNotBlank()
    } ?: true
    val verified get() = identified && priceVerified && plan?.optBoolean("needsEvidence") == false
    val canAdd get() = verified && (add=="near" || add=="same" && !near)
    fun target(qty: Int): CartTarget {
        val p = requireNotNull(plan)
        return CartTarget(p.getString("shop"),p.getString("item"),p.specs(),qty)
    }
    fun status() = note + when {
        marked -> " · 已勾选目标商品"
        kind=="check" && pending.isNotEmpty() -> " · 勾选待确认"
        else -> ""
    }
}

internal data class CartMark(val row: SkuRow, val box: Box, val checked: Boolean,
                             val focus:CartRowFocus?=null, val visualStamp:Long?=null)
internal data class Inventory(val mark: CartMark?, val selected: Int?, val absent: Boolean = false)
internal data class DetailProof(val window: Int, val shop: String, val item: String)
internal data class ReplaySheet(val window: Int, val shop: String, val item: String, val options: List<String>,
                                val selected: List<String>, val qty: Int, val add: Box, val proof: DetailProof?,
                                val fromPicker:Boolean=false,val visual:PickerFrame?=null)

/** Final confirmation and check operations use a single-use permit. */
internal interface ReplayPort {
    suspend fun inventory(site: Store, target: CartTarget): Inventory = error("inventory")
    suspend fun addLanding(site:Store):AddLanding?=null
    suspend fun dismissAddSuccess(site:Store,old:AddLanding,guard:()->Unit):Boolean=false
    suspend fun targetScene(site:Store):CartScene?=null
    suspend fun bindTarget(site:Store,target:CartTarget,focus:CartRowFocus):Inventory?=null
    suspend fun addOne(site: Store, target: CartTarget, sheet: ReplaySheet): Boolean = error("add")
    suspend fun checkOne(site: Store, target: CartTarget, mark: CartMark): Boolean = error("check")
}

internal class ReplayEngine(private val r: CompareRun, private val ui: ComparePort,
        private val request: suspend (String,JSONObject) -> JSONObject,
        private val status: (String)->Unit, private val log: (String)->Unit) {
    private val site get() = r.target
    private val replay get() = requireNotNull(r.replay)
    private val wanted get() = replay.target(r.qty)

    private fun bound(action: String) = r.token().put("action",action).put("target",site.code)
        .put("operation",replay.pending).put("kind",replay.kind)
        .put("candidate",r.candidate!!.getInt("id")).put("qty",r.qty)

    private suspend fun receipt(outcome: String) {
        replay.outcome = outcome
        val answer=request("compare_control",bound("receipt").put("outcome",outcome))
        if (answer.optString("operation")!=replay.pending) throw CompareExit("操作回执不符，请先查看购物车")
        log("receipt "+replay.kind+" "+outcome+" "+replay.pending)
        replay.journal.clear(replay.pending)
        replay.pending = ""
        replay.outcome = ""
    }

    private suspend fun once(kind: String, audit: String = "", send: suspend ()->Boolean) {
        if (replay.pending.isNotBlank() || kind=="add" && (!replay.canAdd || replay.locked) ||
            kind=="check" && (!replay.verified || !replay.check || replay.markTried)) throw CompareExit("已停止重复操作")
        val id=UUID.randomUUID().toString().replace("-","")
        if (!replay.journal.store(id,site,kind)) throw CompareExit("未能保存操作记录，已停止")
        replay.locked=true
        replay.pending=id
        replay.kind=kind
        if (kind=="check") replay.markTried=true
        // Set the resume point BEFORE the network round trip. Cancellation is never a retry.
        r.step=CompareStep.RECONCILE
        log("prepare $kind $id")
        val grant=request("compare_control",bound("prepare").put("audit",audit))
        if (grant.optString("operation")!=id) throw CompareExit("操作授权未确认")
        if (kind=="add") {
            replay.addIssued=true
            replay.note="加购待确认"
        }
        r.written=true
        log("dispatch $kind $id")
        if (!send()) {
            if (kind=="add") replay.note="未加购"
            receipt("unsent")
            throw CompareExit("页面已变化，未发送"+if (kind=="add") "加购" else "勾选")
        }
        log("sent $kind $id")
    }

    private fun isCart(p: ComparePage) = p.isCartSurface()

    private suspend fun openCart(page:ComparePage,node:JSONObject):Boolean {
        val accepted=ui.openCart(site,page,node) {
            // Persist the receipt before dispatch waits for Android's animation.
            replay.cartArrival.sent(site,page.window,r.visit.uptime?.invoke() ?: 0L)
        }
        if (!accepted) {
            // A stale toolbar can have disappeared because the cart opened by itself.
            val now=ui.readCartEntry(site,log)
            return now.isCartSurface() && !now.sheet
        }
        ui.awaitCart(site)
        return true
    }

    private suspend fun cart() {
        if (replay.cartArrival.sent) {
            log("cart_entry resume_after_dispatch")
            ui.awaitCart(site)
            return
        }
        val route=replay.visual
        if (route!=null && r.step==CompareStep.INVENTORY) {
            val now=ui.page(site)
            if (!isCart(now) && now.window==route.chosen.page.window) {
                val visible=ui.readPicker(site,now)
                if (visible!=null && (if (r.visionPicker) route.chosen.sameVisionContent(visible) else route.chosen.sameView(visible))) {
                    log("cart_entry close_visual_sheet window="+now.window)
                    ui.back(site)
                } else if (!now.detail || !now.belongs(wanted)) {
                    throw CompareHold("请核对当前规格窗，未返回其他页面")
                }
            }
        }
        var p=ui.readCartEntry(site,log)
        if (isCart(p)) return
        if (p.sheet && !p.inlineSpecs) {
            if (!p.sheetCanClose || p.window!=replay.window || !r.visit.panelSent && !p.explicitSheet) {
                log("cart_entry ambiguous_sheet window="+p.window)
                throw CompareHold("无法确认规格面板是否展开，未执行返回。请露出购物车入口后继续","cart_sheet_uncertain")
            }
            log("cart_entry close_sheet window="+p.window)
            ui.closeCartSheet(site,p)
            p=ui.waitPage(site) { !it.sheet || it.inlineSpecs }
        } else if (p.inlineSpecs) {
            log("cart_entry inline window="+p.window)
        }
        if (isCart(p)) return
        if (p.resultsHeader)
            throw CompareHold("当前是搜索列表，请回到刚才的商品再继续","cart_entry_results")
        if (site==Store.JD) {
            val origin=p.identity
            // The first frame after closing a sheet often lacks its toolbar.
            // Observe again only before dispatch, never repeat a sent click.
            for (attempt in 1..3) {
                if (isCart(p)) return
                if (p.identity!=origin || p.pkg!=site.pkg || p.sheet && !p.inlineSpecs || p.protected || p.blocked ||
                    ComparePopup.modal(p) || !p.state.optBoolean("screenReady")) break
                val node=p.find(ReadAction.CART)
                log("jd_cart_entry read=$attempt available=${node!=null} window=${p.window}")
                if (node!=null) {
                    if (!openCart(p,node)) break
                    return
                }
                if (attempt<3) p=ui.next(site)
            }
            throw CompareHold("未能自动打开京东购物车，请打开后继续","jd_cart_entry")
        }
        val node=p.find(ReadAction.CART)
        if (node==null || !openCart(p,node)) throw CompareHold("请打开${site.title}购物车后继续")
    }

    // A plain toolbar tap can add a default SKU. Never synthesize an approved
    // panel plan from that outcome, even if the expected item is in the cart.
    suspend fun inspectPriorEntry():Nothing {
        // A plain add entry may submit the default SKU before a panel appears.
        // There is no approved plan yet. Open the cart for review, never check a row.
        replay.priorReview=true
        replay.locked=true
        replay.note="已拦截同款重复加购，请核对购物车"
        r.step=CompareStep.INVENTORY
        status("同款近期已发出过加购，正在打开"+site.title+"购物车")
        log("prior_add before_plain_entry")
        cart()
        throw CompareExit(replay.note)
    }

    suspend fun inspectPickerOutcome():Nothing {
        check(replay.pickerPending)
        replay.locked=true
        r.written=true
        r.step=CompareStep.RECONCILE
        r.visit.cancelLanding()
        replay.note="已点加购入口，未确认规格，不再加购"
        status("未看到规格窗，正在查"+site.title+"购物车，不会再点加购")
        log("picker_outcome cart_only")
        cart()
        val source=requireNotNull(r.brief)
        val listing=r.cards.values.elementAt(requireNotNull(r.candidate).getInt("id")-1).listing
        val target=replay.plan?.let { wanted } ?: CartTarget(listing.shop,listing.title,source.specs,r.qty)
        val found=target.shop.isNotBlank() && target.item.isNotBlank() && target.specs.isNotEmpty() &&
            ui.inventory(site,target).mark!=null
        log("picker_outcome found=$found")
        replay.note=if (found) "购物车已有匹配商品，未重复加购" else "未确认入车结果，请核对购物车"
        throw CompareExit(replay.note)
    }

    suspend fun pickerLanding():ComparePage {
        val p=try {
            ui.waitPage(site) {
                SkuEntry.directResult(it) || SkuEntry.opened(it) || ComparePopup.blocking(it)
            }
        } catch (e:CompareHold) {
            if (e.observation=="wait_timeout" && replay.pickerPending) inspectPickerOutcome()
            throw e
        }
        if (SkuEntry.directResult(p) && replay.pickerPending) inspectPickerOutcome()
        return p
    }

    private suspend fun inventory():Inventory {
        val previous=replay.targetFocus
        if (previous!=null) {
            ui.bindTarget(site,wanted,previous)?.let { return it }
            replay.targetFocus=null
        }
        if (r.postAddVision && replay.kind=="add" && replay.pending.isNotEmpty()) {
            status("正在核对"+site.title+"购物车里的店铺、商品和规格")
            return readAddedRow(r,ui,site,wanted,replay.pending,request,log).also {
                replay.targetFocus=it.mark?.focus
            }
        }
        try {
            return ui.inventory(site,wanted)
        } catch (e:CompareHold) {
            if (!r.cartFlow || !e.observation.startsWith(site.code+"_inventory_") ||
                r.calls>=r.stageLimit("cart_row")) throw e
            val scene=ui.targetScene(site) ?: throw e
            val revision=r.revision
            status("正在用截图定位"+site.title+"购物车的目标商品")
            val answer=request("compare_vision",r.token().put("cartVision",1).put("stage","cart_row")
                .put("context",scene.context(1)).put("crops",JSONArray(listOf(ui.encode(scene.photo)))))
            r.calls=answer.getInt("calls")
            if (r.revision!=revision || r.interrupted || r.pause.isNotEmpty() || scene.site!=site) throw e
            val focus=scene.targetChoice(answer.getJSONObject("result"),wanted)
            log("model cart_row calls="+r.calls+" located="+(focus!=null))
            val read=focus?.let { ui.bindTarget(site,wanted,it) } ?: throw e
            replay.targetFocus=focus
            log("inventory resolved evidence=cart_row")
            return read
        }
    }

    suspend fun inspect() {
        if (replay.priorReview) inspectPriorEntry()
        val after = r.step==CompareStep.RECONCILE
        status(when {
            after -> "回到${site.title}购物车核对商品和件数"
            replay.plan?.optBoolean("needsEvidence")==true -> "规格待核实，正在查${site.title}购物车，不加购、不勾选"
            else -> "正在查${site.title}购物车，已有的商品不重复加"
        })
        if (replay.outcome.isNotEmpty()) {
            val observed=replay.outcome=="observed"
            receipt(replay.outcome)
            if (!observed) throw CompareExit("操作未完成，请查看购物车")
        }
        if (replay.pending.isNotBlank() && replay.kind=="add" && !replay.cartArrival.sent) {
            val landing=if (r.postAddVision) {
                status("正在核对"+site.title+"加购后的页面，不会重复加购")
                resolveAddLanding(r,ui,request,log)
            } else ui.readCartEntry(site,log)
            if (landing.addFailed()) {
                replay.note="加购失败"
                receipt("failed")
                throw CompareExit("加购失败，未重试")
            }
            if (r.postAddVision) {
                if (!isCart(landing)) {
                    val node=landing.find(ReadAction.CART)
                    if (node==null || !openCart(landing,node)) throw pendingAddHold(site)
                }
            } else cart()
        } else cart()
        val read=inventory()
        val mark=read.mark
        if (mark==null) {
            if (after || replay.locked)
                throw CompareHold("还没看到${site.title}目标商品，请核对购物车后继续，不会再加一次")
            if (!read.absent) throw CompareHold("还没确认车里有没有，请让目标行或完整购物车可见后继续")
            if (!replay.verified) {
                val reason=when {
                    !replay.identified -> "原商品身份待核"
                    !replay.priceVerified -> "原购物车未核价"
                    else -> "规格仍待确认"
                }
                log("add blocked identified="+replay.identified+" priced="+replay.priceVerified+
                    " needsEvidence="+replay.plan?.optBoolean("needsEvidence"))
                replay.note="仅供参考，未加购或勾选"
                throw CompareHold(reason+"，请核对"+wanted.item+" "+wanted.specs.joinToString(" ")+"，不会自动加购或勾选")
            }
            if (r.cartFlow) throw CompareHold("购物车中尚未确认这件商品，当前授权不允许加购")
            r.step=CompareStep.RESTORE
            return
        }
        // Before a row is checked, checkout reports zero, never its item count.
        // Never adjust an existing cart line or use an OCR chip to authorize a quote.
        if (mark.checked && (read.selected!=r.qty || mark.row.qty!=read.selected))
            throw CompareHold("请在${site.title}只勾选目标商品，底部结算应为${r.qty}件。未改数量","cart_checkout_count")
        if (replay.pending.isNotEmpty()) {
            if (replay.kind=="add" && !wanted.matches(listOf(mark.row.title,mark.row.sku)))
                throw CompareHold("加购待确认，请核对商品和规格，不会再次加购")
            if (replay.kind=="check" && !mark.checked) throw CompareHold("勾选待确认，请只勾选目标商品后继续")
            receipt("observed")
            if (replay.kind=="add") {
                replay.note="已加购，合计待核"
                log("add_confirmed evidence=cart_row")
            } else replay.marked=true
        } else if (!after) replay.note="复用已有商品，未加购"
        if (!mark.checked) {
            if (read.selected!=0) throw CompareHold("请先确认其他商品未勾选，我不会改动其他行")
            if (!replay.verified || !replay.check || replay.markTried) throw CompareHold("请在${site.title}只勾选这件商品后继续")
            status("正在勾选${site.title}的目标商品")
            once("check") { ui.checkOne(site,wanted,mark) }
            return
        }
        r.step=CompareStep.CART_TARGET
    }

    private fun optionsChanged(reason:String):Nothing {
        if (r.cartVision && !replay.replanOptions && !r.written && !replay.locked && r.calls<=r.callLimit-3 &&
            r.step==CompareStep.RESTORE && r.clock.remaining>24000) throw OptionsChanged()
        throw CompareHold(reason+"，请核对本件后继续","option_unresolved")
    }

    internal class OptionsChanged:Exception()

    suspend fun applyOptions(p: ComparePage, labels: List<String>) {
        val done=mutableListOf<String>()
        for (label in labels) {
            val fresh=ui.page(site)
            if (p.identity!=fresh.identity || !fresh.sheet || fresh.cart) throw CompareHold("规格页已变化，请核对本件后继续")
            if (r.cartVision && !fresh.belongs(wanted)) throw CompareHold("商品已变化，未选规格","option_item")
            if (!fresh.chosen(label)) {
                val button=fresh.options().singleOrNull { fresh.label(it)==label } ?: optionsChanged("规格不可选")
                if (!ui.act(site,fresh,ReadAction.OPTION,button)) optionsChanged("规格已更新")
                log("sku_pick native=true sent=true")
            }
            done+=label
            val actual=ui.page(site)
            if (p.identity!=actual.identity || !actual.sheet || done.any { !actual.chosen(it) })
                optionsChanged("未确认所选规格")
        }
    }

    private suspend fun restoreVisual(route:PickerRoute) {
        if (!replay.canAdd || !replay.viaPicker || replay.locked)
            throw CompareExit("规格或授权未确认，未加购")
        if (r.panelScan && (!replay.inPlace || route.pages.isEmpty() || route.revision!=r.revision))
            PanelView.incomplete()
        val first=ui.next(site)
        if (SkuEntry.directResult(first) && replay.pickerPending) inspectPickerOutcome()
        var frame=ui.readPicker(site,first)
        if (frame==null || (if (r.visionPicker) !route.chosen.sameVisionSheet(frame) else !frame.panel)) {
            if (replay.pickerPending) inspectPickerOutcome()
            throw CompareHold("未能重新打开规格窗，未重复点击")
        }
        replay.sheetSeen()
        replay.pickerWindow=first.window
        replay.window=first.window
        // The current sheet has already been selected. Never replay old moves
        // or infer a selection by position after a scroll or a user pause.
        if (replay.inPlace) return auditVisual(route,frame)
        for (move in route.moves) {
            val current=requireNotNull(frame)
            if (current.unavailable && current.sku!=null && current.sku==route.chosen.sku)
                throw CompareHold("目标规格库存提示变化，请核对本件后继续","stock_unresolved")
            if (current.sameView(route.chosen)) break
            // Never blindly replay a stale position. The same selected SKU may be
            // preserved when returning, so skipped choices require another audit.
            if (move.label!=null && current.sku!=null && current.sku==route.chosen.sku) continue
            if (move.label!=null && current.options.none { it.label==move.label })
                throw CompareHold("刚才的规格已不可见，未选择替代项")
            if (!ui.movePicker(site,move.copy(before=current))) throw CompareHold("规格选项变化，未加购")
            kotlinx.coroutines.delay(680)
            frame=ui.readPicker(site,ui.next(site))
            if (frame==null || frame.page.window!=first.window || !frame.panel)
                throw CompareHold("未确认重新选择的规格")
        }
        auditVisual(route,requireNotNull(frame))
    }

    private suspend fun auditVisual(route:PickerRoute,observed:PickerFrame) {
        if (!observed.acceptsQuantity(r.qty))
            throw CompareHold("当前件数与原购物车不一致，未加购","picker_changed")
        if (r.visionPicker) {
            val chosen=route.chosen
            if (chosen.visionSelection.isEmpty() || !replay.inPlace || !replay.viaPicker ||
                route.revision!=r.revision || !chosen.sameVisionContent(observed))
                throw CompareHold("规格窗口已变化，请重新核对后继续","picker_changed")
            val button=observed.visionFooter()?.takeIf { r.visit.panelSent || SkuEntry.isAdd(it.label) }
                ?: throw CompareHold("未找到可确认的加购按钮，未点击","picker_changed")
            val fresh=observed.copy(visionSelection=chosen.visionSelection,footer=button)
            val sheet=ReplaySheet(fresh.page.window,wanted.shop,wanted.item,replay.labels,
                fresh.visionSelection,r.qty,button.rect,replay.proof,true,fresh)
            return audit(sheet,ProductRead(fresh.crop,fresh.words))
        }
        if (replay.inPlace && !route.chosen.sameView(observed))
            throw CompareHold("弹窗内已选项发生变化，未提交加购","picker_changed")
        // A reopened sheet needs a concrete SKU. The original, uninterrupted
        // sheet can also retain the observation of the same visible option.
        // The independent pre-add model must still confirm the live screen.
        val label=route.chosen.modelSelection?.takeIf { name ->
            (observed.sku!=null || replay.inPlace) && observed.sku==route.chosen.sku &&
                observed.options.singleOrNull { it.label==name }!=null
        }
        if (r.panelScan && !route.chosen.viewport.samePlace(observed.viewport)) log("panel_drift ignored "+route.chosen.drift(observed))
        val fresh=observed.copy(modelSelection=label,earlierSelections=route.chosen.earlierSelections)
        if (fresh.unavailable) throw CompareHold("目标规格库存提示变化，未加购，请核对本件后继续","stock_unresolved")
        if (route.chosen.sku!=null && fresh.sku!=route.chosen.sku)
            throw CompareHold("商品编号与选定的规格不一致，未加购")
        if (SkuEntry.opened(fresh.page)) {
            val native=fresh.page.binding(wanted,replay.labels,replay.proof,true)
            if (native!=null) return audit(native,ProductRead(fresh.crop,fresh.words))
        }
        val button=fresh.footer ?: throw CompareHold("没有看到明确的加入购物车按钮")
        if (fresh.evidence().isEmpty() || fresh.options.isEmpty() && fresh.earlierSelections.isEmpty() || !SkuEntry.isAdd(button.label)) throw CompareHold("未确认规格和加购按钮")
        val sheet=ReplaySheet(fresh.page.window,wanted.shop,wanted.item,replay.labels,
            fresh.evidence(),r.qty,button.rect,replay.proof,true,fresh)
        audit(sheet,ProductRead(fresh.crop,fresh.words))
    }

    suspend fun restore() {
        status("正在${site.title}选规格和${r.qty}${r.unit}")
        var p=ui.page(site)
        if (replay.inPlace) {
            if (p.window!=replay.window || isCart(p) || !replay.canAdd || replay.locked || r.written ||
                replay.pickerPending || p.protected || p.blocked)
                throw CompareHold("当前商品或规格窗已变化，未提交加购","picker_changed")
            if (replay.viaPicker) replay.pickerWindow=p.window
            replay.visual?.let { return restoreVisual(it) }
            if (!p.sheet || p.inlineSpecs) throw CompareHold("请回到刚才的规格窗，未重复点击加购入口")
        }
        if (isCart(p)) {
            ui.back(site)
            p=ui.page(site)
        }
        // A complete absence check belongs only to this visit. The eventual
        // write receipt needs a separate cart visit, even in the same app.
        if (!isCart(p)) replay.cartArrival.reset()
        val visual=replay.visual
        if (visual!=null && replay.pickerWindow!=null) {
            if (replay.pickerWindow!=p.window) throw CompareHold("规格窗口已变化，未重复点击")
            return restoreVisual(visual)
        }
        if (!replay.inPlace && (!replay.replanOptions || replay.pickerWindow!=p.window)) replay.pickerWindow=null
        if (replay.viaPicker && (visual!=null || !p.sheet || p.inlineSpecs)) {
            if (visual!=null && p.identity!=visual.detail.identity) throw CompareHold("返回的商品窗口已变化")
            if (!r.cartVision || !p.belongs(wanted)) throw CompareHold("请核对刚才的商品和店铺")
            replay.proof=p.detailProof(wanted)
            val requirement=replay.pickerRequirement
            if (requirement!=null && SkuEntry.probe(p).reason=="plain") {
                val fresh=ui.entryProduct(site,p).prompt
                if (fresh?.text!=requirement) throw CompareHold("原选规格提示已变化，未点击","picker_changed")
                p=p.withPrompt(fresh)
            }
            p=p.forPicker(replay.plainPicker && r.allowPlainPicker)
            val picker=SkuEntry.picker(p) ?: throw CompareHold("加购入口已变化，未重新打开","picker_changed")
            if (p.allowPlainPicker && !replay.canAdd)
                throw CompareExit("当前款式不在加购授权内，未再次点击")
            status("正在重新展开"+site.title+"规格")
            if (!ui.act(site,p,ReadAction.PANEL,picker)) throw CompareHold("规格入口已变化，未点击")
            if (visual!=null) {
                replay.pickerWindow=p.window
                return restoreVisual(visual)
            }
            p=if (replay.pickerPending) pickerLanding() else ui.waitPage(site,SkuEntry::opened)
            if (!SkuEntry.opened(p)) throw CompareHold("规格窗尚未确认，未重复点击","picker_pending")
            replay.sheetSeen()
            replay.pickerWindow=p.window
            log("picker restored window="+p.window)
        } else if (!p.sheet) {
            replay.proof=p.detailProof(wanted)
            if (!p.detail || !p.belongs(wanted) || !ui.act(site,p,ReadAction.PANEL))
                throw CompareHold("请回到${wanted.shop}的${wanted.item}，打开规格面板后继续")
            p=ui.waitPage(site) { it.sheet && !it.cart }
        }
        if (p.window!=replay.window && p.detailProof(wanted)==null && replay.proof?.window!=p.window || !p.belongs(wanted)) throw CompareHold("商品或店铺已变化，请回到刚才的规格面板")
        replay.window=p.window
        applyOptions(p,replay.labels)
        var current=ui.page(site)
        var changes=0
        while (current.qty!=r.qty) {
            if (!current.belongs(wanted) || current.window!=replay.window || current.qty==0 || changes++>=20)
                throw CompareHold("请在规格面板把件数调为${r.qty}后继续")
            val up=current.qty<r.qty
            val expected=current.qty+if (up) 1 else -1
            if (!ui.act(site,current,if (up) ReadAction.MORE else ReadAction.LESS))
                throw CompareHold("未找到数量按钮，请在规格面板选${r.qty}件后继续")
            current=ui.page(site)
            if (current.qty!=expected || !current.sheet || replay.labels.any { !current.chosen(it) })
                throw CompareHold("请核对当前规格和件数")
        }
        if (!replay.canAdd && r.canReallowAdd && replay.verified) {
            log("add blocked scope=off reason=resume")
            throw CompareHold("断线恢复后自动加购已关闭。规格和件数已选好，确认无误可点「允许自动加购并继续」","add_off_after_resume")
        }
        if (!replay.canAdd) {
            log("add blocked scope="+replay.add+" near="+replay.near+" verified="+replay.verified)
            replay.note="未自动加购"
            replay.locked=true
            r.step=CompareStep.RECONCILE
            val reason=if (!replay.priceVerified) "原购物车未核价，不自动加购或勾选" else if (!replay.identified) "原商品身份待核，请核实该候选" else if (replay.near) "近似款，"+replay.plan!!.getString("reason") else "规格和件数已选好"
            throw CompareHold("$reason。若接受，请手动加购后继续")
        }
        if (r.calls>=r.callLimit-1 || r.clock.remaining<12000) throw CompareExit("剩余识别次数或时间不足以复核，未加购")
        val fromPicker=replay.viaPicker && replay.pickerWindow==current.window
        val sheet=current.binding(wanted,replay.labels,replay.proof,fromPicker) ?: run {
            log("add blocked binding belongs="+current.belongs(wanted)+" sheet="+current.sheet+
                " selected="+replay.labels.all(current::chosen)+" qtyMatch="+(current.qty==r.qty)+
                " button="+(current.addButton(fromPicker)!=null)+" fromPicker="+fromPicker)
            throw CompareHold("请露出店名、商品、已选规格、件数和「加入购物车」按钮")
        }
        if (sheet.window!=replay.window) throw CompareHold("商品窗口已更换，未加购")
        audit(sheet,ui.product(site,current))
    }

    // A retry and a successful model reply must satisfy the same live binding.
    // The final gesture independently re-reads the controls with this audited quantity.
    private suspend fun stillSelected(sheet: ReplaySheet): Boolean {
        if (sheet.qty!=r.qty) return false
        val page=ui.page(site)
        val visual=sheet.visual ?: return page.binding(wanted,replay.labels,replay.proof,sheet.fromPicker)==sheet
        return ui.readPicker(site,page)?.let { visual.boundSubmit(it,sheet.qty) }!=null
    }

    private suspend fun audit(sheet:ReplaySheet,product:ProductRead) {
        if (r.calls>=minOf(r.callLimit-1,r.stageLimit("preadd")) || r.clock.remaining<12000) throw CompareExit("剩余识别次数或时间不足以复核，未加购")
        status("正在复核${site.title}实际选中的${wanted.specs.joinToString(" ")} · ${r.qty}件")
        val context=JSONObject().put("source",r.selection).put("plan",replay.plan).put("qty",sheet.qty)
            .put("candidate",r.candidate!!.getInt("id")).put("selected",JSONArray(sheet.selected))
            .put("visible",JSONArray(product.words))
        val prior=if (r.panelScan) {
            val route=replay.visual ?: PanelView.incomplete()
            if (route.pages.isEmpty() || route.revision!=r.revision || !replay.inPlace) PanelView.incomplete()
            context.put("panelPages",route.pages.size)
            route.pages.dropLast(1).map { ui.encode(it.crop) }
        } else emptyList()
        val payload=r.token().put("stage","preadd").put("context",context)
            .put("crops",JSONArray(listOf(r.reference)+prior+ui.encode(product.crop)))
        var answer=request("compare_vision",payload)
        r.calls=answer.getInt("calls")
        if (answer.has("retryPreadd")) {
            // A malformed final audit is a model error, not a mismatch. Keep the open sheet and
            // the chosen specs; ask once more only if nothing on the sheet changed meanwhile.
            val retry=answer.optBoolean("retryPreadd")
            log("preadd_invalid issue="+answer.optString("issue").take(20)+" field="+
                answer.optString("field").takeIf { it.matches(Regex("[A-Za-z_]{1,32}")) }.orEmpty()+" retry=$retry")
            fun hold():Nothing=throw CompareHold("加购前复核结果格式有误，已保留选好的规格，未加购。请点继续再复核一次","preadd_model")
            if (!retry || r.calls>=minOf(r.callLimit,r.stageLimit("preadd")+1) || r.clock.remaining<10000) hold()
            if (!stillSelected(sheet)) throw CompareHold("复核期间选择已变，未加购")
            answer=request("compare_vision",payload)
            r.calls=answer.getInt("calls")
            if (answer.has("retryPreadd")) {
                log("preadd_invalid issue="+answer.optString("issue").take(20)+" retry=false")
                hold()
            }
        }
        val audit=answer.getString("requestId")
        log("model preadd $audit calls=${r.calls}")
        val result=answer.getJSONObject("result")
        if (result.has("missingSpec"))
            throw CompareExit("来源商品缺少"+result.getString("missingSpec")+"，请确认该项后重比，未加购")
        if (result.getString("match")=="skip" && !result.optBoolean("needsEvidence") ||
            r.legacySpecConflict(r.selection!!.specs(),result.specs()))
            throw CompareNext("实际选择不匹配，"+result.optString("reason"))
        if (result.optBoolean("needsEvidence") || !result.getBoolean("confirmed") ||
            result.getInt("qty")!=r.qty || result.specs().isEmpty())
            throw CompareHold("实际选择未通过复核，"+result.optString("reason")+"。请核对本件后继续","preadd_unresolved")
        if (result.getString("match")=="near" || result.optString("specGap").isNotBlank()) {
            if (replay.add!="near") throw CompareNext("实际为近似款，未加购")
            replay.plan!!.put("match","near").put("equivalent",false)
            result.optString("specGap").takeIf(String::isNotBlank)?.let { replay.plan!!.put("specGap",it) }
        }
        if (!stillSelected(sheet)) throw CompareHold("复核后选择已变，未加购")
        val visible=result.optBoolean("alreadyInCart")
        if (r.cartFlow && (visible || replay.journal.previouslyAdded(r))) {
            log("preadd already_in_cart=$visible prior_add="+!visible)
            replay.note="待核对购物车，未重复加购"
            replay.inPlace=false
            replay.locked=true
            r.step=CompareStep.INVENTORY
            return
        }
        status("正在把${r.qty}件商品加入${site.title}购物车")
        once("add",audit) { ui.addOne(site,wanted,sheet) }
    }
}

internal fun String.storeKey() = GuidedSurface.navigationLabel(this).keyText()
    .replace(Regex("^(?:天猫|京东)(?=.{5,}(?:旗舰店|专卖店|专营店)$)"),"")
internal fun CartTarget.owns(row: SkuRow) = shop.keyText().isNotEmpty() &&
    shop.storeKey()==row.shop.storeKey() && item.keyText().length>=2 &&
    row.title.keyText().contains(item.keyText()) &&
    !CompareResult.conflicts(specs,listOf(row.sku))

internal data class CartSlice(val rows: List<CartMark>, val selected: Int?, val count: Int?, val empty: Boolean,
                              val itemHint:Boolean=false)

/** Stop on a plausible item even when the cart omitted an arrow, truncated
 * the title or put the model in the SKU line. Keep only a bit, never OCR text. */
internal class JdCartHint(target:CartTarget) {
    private val codes=(listOf(target.item)+target.specs).flatMap(CandidateBinding::modelHints).toSet()
    private val key=target.item.keyText()
    private fun matches(s:String):Boolean = if (codes.isNotEmpty())
        CandidateBinding.modelHints(s).any { it in codes }
    else key.length>=4 && s.keyText().contains(key)

    fun visible(slice:CartSlice,cells:List<Cell>,w:Int,h:Int):Boolean {
        if (slice.rows.any { matches(it.row.title) || matches(it.row.sku) }) return true
        val end=minOf(h*85/100,CandidateBinding.productEnd(cells,h))
        return cells.any { it.checked==null && it.y in h/9 until end && it.x>w/4 &&
            it.rect.height in 1..h/12 && it.text.length in 4..160 &&
            !ComparePage.shopName.matches(it.label) && matches(it.text) }
    }
}

internal class CartScan(private val target: CartTarget, jd:Boolean=false,
                        private val store:Store?=if (jd) Store.JD else null) {
    private val seen=mutableSetOf<List<String>>()
    private var expected: Int?=null
    private var incomplete=false

    /** Only a null return permits scrolling. A possible match always stays
     * on this screen, even if the second observation loses the hint. */
    suspend fun inspect(snapshot:CartSlice, screen:Int, trace:(String)->Unit,
                        reread:suspend ()->CartSlice):Inventory? {
        val result=accept(snapshot)
        val decision=when {
            result==null -> "continue"
            result.mark!=null -> "found"
            result.absent -> "absent"
            snapshot.itemHint -> "possible"
            snapshot.rows.isEmpty() -> "unreadable"
            else -> "unresolved"
        }
        trace("inventory screen=$screen rows=${snapshot.rows.size} hint=${snapshot.itemHint} decision=$decision")
        if (result==null) return null
        val second=reread()
        if (store!=null && result.mark==null && !result.absent) {
            val resolved=accept(second)
            if (resolved?.mark!=null && second==reread()) {
                trace("inventory resolved screen=$screen")
                return resolved
            }
            throw CompareHold(when {
                snapshot.itemHint || second.itemHint -> "找到疑似同款，已停止翻页。请露出店名、商品规格和底部结算栏"
                snapshot.rows.isEmpty() -> "未看清"+store.title+"购物车商品，已停止翻页，请等页面加载后继续"
                else -> "未确认新的商品行，已停止翻页，请核对当前购物车"
            },store.code+"_inventory_$decision")
        }
        if (snapshot!=second) throw CompareHold("购物车正在变化，请等加载完成后继续")
        trace("inventory rows=${snapshot.rows.size} selected=${result.selected} absent=${result.absent}")
        return result
    }

    fun accept(slice: CartSlice): Inventory? {
        if (slice.empty) return Inventory(null,0,seen.isEmpty() && !incomplete && expected==null)
        if (expected!=null && slice.count!=null && slice.count!=expected)
            throw CompareHold("购物车数量发生变化，请重新核对")
        if (slice.count!=null) expected=slice.count
        val possible=slice.rows.filter { target.owns(it.row) }
        val found=possible.singleOrNull()
        if (found!=null && (found.checked || target.matches(listOf(found.row.title,found.row.sku))))
            return Inventory(found,slice.selected)
        // Neither a partial match nor a failed row extraction permits a scroll
        // or proof of absence. The caller takes one more look on this screen.
        if (store!=null && (slice.itemHint || possible.isNotEmpty() || slice.rows.isEmpty()))
            return Inventory(null,slice.selected)
        val previousSize=seen.size
        for (mark in slice.rows) {
            val row=mark.row
            if (row.shop.isBlank() || row.shop.storeKey()==target.shop.storeKey() ||
                row.title.keyText().contains(target.item.keyText())) incomplete=true
            seen+=listOf(row.shop.keyText(),row.title.keyText(),row.sku.keyText())
        }
        if (slice.selected==null) incomplete=true
        // A first screen without the item is never proof. Match a platform-declared total.
        if (expected!=null && expected==seen.size && seen.isNotEmpty() && !incomplete)
            return Inventory(null,slice.selected,true)
        if (store!=null && seen.size==previousSize) return Inventory(null,slice.selected)
        return null
    }
}
