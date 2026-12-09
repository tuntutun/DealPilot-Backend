package com.dealpilot.mobile

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

/** Synthetic local binding tests across layouts; no device action or model judgment is claimed. */
class ReadonlyOfferGuardTest {
    private val w=1000;private val h=2000
    private val frame="a".repeat(32);private val handoff="b".repeat(32)
    private fun state()=JSONObject().put("width",w).put("height",h).put("screenReady",true)
        .put("packageName","example.shopping").put("targets",JSONArray())
    private fun rect(b:List<Int>)=JSONObject().put("left",b[0]).put("top",b[1]).put("right",b[2]).put("bottom",b[3])
    private fun node(ref:String,label:String,b:List<Int>,parent:String="",clickable:Boolean=false)=JSONObject()
        .put("ref",ref).put("text",label).put("bounds",rect(b)).put("parentRef",parent)
        .put("resourceId","example:id/$ref").put("className","android.widget.TextView")
        .put("clickable",clickable).put("enabled",true)
    private fun row(label:String,b:List<Int>)=JSONObject().put("text",label).put("bounds",JSONArray(b))
    private fun request(label:String="查看明细",purpose:String="OPEN_OFFERS",b:List<Int> = listOf(650,820,820,870),
                        context:List<Int> = listOf(100,700,900,940),text:String="此商品优惠满300减20"):JSONObject {
        val effects=mapOf("OPEN_OFFERS" to "OFFER_VIEW_VISIBLE","EXPAND_DETAILS" to "MORE_OFFER_DETAILS_VISIBLE",
            "SWITCH_SECTION" to "REQUESTED_SECTION_SELECTED","CLOSE_VIEW" to "OFFER_VIEW_CLOSED")
        return JSONObject().put("x",(b[0]+b[2])/2).put("y",(b[1]+b[3])/2).put("readonly_offer",JSONObject()
            .put("frame_ref",frame).put("handoff_id",handoff).put("purpose",purpose)
            .put("bounds",JSONArray(b)).put("context_bounds",JSONArray(context)).put("label",label)
            .put("context_text",text).put("expected_change",effects[purpose]))
    }
    private fun proposal(args:JSONObject=request())=ReadonlyOfferGuard.parse(args,w,h)!!
    private fun rows(label:String="查看明细",b:List<Int> = listOf(650,820,820,870),text:String="此商品优惠满300减20")=
        JSONArray().put(row(text,listOf(130,760,540,800))).put(row(label,b))
    private fun proof(s:JSONObject=state(),r:JSONArray=rows(),a:JSONObject=request())=
        ReadonlyOfferGuard.find(s,r,proposal(a))

    @Test fun independentCurrentOcrBindsAnUnfamiliarOfferPageWithoutAppSpecificNames() {
        val found=proof()!!
        assertNull(found.targetRef)
        assertEquals("查看明细",found.controlText)
        assertEquals(listOf("此商品优惠满300减20"),found.matchedContext)
        assertEquals("OPEN_OFFERS",found.purpose)
        assertEquals(found,proof())
        val other=request(label="更多折扣",purpose="EXPAND_DETAILS",b=listOf(200,1200,380,1250),
            context=listOf(100,1120,600,1320),text="食品折扣满80减5")
        val observations=JSONArray().put(row("食品折扣满80减5",listOf(200,1140,480,1180)))
            .put(row("更多折扣",listOf(200,1200,380,1250)))
        assertNotNull(proof(state().put("packageName","another.market"),observations,other))
    }

    @Test fun chineseDoubleChevronStillRequiresExactLocalOcrAndContext() {
        val b=listOf(800,820,820,850)
        val a=request(label="》",b=b,text="优惠规则")
        val r=JSONArray().put(row("优惠规则",listOf(680,815,770,850))).put(row("》",b))
        assertNotNull(proof(r=r,a=a))
        assertNull(proof(r=JSONArray().put(r.getJSONObject(0)),a=a))
        assertNull(proof(r=r,a=request(label="》",b=listOf(750,800,850,880),text="优惠规则")))
        assertNull(proof(r=r.put(row("》",listOf(600,820,620,850))),a=a))
    }

