package com.dealpilot.mobile

/** Only the local reader can bind and open the two read-only destinations. */
internal enum class CartVisit { TITLE, OPTIONS }

internal data class CartFrame(val page:ComparePage, val row:SkuRow, val prior:SkuRow,
                              val photo:ByteArray, val titles:List<String>)
internal data class TitleRead(val titles:List<String>, val photo:ByteArray)
internal data class OptionsRead(val selected:List<String>, val visible:List<String>, val photo:ByteArray,
                                val viewport:PanelView?=null, val pages:List<ByteArray> = emptyList())
internal data class CartVisitRead(val page:ComparePage, val title:TitleRead?=null, val options:OptionsRead?=null)

/** What the model asks the reader to do next while the source sheet is still open.
 * The reader only scrolls inside the sheet, waits, or leaves it; it never taps it. */
internal sealed class SheetStep {
    data class Done(val selection:org.json.JSONObject):SheetStep()
    object Scroll:SheetStep()
    object Wait:SheetStep()
    /** Leave the sheet without a selection; the caller identifies it as before. */
    object Fallback:SheetStep()
    data class Stop(val hint:String, val code:String):SheetStep()
    /** Row read only: the model asked to open the row's own spec arrow. */
    object OpenSheet:SheetStep()
}
internal const val MAX_SHEET_SCROLLS=2
internal const val MAX_SHEET_WAITS=2

internal interface CartReadPort {
    suspend fun stableRow(site:Store, saved:SkuRow?, entry:ComparePage?=null):CartFrame
    suspend fun openCartVisit(site:Store, frame:CartFrame, kind:CartVisit, sent:()->Unit)
    suspend fun observeVisit(site:Store, kind:CartVisit, row:SkuRow):CartVisitRead
    suspend fun leaveVisit(site:Store, read:CartVisitRead, sent:()->Unit)
    /** One swipe inside the open sheet, then a fresh, stable frame. */
    suspend fun scrollVisit(site:Store, kind:CartVisit, row:SkuRow, read:CartVisitRead):CartVisitRead =
        observeVisit(site,kind,row)
}

/** A successful dispatch advances to observation before waiting for Android's animation callback.
 * A resume inside a sheet never taps its arrow again. All data here is in memory for one run only. */
internal class CartReadFlow(private val target:Store?=null) {
    private class Visit(val site:Store, val frame:CartFrame, val kind:CartVisit, val title:TitleRead?) {
        var returning:CartVisitRead?=null
        var bounds:Box?=null
        var selection:org.json.JSONObject?=null
        var returnAttempted=false
    }
    private var visit:Visit?=null
    var scanPanels=false
    var visionPicker=false
    /** Admitted by the server (sheetActions=1); judge is set only for the source read. */
    var sheetActions=false
    var judge:(suspend (CartEvidence, List<String>) -> SheetStep)?=null
    var pause:suspend (Long)->Unit={ kotlinx.coroutines.delay(it) }
    val judging get()=sheetActions && judge!=null
    /** Admitted by the server (rowRead=1): the model judges the row before any sheet is opened. */
    var rowJudge:(suspend (CartEvidence, List<String>) -> SheetStep)?=null
    /** One nomination after a completed source selection. Never dispatch a second visit. */
    var returnJudge:(suspend (CartFrame) -> CartFocus?)?=null
    fun scanArea(site:Store)=visit?.takeIf { it.site==site && it.kind==CartVisit.OPTIONS }?.bounds
    /** The cart window in which the reader tapped the current row's spec arrow. */
    fun visitOrigin(site:Store)=visit?.takeIf { it.site==site && it.kind==CartVisit.OPTIONS }?.frame?.page?.window
    fun rememberArea(site:Store,area:Box) {
        visit?.takeIf { it.site==site && it.kind==CartVisit.OPTIONS }?.bounds=area
    }
    var focus:CartFocus?=null
    fun focused(site:Store)=focus?.takeIf { it.site==site }
    fun needsTitle(site:Store,row:SkuRow) = site==target && focused(site)==null && CartTitle.incomplete(row.title)
    fun pending(site:Store) = visit?.site==site
    fun returning(site:Store) = visit?.let { it.site==site && it.returning!=null }==true
    fun clear() { visit=null; focus=null }
    // If the user closed the sheet while paused, require an explicit re-read on a verified cart.
    // Never treat a cart that is still visible behind an opening panel as a failed tap.
    fun returnedManually(site:Store,page:ComparePage):Boolean {
        val active=visit ?: return false
        if (active.site!=site || active.returning!=null || page.pkg!=site.pkg ||
            !page.cart || page.sheet || page.detail || page.blocked || page.protected) return false
        return page.cells.any { CartSku.checkoutCount(it,page.width,page.height)!=null }
    }

