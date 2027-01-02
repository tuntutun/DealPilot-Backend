package com.dealpilot.mobile

import org.json.JSONObject
import java.util.UUID

internal const val PICKER_READ_BUDGET = 4
internal const val SCAN_READ_BUDGET = 18

/** A verified style can identify an item without inventing a model number. */
internal fun JSONObject.hasSourceIdentity():Boolean {
    if (optBoolean("needsEvidence")) return false
    if (opt("modelKnown")==true) return true
    val labels=optJSONArray("specs") ?: return false
    return opt("modelKnown")==false && opt("styleConfirmed")==true && optString("origin")=="selected" &&
        optString("item").isNotBlank() && optString("reason").isNotBlank() && labels.length()>0 &&
        (0 until labels.length()).all { labels.optString(it).isNotBlank() }
}

internal class CompareClock(private val now: () -> Long) {
    private val start = now()
    private var idle = 0L
    private var paused: Long? = null
    var onTarget = false
        private set
    private val elapsed get() = (paused ?: now()) - start - idle
    private var totalDeadline=180000L
    // Only an older server may still report a shorter per-side budget.
    private var sideDeadline=totalDeadline
    val remaining get() = minOf(totalDeadline,sideDeadline)-elapsed
    fun switch() {
        if (!onTarget) {
            onTarget=true
            sideDeadline=totalDeadline
        }
    }
    fun align(reply:JSONObject) {
        val time=elapsed
        if (reply.has("remainingMs")) totalDeadline=minOf(totalDeadline,time+reply.optLong("remainingMs").coerceIn(0,180000))
        if (reply.has("sideMs")) sideDeadline=minOf(sideDeadline,time+reply.optLong("sideMs").coerceIn(0,180000))
    }
    fun pause() { if (paused == null) paused = now() }
    fun expiredPause() = paused?.let { now() - it >= 300000 } ?: false
    fun resume() { paused?.let { idle += now()-it }; paused = null }
}