    @Test fun parseRequiresExactCurrentFrameHandoffPurposeEffectAndCenter() {
        for((key,value) in listOf("frame_ref" to "old","handoff_id" to "bad","purpose" to "CLAIM_COUPON",
            "expected_change" to "CLAIMED","label" to "查看详情并立即购买","context_text" to "")) {
            val args=request();args.getJSONObject("readonly_offer").put(key,value)
            assertNull(key,ReadonlyOfferGuard.parse(args,w,h))
        }
        assertNull(ReadonlyOfferGuard.parse(request().put("x",734),w,h))
        assertNull(ReadonlyOfferGuard.parse(request().put("x",735.0),w,h))
        val extra=request();extra.getJSONObject("readonly_offer").put("safe_to_tap",true)
        assertNull(ReadonlyOfferGuard.parse(extra,w,h))
        val fractional=request();fractional.getJSONObject("readonly_offer").getJSONArray("bounds").put(0,650.0)
        assertNull(ReadonlyOfferGuard.parse(fractional,w,h))
    }

    @Test fun oversizedContextControlAndOutOfBoundsNeverParse() {
        assertNull(ReadonlyOfferGuard.parse(request(context=listOf(0,0,w,h)),w,h))
        assertNull(ReadonlyOfferGuard.parse(request(b=listOf(100,710,900,930)),w,h))
        assertNull(ReadonlyOfferGuard.parse(request(b=listOf(650,820,1001,870)),w,h))
        assertNull(ReadonlyOfferGuard.parse(request(context=listOf(100,700,600,940)),w,h))
    }

    @Test fun wholeLocalContextCannotBorrowBackgroundOrAnotherProductsOffer() {
        val far=rows();far.getJSONObject(0).put("bounds",JSONArray(listOf(130,100,540,140)))
        assertNull(proof(r=far))
        val blank=rows();blank.getJSONObject(0).put("text","商品配送说明")
        assertNull(proof(r=blank,a=request(text="商品配送说明")))
        val distant=request(b=listOf(800,820,900,870),text="满300减20优惠",context=listOf(0,700,1000,940))
        val unrelated=JSONArray().put(row("满300减20优惠",listOf(10,760,150,800))).put(row("查看明细",listOf(800,820,900,870)))
        assertNull(proof(r=unrelated,a=distant))
        // Two same product-card snippets in this neighborhood remain ambiguous.
        val duplicate=rows().put(row("此商品优惠满300减20",listOf(130,710,540,750)))
        assertNull(proof(r=duplicate))
    }

    @Test fun exactContextPreservesNumericPunctuationAndConditions() {
        for(text in listOf("此商品优惠满300减2","此商品优惠满300减20仅会员","此商品优惠满3,00减20"))
            assertNull(text,proof(a=request(text=text)))
        val amounts=rows(text="优惠最高返1,000积分")
        assertNotNull(proof(r=amounts,a=request(text="优惠最高返1,000积分")))
        assertNull(proof(r=amounts,a=request(text="优惠最高返1000积分")))
    }

    @Test fun visualLabelMustBeIndependentlyReadOnceInItsOwnSmallRectangle() {
        val renamed=rows();renamed.getJSONObject(1).put("text","查看订单")
        assertNull(proof(r=renamed))
        val duplicate=rows().put(row("查看明细",listOf(400,820,570,870)))
        assertNull(proof(r=duplicate))
        val giant=rows();giant.getJSONObject(1).put("bounds",JSONArray(listOf(100,720,890,920)))
        assertNull(proof(r=giant))
        assertNull(proof(r=JSONArray().put(rows().getJSONObject(0))))
    }

    private fun arrowCase():Triple<JSONObject,JSONArray,JSONObject> {
        val b=listOf(800,820,820,850)
        val a=request(label=">",b=b,context=listOf(100,780,900,900),text="此商品积分最高返100")
        val s=state();s.getJSONArray("targets")
            .put(node("row","",listOf(100,800,900,880)))
            .put(node("arrow","",b,"row",true).put("className","android.widget.ImageView"))
        val r=JSONArray().put(row("此商品积分最高返100",listOf(130,815,730,850)))
        return Triple(s,r,a)
    }