    suspend fun read(ui:CartReadPort, site:Store, progress:(String)->Unit, entry:ComparePage?=null):CartEvidence {
        val pending=visit
        if (pending!=null && pending.site!=site) throw CompareHold("请回到刚才的购物车")
        progress(if (pending==null) "正在确认"+site.title+"勾选的商品和件数" else "继续核对"+site.title+"刚才的商品")
        var frame=pending?.frame ?: ui.stableRow(site,null,entry)
        var title=pending?.title
        suspend fun open(kind:CartVisit) {
            if (visit!=null) return
            val next=Visit(site,frame,kind,title)
            ui.openCartVisit(site,frame,kind) { visit=next }
            if (visit!==next) throw CompareHold("未能打开商品，请核对购物车后继续")
        }
        fun evidence(pages:List<CartVisitRead>):CartEvidence {
            val options=pages.map { it.options ?: throw CompareHold("没能确认已选规格，请回到原商品重读","sheet_unconfirmed",true) }
            return CartEvidence(frame.row,frame.photo,options.last().photo,options.flatMap { it.selected }.distinct(),
                options.flatMap { it.visible }.distinct().take(120),frame.titles,title?.photo,title?.titles.orEmpty(),
                // One page is still a panel page: the server's page-scan mode denies a
                // sheet selection without panelPages (run f1086a23: "request images").
                options.map { it.photo })
        }
        // Each frame goes to the model while the sheet is still open. A hold here keeps
        // the visit pending, so a resume asks again without tapping the arrow again.
        suspend fun judged(active:Visit, first:CartVisitRead, ask:suspend (CartEvidence, List<String>) -> SheetStep):CartVisitRead {
            val pages=mutableListOf(first)
            var scrolls=0
            var waits=0
            while (true) {
                val choices=buildList {
                    add("DONE")
                    if (scrolls<MAX_SHEET_SCROLLS) add("SCROLL")
                    if (waits<MAX_SHEET_WAITS) add("WAIT")
                    add("NOT_SHEET")
                    add("UNCLEAR")
                }
                when (val step=ask(evidence(pages),choices)) {
                    is SheetStep.Done -> { active.selection=step.selection; break }
                    SheetStep.Fallback, SheetStep.OpenSheet -> break
                    is SheetStep.Stop -> throw CompareHold(step.hint,step.code)
                    SheetStep.Scroll -> {
                        if (scrolls>=MAX_SHEET_SCROLLS) throw CompareHold("规格面板太长，请手动核对已选规格后继续","sheet_scroll_limit")
                        scrolls++
                        pages+=ui.scrollVisit(site,active.kind,frame.row,pages.last())
                    }
                    SheetStep.Wait -> {
                        if (waits>=MAX_SHEET_WAITS) throw CompareHold("规格面板一直没有加载好，请核对后继续","sheet_wait_limit")
                        waits++
                        pause(600)
                        pages[pages.lastIndex]=ui.observeVisit(site,active.kind,frame.row)
                    }
                }
            }
            val last=pages.last()
            val merged=evidence(pages)
            return last.copy(options=last.options!!.copy(selected=merged.selected,visible=merged.visible,pages=merged.panelPhotos))
        }
        suspend fun readAndClose():CartVisitRead {
            val active=requireNotNull(visit)
            active.returning?.let { return it }
            val ask=judge
            val first=ui.observeVisit(site,active.kind,frame.row)
            val read=if (active.kind==CartVisit.OPTIONS && sheetActions && ask!=null) judged(active,first,ask) else first
            ui.leaveVisit(site,read) { active.returning=read }
            if (active.returning==null) throw CompareHold("请手动返回"+site.title+"购物车")
            return read
        }
        suspend fun returned():CartFrame {
            progress("正在确认返回的是"+site.title+"原商品、原规格和原件数")
            val fresh=try { ui.stableRow(site,frame.row) } catch (failure:CompareHold) {
                val active=visit ?: throw failure
                val ask=returnJudge ?: throw failure
                if (failure.observation!="focus_binding" || failure.restart || site==target ||
                    active.kind!=CartVisit.OPTIONS || active.returning==null || active.selection==null ||
                    focused(site)==null) throw failure
                if (active.returnAttempted)
                    throw CompareHold("原商品仍无法确认，请核对勾选行后重新识别","focus_return_unconfirmed")
                active.returnAttempted=true
                val choice=ask(frame)
                if (visit!==active || choice==null || choice.site!=site || choice.window!=frame.page.window)
                    throw CompareHold("没能重新定位原商品，请核对勾选行后重新识别","focus_return_unconfirmed")
                focus=choice.forReturn(frame.row)
                    ?: throw CompareHold("返回后商品或规格已变化，请核对勾选行后重新识别","row_changed",true)
                // Keep the original selection and image. The new binding may read only.
                ui.stableRow(site,frame.row)
            }
            if (!frame.row.sameProduct(fresh.row)) throw CompareHold("返回后勾选的商品、规格或件数已变化，请重新核对","row_changed",true)
            visit=null
            return fresh
        }

        if (frame.row.summaryOnly) {
            check(pending==null && focused(site)?.readOnly==true)
            progress("正在复核购物车行内已选规格")
            val fresh=ui.stableRow(site,frame.row)
            if (!frame.row.sameProduct(fresh.row) || !fresh.row.summaryOnly || fresh.photo.isEmpty())
                throw CompareHold("已选摘要正在变化，请重新核对","row_changed",true)
            val seen=CartEvidence(frame.row,frame.photo,fresh.photo,listOf(frame.row.sku),
                listOf(fresh.row.sku),frame.titles)
            val ask=rowJudge ?: return seen
            val chosen=requireNotNull(focused(site))
            val choices=buildList { add("DONE"); if (chosen.openable) add("OPEN_SPEC"); add("UNCLEAR") }
            when (val step=ask(seen,choices)) {
                is SheetStep.Done -> return seen.copy(selection=step.selection)
                is SheetStep.Stop -> throw CompareHold(step.hint,step.code)
                SheetStep.OpenSheet -> {
                    if (!chosen.openable) throw CompareHold("这一行没有可点开的规格，请核对后继续","row_unclear")
                    // Rebind from a fresh frame; the arrow box comes only from local evidence.
                    focus=chosen.copy(readOnly=false)
                    val opened=ui.stableRow(site,null,entry)
                    if (opened.row.summaryOnly || !frame.row.sameProduct(opened.row))
                        throw CompareHold("勾选的商品、规格或件数已变化，请重新核对","row_changed",true)
                    frame=opened
                }
                else -> return seen
            }
        }
        // Source evidence is always the selected row and its own options sheet.
        // Only a target-cart verification may need to disambiguate a truncated title.
        if (pending?.kind==CartVisit.TITLE || pending==null && needsTitle(site,frame.row)) {
            progress("商品名不完整，正在打开"+site.title+"商品详情核对名称和型号")
            open(CartVisit.TITLE)
            title=readAndClose().title
            frame=returned()
            if (title==null) throw CompareHold("已回到购物车，详情页没读到对应的完整商品名，请核对商品","title_unconfirmed",true)
        }
        progress("正在从"+site.title+"购物车的灰色规格按钮查看已选项")
        open(CartVisit.OPTIONS)
        val options=readAndClose().options
        val chosen=visit?.selection
        returned()
        if (options==null) throw CompareHold("没能确认已选规格，请回到原商品重读","sheet_unconfirmed",true)
        return CartEvidence(frame.row,frame.photo,options.photo,options.selected,options.visible,frame.titles,
            title?.photo,title?.titles.orEmpty(),options.pages,chosen)
    }
}