internal enum class CompareStep { START, CART_SOURCE, CART_SOURCE_TOTAL, CART_TARGET, CART_TARGET_TOTAL, READ, SOURCE_CART, CONFIRM_SOURCE, OPEN, SEARCH, COLLECT, RANK, NEXT, PANEL, INVENTORY, RESTORE, RECONCILE, TARGET_CART }
internal class CompareRun(val source: Store, val target: Store, val clock: CompareClock,
                          val memory: List<String>, val memoryQty: Int, val cartMode: Boolean = false,
                          val id: String = UUID.randomUUID().toString().replace("-",""),
                          val started: Long = System.currentTimeMillis()) {
    var replay: CartReplay? = null
    val execution = kotlinx.coroutines.sync.Mutex()
    val visit = CandidateVisit()
    var brief: SourceProduct? = null
    val confirmationText get() = source.title+" → "+target.title+" · 请确认商品\n"+itemText+
        "\n搜索词  "+selection!!.getString("query")+
        if (first==null) "\n来源合计未核实，仅查找候选" else ""

    /** Bind the same immutable source snapshot as an explicit confirmation.
     * Unpriced, interrupted, recovered or ambiguous selections still need review. */
    fun advanceVerifiedSource(): Boolean {
        val auth = replay ?: return false
        val item = selection ?: return false
        val quote = first ?: return false
        if (!auth.oneTap || !auth.identified || !auth.priceVerified || auth.pending.isNotEmpty() ||
            quote.cents <= 0 || quote.target.qty != item.optInt("qty") || item.optInt("qty") <= 0 ||
            item.optString("origin") != "selected" || item.specs().isEmpty() || !item.hasSourceIdentity()) return false
        return confirmSource()
    }

    fun confirmSource():Boolean {
        if (step!=CompareStep.CONFIRM_SOURCE || replay==null || clock.onTarget || interrupted ||
            selection==null || selection!!.optString("query").isBlank()) return false
        brief=SourceProduct.from(this)
        step=CompareStep.OPEN
        return true
    }
    private var observingWindow:Int?=null
    private var shifted=false
    suspend fun <T:Any> observeCurrent(page:ComparePage,read:suspend ()->T):T? {
        if (!cartVision) return read()
        check(observingWindow==null)
        observingWindow=page.window
        shifted=false
        return try { read().takeUnless { shifted } } finally { observingWindow=null }
    }
    // Only a passive scroll during a read-only model turn can invalidate an
    // observation. This never swallows an input or a pending write receipt.
    fun invalidateOnScroll(site:Store?,window:Int,input:Boolean,dx:Int,dy:Int):Boolean {
        if (input || site!=current || window<0 || observingWindow!=window || pause.isNotEmpty() ||
            interrupted || !cartVision || replay?.pending?.isNotBlank()==true ||
            step !in setOf(CompareStep.CART_SOURCE,CompareStep.CART_TARGET,CompareStep.NEXT,CompareStep.PANEL)) return false
        if (dx!=0 || dy!=0) shifted=true
        return true
    }

    var visualPicker=false
        private set
    var detailPicker=false
        private set
    val allowPlainPicker get() = detailPicker && replay?.priceVerified==true && when (replay?.add) {
        "near" -> true
        "same" -> candidate?.optString("match")=="same" && candidate?.optBoolean("needsEvidence")!=true
        else -> false
    }
    var skuVision=false
        private set
    var cartVision=false
        private set
    var toolPlan=false
    var sheetActions=false
        private set
    var searchLink=false
        private set
    /** The source cart may read a complete row summary without opening the spec sheet. */
    var rowRead=false
        private set
    var returnCheck=false
        private set
    var platformMemory=PlatformMemory()
        private set
    var platformPlan=false
    var popupPlan=false
    var observedSku:SkuDialogKey?=null
    var identityPlan=false
    val dismissedAds=mutableSetOf<Int>()
    /** JD product windows whose coupon popup was already claimed once (user asked for auto-claim). */
    val claimedCoupons=mutableSetOf<Int>()
    var couponClaim=false
        private set
    /** The server lets the model judge a product read covered by the shopping app's own window. */
    var coverPlan=false
        private set
    var navigationPlan=false
    var reviewPlan=false
    var secondOpinion:ReviewOpinion?=null
    private var pickerBudget=0
    private var pickerReads=0
    var groupChecks=false
        private set
    // Only a negotiated comparison can rely on the cross-store visual verdict.
    var imageMatch=false
        private set
    // visualPicker is the legacy screenshot capability. visionPicker negotiates
    // direct image regions and a model verdict on every post-gesture frame.
    var visionPicker=false
        private set
    var tapReview=false
        private set
    var splitPicker=false
        private set
    var postAddVision=false
        private set
    var pickerAlternatives=false
        private set
    fun legacySpecConflict(left:List<String>,right:List<String>) =
        !imageMatch && CompareResult.conflicts(left,right)
    val panelScan get() = cartFlow && pickerBudget==SCAN_READ_BUDGET
    val stockRecheck get()=pickerBudget>0
    var cartFlow=false
        private set
    val callLimit get() = 11 + pickerReads + (if (cartFlow) 5 else 0) +
        (if (postAddVision && replay?.addIssued==true) 5 else 0)
    // One panel audit, one submit audit, a row fallback, the selected-row
    // observation and the final cart comparison. Earlier turns cannot spend these.
    fun stageLimit(stage:String):Int {
        if (!cartFlow) return callLimit
        return callLimit - when (stage) {
            "cart_match" -> 0
            "cart_locate" -> if (clock.onTarget) 1 else 5
            "cart_row" -> 2
            "preadd", "after_add" -> 3
            "panel" -> 4
            "sku_view" -> if (pickerReads<pickerBudget) 4 else 5
            else -> 5
        }
    }
    val canReadPicker get():Boolean {
        if (pickerBudget==0) return calls<callLimit
        if (cartFlow) return calls<stageLimit("sku_view")
        // Reserve the panel, pre-add audit (if enabled) and target cart match.
        val reserve=if (replay?.add in setOf("near","same") && replay?.priceVerified==true) 3 else 2
        val cost=if (pickerReads<pickerBudget) 0 else 1
        return calls+cost+reserve<=callLimit
    }
    fun recordPickerRead(reply:JSONObject) {
        if (pickerBudget==0) return
        val used=reply.optInt("pickerReads",-1)
        if (reply.optInt("pickerReadBudget")!=pickerBudget || used !in 0..minOf(pickerBudget,reply.optInt("calls")))
            throw CompareHold("未能核对规格识别次数，请重新比价","invalid_progress")
        pickerReads=maxOf(pickerReads,used)
    }
    fun capabilities(reply:JSONObject) {
        toolPlan=reply.optInt("toolPlan")==1 && replay!=null
        cartVision=toolPlan && reply.optInt("cartVision")==1
        skuVision=cartVision && reply.optInt("skuVision")==1
        detailPicker=skuVision && reply.optInt("detailPicker")==1
        visualPicker=detailPicker && reply.optInt("visualPicker")==1
        val budget=if (reply.optInt("panelScan")==1) SCAN_READ_BUDGET else PICKER_READ_BUDGET
        pickerBudget=if (visualPicker && reply.optInt("pickerReadBudget")==budget) budget else 0
        cartFlow=pickerBudget>0 && reply.optInt("cartFlow")==1
        groupChecks=panelScan && reply.optInt("pickerGroups")==1
        imageMatch=panelScan && reply.optInt("imageMatch")==1
        visionPicker=imageMatch && reply.opt("visionPicker")==1
        tapReview=visionPicker && reply.opt("tapReview")==1
        splitPicker=tapReview && reply.opt("splitPicker")==1
        postAddVision=visionPicker && reply.opt("postAddVision")==1
        pickerAlternatives=splitPicker && reply.opt("pickerAlternatives")==1
        cartRead.scanPanels=panelScan
        cartRead.visionPicker=visionPicker
        sheetActions=cartFlow && cartVision && reply.optInt("sheetActions")==1
        cartRead.sheetActions=sheetActions
        rowRead=cartFlow && cartVision && reply.optInt("rowRead")==1
        returnCheck=sheetActions && reply.opt("returnCheck")==1
        pickerReads=0
        navigationPlan=toolPlan && reply.optInt("navigationPlan")==1
        platformPlan=toolPlan && reply.optInt("platformPlan")==1
        searchLink=platformPlan && reply.optInt("searchLink")==1
        popupPlan=platformPlan && (cartVision || target==Store.JD && reply.optInt("popupPlan")==1)
        couponClaim=popupPlan && target==Store.JD && reply.optInt("couponClaim")==1
        coverPlan=cartVision && reply.optInt("coverPlan")==1
        identityPlan=target==Store.JD && toolPlan && reply.optInt("identityPlan")==1
        alignPlatformTurns(reply)
        reviewPlan=toolPlan && reply.optInt("reviewPlan")==1
    }
    // Call only with the server receipt for this admission, recovery or resume.
    fun alignPlatformTurns(reply:JSONObject) {
        recordPickerRead(reply)
        if (!platformPlan) return
        val used=reply.optInt("platformCalls",-1)
        if (used !in 0..5) throw CompareHold("未能核对搜索进度，请重新比价","invalid_progress")
        platformMemory.turns=used
    }
    val observations=mutableSetOf<Pair<String,Int>>()
    var searchState = SearchProgress()
        private set
    var refinedArticle:String?=null
        private set
    val activeQuery get()=refinedArticle ?: brief?.evidence()?.optString("query") ?: selection?.optString("query").orEmpty()

    /** One new results pass, never a new task, selection, permission or call budget. */
    fun refineSearch(article:String) {
        val sourceProduct=brief ?: throw CompareHold("请重新核实原商品")
        if (step!=CompareStep.RANK || refinedArticle!=null || written || candidate!=null ||
            interrupted || pause.isNotBlank() || replay?.locked!=false || replay?.pending?.isNotEmpty()==true ||
            PickerEvidence.article(sourceProduct)!=article || article.equals(activeQuery,true))
            throw CompareHold("搜索条件已变化，未补搜","query_unbound")
        refinedArticle=article
        val used=platformMemory.turns
        platformMemory=PlatformMemory().also { it.turns=used }
        searchState=SearchProgress()
        cards.clear()
        order=emptyList()
        index=0
        step=CompareStep.OPEN
    }
    val cartRead = CartReadFlow(target)
    val changes = ObservationPulse()
    val canSkip get() = candidate!=null && replay?.locked!=true && replay?.pickerPending!=true
    var cartRow: SkuRow? = null
    val instance = UUID.randomUUID().toString().replace("-","")
    var accepted = false
    var seq = 0L
    val events = ArrayDeque<JSONObject>()
    var resumeSelection: JSONObject? = null
    var rowStamp=""
    var previousId=""
    /** A previous dispatch can veto another add. Only fresh cart evidence can confirm a row. */
    fun priorAddition(row:JSONObject):Boolean {
        val oldId=row.optString("id")
        if (oldId.isBlank() || oldId==id || row.opt("written")!=true ||
            row.opt("source")!=source.code || row.opt("target")!=target.code ||
            rowStamp.isBlank() || rowStamp=="||") return false
        val effect=row.optString("effect")
        val uncertain=effect.startsWith("加购待确认") || effect.startsWith("已点加购入口") ||
            effect.startsWith("请核对目标购物车") || effect.startsWith("未确认入车结果")
        if (!uncertain && !effect.startsWith("已加购") && !effect.startsWith("购物车已有匹配商品")) return false
        val updated=row.optLong("updated")
        if (updated<=0 || updated>started || started-updated>86_400_000L &&
            !(uncertain && !replay?.reviewed.isNullOrBlank())) return false

        val stamp=rowStamp.split('|')
        if (row.opt("rowStamp")==rowStamp && stamp.size==3 && stamp[1].isNotBlank() && stamp[2].isNotBlank())
            return true
        // Truncated source summaries may change between runs. Require a model
        // code and the full set of source attributes, never just a similar title.
        val selected=selection ?: return false
        val item=selected.optString("item").keyText()
        if (CandidateBinding.modelHints(item).isEmpty() || row.optString("item").keyText()!=item) return false
        fun attributes(value:JSONObject):List<String>? {
            val specs=value.optJSONArray("specs") ?: return null
            if (specs.length()==0) return null
            return (0 until specs.length()).map {
                (specs.opt(it) as? String)?.keyText()?.takeIf(String::isNotBlank) ?: return null
            }.sorted()
        }
        val expected=attributes(selected) ?: return false
        return expected==attributes(row)
    }
    var written = false
    var interrupted = false
    var revision = 0
    var step = CompareStep.START
    var status = "准备比价"
    var pause = ""
    var calls = 0
    var selection: JSONObject? = null
    var reselected = false
    /** Observation code of the current pause, e.g. add_off_after_resume. Cleared on resume. */
    var holdCode = ""
    /** The user tapped 「允许自动加购并继续」; sent once with the next resume. */
    var allowAddRequested = false
    /** A cold resume turned cart writes off; the user may re-allow them once on the target side. */
    val canReallowAdd get() = reselected && accepted && !written && clock.onTarget &&
        replay?.add=="off" && replay?.priceVerified==true && replay?.locked!=true
    var sourceShop = ""
    var reference = ""
    val cards = linkedMapOf<String,Candidate>()
    var rankObscured=false
    val checkRankOcclusion get()=step==CompareStep.RANK && target==Store.JD && platformPlan &&
        popupPlan && cartVision && toolPlan && candidate==null && order.isEmpty()
    var order = listOf<JSONObject>()
    var index = 0
    var candidate: JSONObject? = null
    var panel: JSONObject? = null
    var first: Quote? = null
    var second: Quote? = null
    var firstNote = "待核"
    var secondNote = "待核"
    var switches = 0
    var lastSkip = ""
    val current get() = if (clock.onTarget) target else source
    val qty get() = selection?.getInt("qty") ?: 1
    val unit get() = selection?.optString("unit")?.ifBlank { "件" } ?: "件"
    val itemText get() = selection?.let {
        listOf(it.getString("name"),it.specs().joinToString(" "),qty.toString()+unit).joinToString(" ") +
            if (!it.getBoolean("modelKnown")) {
                if (it.hasSourceIdentity()) "\n按款式和已选规格核对，不要求款号"
                else if (detailPicker && replay?.add in setOf("near","same") && replay?.priceVerified==true)
                    "\n商品身份待核，可点加购选规格，可能直接入车。不确认加购或勾选"
                else "\n按商品名和已选规格搜索，不自动加购或勾选"
            } else ""
    }.orEmpty()
    fun token() = JSONObject().put("protocol",2).put("task",id).put("revision",revision).put("instance",instance)
    fun refreshInterruptedPanel() {
        val current=replay ?: return
        val route=current.visual ?: return
        if (!panelScan || route.revision==revision || step !in setOf(CompareStep.PANEL,CompareStep.RESTORE) ||
            current.locked || written || current.pending.isNotEmpty() || current.pickerPending ||
            visit.picker==null || !visit.hasPanel) return
        current.visual=null
        current.plan=null
        current.labels=emptyList()
        current.inPlace=false
        current.pickerWindow=null
        current.proof=null
        step=CompareStep.NEXT
    }

    fun skip(reason: String) {
        check(canSkip)
        replay?.apply {
            cartArrival.reset()
            visual=null; plan=null; proof=null; viaPicker=false; plainPicker=false; pickerRequirement=null; pickerWindow=null; replanOptions=false
            inPlace=false
            targetFocus=null
            labels=emptyList(); note="未加购"
        }
        lastSkip = "第${index+1}件，$reason"
        secondNote = reason
        visit.reset()
        candidate = null
        panel = null
        index++
        revision++
        step = CompareStep.NEXT
    }
    fun exact(now: Long) = ComparisonReviewAgent.exact(this, now)
    fun headline(now: Long) = ComparisonReviewAgent.headline(this, now)
    fun result(end: String, now: Long) = ComparisonReviewAgent.result(this, end, now)
}