    @Test fun blankNativeArrowNeedsUniqueExactNodeAndSameLocalOfferRow() {
        val(s,r,a)=arrowCase()
        val found=proof(s,r,a)!!
        assertEquals("arrow",found.targetRef)
        assertEquals("",found.controlText)
        val duplicate=JSONObject(s.toString());duplicate.getJSONArray("targets").put(node("other","",listOf(800,820,820,850),"row",true))
        assertNull(proof(duplicate,r,a))
        val moved=JSONObject(s.toString());moved.getJSONArray("targets").getJSONObject(1).getJSONObject("bounds").put("left",801)
        assertNull(proof(moved,r,a))
        val disabled=JSONObject(s.toString());disabled.getJSONArray("targets").getJSONObject(1).put("enabled",false)
        assertNull(proof(disabled,r,a))
        val renamed=JSONObject(s.toString());renamed.getJSONArray("targets").getJSONObject(1).put("text","领取积分")
        assertNull(proof(renamed,r,a))
    }

    @Test fun nonclickableNativeImageCanBindOnlyItsSafeLocalClickableParent() {
        val(s,r,a)=arrowCase()
        val group=s.getJSONArray("targets").getJSONObject(0)
        val arrow=s.getJSONArray("targets").getJSONObject(1)
        arrow.put("clickable",false)
        assertNull(proof(s,r,a))
        group.put("clickable",true)
        assertNotNull(proof(s,r,a))
        group.put("text","立即开通")
        assertNull(proof(s,r,a))
        group.put("text","")
        s.getJSONArray("targets").put(node("claim","领取",listOf(200,820,280,850),"row"))
        assertNull(proof(s,r,a))
    }

    @Test fun overlappingUnrelatedClickTargetsAndMultipleArrowParentsAreAmbiguous() {
        val(s,r,a)=arrowCase()
        s.getJSONArray("targets").put(node("overlap","",listOf(790,810,840,860),clickable=true))
        assertNull(proof(s,r,a))
        val(n,words,args)=arrowCase()
        n.getJSONArray("targets").getJSONObject(1).put("clickable",false)
        n.getJSONArray("targets").getJSONObject(0).put("clickable",true).put("parentRef","outer")
        n.getJSONArray("targets").put(node("outer","",listOf(100,790,900,890),clickable=true))
        assertNull(proof(n,words,args))
    }

    @Test fun missingNativeAncestorDoesNotSilentlyEndTheSafetyWalk() {
        val(s,r,a)=arrowCase()
        s.getJSONArray("targets").getJSONObject(0).put("parentRef","missing-clickable-ancestor")
        assertNull(proof(s,r,a))
    }

    @Test fun visualControlRequiresCenterContainmentAndNearMatchingEdges() {
        val offset=rows();offset.getJSONObject(1).put("bounds",JSONArray(listOf(750,820,920,870)))
        assertNull(proof(r=offset))
        val largeOffset=rows();largeOffset.getJSONObject(1).put("bounds",JSONArray(listOf(700,820,870,870)))
        assertNull(proof(r=largeOffset))
        val shifted=rows();shifted.getJSONObject(1).put("bounds",JSONArray(listOf(651,820,821,870)))
        assertNotNull(proof(r=shifted))
        assertNotEquals(proof(),proof(r=shifted))
    }

    @Test fun visualArrowCannotUseUnrelatedLargeContextOrUnobservedPixels() {
        val b=listOf(800,820,820,850);val a=request(label=">",b=b,text="优惠规则")
        val r=JSONArray().put(row("优惠规则",listOf(680,815,770,850))).put(row(">",b))
        assertNotNull(proof(r=r,a=a))
        assertNull(proof(r=JSONArray().put(r.getJSONObject(0)),a=a))
        val distant=JSONArray().put(row("优惠规则",listOf(130,815,300,850))).put(row(">",b))
        assertNull(proof(r=distant,a=a))
    }