internal suspend fun ComparePort.readCartEntry(site:Store, log:(String)->Unit):ComparePage =
    awaitCartRead("entry", { System.nanoTime()/1_000_000 },log,{ kotlinx.coroutines.delay(120) },
        hint="请等"+site.title+"购物车打开后继续") { cartEntry(site) }

/** During cart recovery a WebView sheet can expose just a few anonymous
 * nodes. Inspect once locally instead of waiting for a non-existent cart tab.
 * Pixels here may explain a blocked entry, never authorize a tap or prove a cart. */
internal suspend fun ComparePort.checkSparseEntry(site:Store,first:ComparePage,log:(String)->Unit):ComparePage {
    fun sparse(p:ComparePage)=p.pkg==site.pkg && p.nodes.size<=4 && p.state.optBoolean("screenReady") &&
        !p.state.optBoolean("truncated") && !p.isCartSurface() && !p.sheet && !p.detail &&
        !p.protected && !p.blocked && !p.resultsHeader && p.find(ReadAction.CART)==null
    if (site==Store.JD || !sparse(first)) return first
    val start=System.nanoTime()
    val second=next(site)
    if (first.identity!=second.identity || !sparse(second)) return second
    val sheet=cartSheetVisible(site,second)
    val fresh=next(site)
    log("cart_entry sparse nodes=${second.nodes.size} sheet=$sheet window=${second.window} "+
        "ms="+(System.nanoTime()-start)/1_000_000)
    if (fresh.identity!=second.identity || !sparse(fresh)) return fresh
    if (sheet) throw CompareHold("请先收起${site.title}规格面板，露出原购物车后继续","cart_sheet_visible")
    return fresh
}