    @Test fun unsafeClickableAncestorOrDescendantOverridesASafeLookingLabel() {
        val b=listOf(650,820,820,870)
        val s=state();s.getJSONArray("targets").put(node("parent","",b,clickable=true))
            .put(node("safe","查看明细",listOf(660,825,810,865),"parent"))
            .put(node("claim","立即领取",listOf(650,850,820,870),"parent"))
        assertNull(proof(s))
        val parent=state();parent.getJSONArray("targets").put(node("p","立即认证",listOf(600,800,850,900),clickable=true))
            .put(node("c","查看明细",b,"p"))
        assertNull(proof(parent))
        val large=state();large.getJSONArray("targets").put(node("p","",listOf(0,0,w,h),clickable=true))
            .put(node("c","查看明细",b,"p"))
        assertNull(proof(large))
    }

    @Test fun unsafeOverlappingOcrAndNativeSelectionControlsNeverBind() {
        for(label in listOf("立即领取","开通会员","立即认证","立即购买","使用优惠","全选","修改数量")) {
            assertNull(label,proof(r=rows().put(row(label,listOf(650,840,820,870)))))
        }
        for(change in listOf("editable","checkable","selected")) {
            val s=state();s.getJSONArray("targets").put(node("n","查看明细",listOf(650,820,820,870),clickable=true).put(change,true))
            assertNull(change,proof(s))
        }
        val checked=state();checked.getJSONArray("targets").put(node("n","查看明细",listOf(650,820,820,870),clickable=true).put("checked",false))
        assertNull(proof(checked))
    }

    @Test fun protectedAndLoadingPagesRejectEvenWhenTheOfferCardStillExists() {
        assertNull(proof(state().put("protectedShop",true)))
        assertNull(proof(state().put("screenReady",false)))
        val unknown=state();unknown.remove("screenReady");assertNull(proof(unknown))
        for(word in listOf("请输入验证码","请先登录","快速验证","确认订单","密码登录")) {
            assertNull(word,proof(r=rows().put(row(word,listOf(10,10,400,60)))))
            val s=state();s.getJSONArray("targets").put(node("overlay",word,listOf(10,10,400,60)))
            assertNull(word,proof(s))
        }
    }

    @Test fun ordinaryPasswordLockProductTextIsNotAnAuthenticationScreen() {
        val a=request(label="密码锁优惠详情",text="家用密码锁优惠满300减20")
        val observations=rows(label="密码锁优惠详情",text="家用密码锁优惠满300减20")
        val s=state();s.getJSONArray("targets").put(node("product","家用智能密码锁",listOf(100,400,700,480)))
        assertNotNull(proof(s,observations,a))
        assertNull(proof(s,JSONArray(observations.toString()).put(row("支付密码",listOf(10,10,200,60))),a))
    }

    @Test fun expandCannotBeClaimOrCollapseAndSwitchRequiresParallelSectionEvidence() {
        assertNotNull(proof(r=rows(label="展开全部规则"),a=request(label="展开全部规则",purpose="EXPAND_DETAILS")))
        assertNull(proof(r=rows(label="收起规则"),a=request(label="收起规则",purpose="EXPAND_DETAILS")))
        val b=listOf(500,820,660,870)
        val a=request(label="店铺优惠",purpose="SWITCH_SECTION",b=b)
        val r=rows(label="店铺优惠",b=b)
        assertNull(proof(r=r,a=a))
        r.put(row("平台优惠",listOf(200,820,360,870)))
        assertNotNull(proof(r=r,a=a))
    }

    @Test fun closeNeedsItsOwnSmallIndependentlyReadControlAndLocalOfferHeading() {
        val b=listOf(800,750,835,785)
        val a=request(label="×",purpose="CLOSE_VIEW",b=b)
        val r=rows(label="×",b=b)
        assertNotNull(proof(r=r,a=a))
        assertNull(proof(r=rows(label="收起规则",b=b),a=request(label="收起规则",purpose="CLOSE_VIEW",b=b)))
        assertNull(proof(r=JSONArray().put(row("×",b)),a=a))
    }

    @Test fun proofEqualityIncludesNativeBindingAndIndependentContext() {
        val(s,r,a)=arrowCase();val before=proof(s,r,a)!!
        val changed=JSONObject(s.toString());changed.getJSONArray("targets").getJSONObject(1).put("resourceId","another-id")
        val after=proof(changed,r,a)!!
        assertNotEquals(before,after)
        val changedText=JSONArray(r.toString());changedText.getJSONObject(0).put("text","此商品积分最高返101")
        assertNull(proof(s,changedText,a))
    }
}