/** A navigation can change window ID, invalidate the root or briefly expose the old cart.
 * Retry reads only. The caller never wraps tap/back, access checks or model requests here. */
internal suspend fun <T:Any> awaitCartRead(
    phase:String, now:()->Long, trace:(String)->Unit, pause:suspend ()->Unit,
    timeout:Long=6500, hint:String, sample:suspend ()->T?
):T {
    val start=now()
    var attempts=0
    var treeFailure:CompareHold?=null
    while (attempts<18 && (attempts==0 || now()-start<timeout)) {
        if (attempts>0) {
            pause()
            if (now()-start>=timeout) break
        }
        attempts++
        treeFailure=null
        val value=try { sample() } catch (e:CompareHold) {
            if (e.restart || e.observation !in transientCartRead) throw e
            trace("cart_wait phase=$phase attempt=$attempts issue="+e.observation)
            if (e.observation=="tree_timeout") treeFailure=e
            null
        }
        if (value!=null) {
            trace("cart_ready phase=$phase attempts=$attempts ms="+(now()-start))
            return value
        }
        // A full retry cannot fit in a short remainder. Report a native read
        // timeout separately from a missing product row or an unopened cart.
        if (treeFailure!=null && timeout-(now()-start)<CartTreeRead.STANDARD_MS) break
    }
    trace("cart_timeout phase=$phase attempts=$attempts ms="+(now()-start))
    throw CompareHold(treeFailure?.hint ?: hint,"cart_timeout_$phase")
}

internal val transientCartRead=setOf("window_switch","tree_timeout","window_moving","frame_changed","sheet_loading")

/** Bind only a short, contiguous detail-title region. Never include selected-by-default controls,
 * the address, reviews, shop recommendations or a full product page in the model input. */
internal object CartTitle {
    data class Region(val titles:List<String>,val box:Box)
    private val ellipsis=Regex("""…|⋯|\.{2,}|。{2,}""")
    private val noise=Regex("""【[^】]{0,16}】|[\[（(](?:国补|补贴|优惠|活动|热销|新品|促销|官方|预售)[^\]）)]{0,16}[\]）)]|国家补贴|政府补贴|国补|官方标配|旗舰店|百亿补贴|限时补贴|免息|分期""")
    private val forbidden=Regex("^(已选|请选择|优惠|领券|购买|数量|颜色|规格|型号[:：]|参数|配置|发货|配送|运费|商品评价|保障|服务|月销|销量|已售|关注|加入购物车|猜你喜欢)|[¥￥]|满减|人付款|到手价|降价提醒")
    private val boundary=Regex("猜你喜欢|为你推荐|商品评价|看了又看|相似商品|商品推荐|店铺推荐|图文详情|买家秀|问大家|搭配购买")
    private fun key(text:String)=text.replace(noise,"").replace(ellipsis,"").lowercase()
        .filter { it.isLetterOrDigit() }
    fun incomplete(text:String):Boolean {
        val label=key(text)
        return ellipsis.containsMatchIn(text) || label.length<4 ||
            Regex("""^(?:[a-z]{2,12}|[\u4e00-\u9fff]{2,6})\d$""").matches(label) ||
            Regex("""(?:[-+/（(【\[、，,]|(?:型号|系列|适用|适配|支持|升级版?)[：:])$""").containsMatchIn(text.trim())
    }

    fun productPage(p:ComparePage,words:List<Cell>):Boolean {
        if (p.cart || p.headedCart || p.resultsHeader || p.protected || p.blocked ||
            CartSku.panel(words,p.width,p.height)!=null) return false
        val footer=words.filter { it.y>p.height*.68 }
        if (footer.any { it.label.contains("结算") || it.label.contains("提交订单") }) return false
        return footer.any { it.label in setOf("加入购物车","加购物车","立即购买","加入购物袋","选规格","立即抢购") }
    }

    fun region(row:SkuRow, words:List<Cell>, w:Int, h:Int):Region? {
        val anchor=key(row.title)
        if (anchor.length<2) return null
        val stop=words.filter { it.y>h*.22 && boundary.containsMatchIn(it.text) }
            .minOfOrNull { it.rect.top } ?: h*83/100
        fun usable(c:Cell)=c.rect.left>=0 && c.rect.right<=w && c.rect.top>h*.12 &&
            c.rect.bottom<=stop && c.rect.bottom<h*.84 && c.rect.height in h/150..h/10 &&
            c.rect.width>w*.09 && c.text.length in 2..120 && c.checked==null && !c.selected &&
            ComparePage.safeText(c.text) && !ComparePage.shopName.matches(c.label) &&
            !forbidden.containsMatchIn(c.label) && !boundary.containsMatchIn(c.text)
        val candidates=words.filter(::usable).sortedBy { it.rect.top }
        fun score(s:String):Int {
            val value=key(s)
            if (value.length<4 || incomplete(s)) return 0
            if (value.contains(anchor)) return 100+anchor.length
            val digits=Regex("""\d{2,}""").findAll(anchor).map { it.value }.toList()
            if (digits.isNotEmpty() && digits.none { value.contains(it) }) return 0
            if (anchor.length<4) return 0
            // Prefer a full name over a promotional prefix. One brand or number is insufficient.
            val tokens=anchor.windowed(4).filter { it.any(Char::isLetter) }.distinct()
            return tokens.count { value.contains(it) }.takeIf { it>=2 } ?: 0
        }
        val first=candidates.maxByOrNull { score(it.text)*1000+key(it.text).length } ?: return null
        if (score(first.text)==0) return null
        val parts=mutableListOf(first)
        for (line in candidates) {
            if (parts.size==3) break
            val prior=parts.last().rect
            if (line.rect.top !in prior.bottom-h/300..prior.bottom+h/70 ||
                kotlin.math.abs(line.rect.left-first.rect.left)>w/10 ||
                line.rect.height>first.rect.height*1.5 || line.rect.height<first.rect.height*.65 ||
                prior.width<w*.55 || line.text.length<4 || parts.any { key(line.text) in key(it.text) }) continue
            parts+=line
        }
        val box=Box(maxOf(0,parts.minOf { it.rect.left }-w/90),first.rect.top-h/140,
            minOf(w,parts.maxOf { it.rect.right }+w/90),minOf(stop,parts.last().rect.bottom+h/140))
        if (box.height>h*.24 || words.any { it.rect.overlaps(box) && ComparePage.personal.containsMatchIn(it.text) }) return null
        return Region(parts.map { it.text },box)
    }
}
