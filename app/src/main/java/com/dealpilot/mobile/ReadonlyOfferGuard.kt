package com.dealpilot.mobile

import org.json.JSONArray
import org.json.JSONObject
import kotlin.math.abs

/** A semantic proposal is untrusted. Only current, local control evidence can bind it.
 * No app identifier, product layout or fixed promotional label grants permission.
 */
internal object ReadonlyOfferGuard {
    data class Proposal(val frameRef:String,val handoffId:String,val purpose:String,val bounds:List<Int>,
                        val contextBounds:List<Int>,val label:String,val contextText:String,val expectedChange:String)
    data class Proof(val targetRef:String?,val controlText:String,val matchedContext:List<String>,
                     val controlBounds:List<Int>,val contextBounds:List<Int>,val purpose:String,val nativeSignature:String)
    private data class Row(val text:String,val box:List<Int>)
    private val expected=mapOf("OPEN_OFFERS" to "OFFER_VIEW_VISIBLE", "EXPAND_DETAILS" to "MORE_OFFER_DETAILS_VISIBLE",
        "SWITCH_SECTION" to "REQUESTED_SECTION_SELECTED", "CLOSE_VIEW" to "OFFER_VIEW_CLOSED")
    private val ref=Regex("[a-f0-9]{32}")
    private val offer=Regex("优惠|折扣|券|红包|返豆|京豆|积分|补贴|贴息|满减|减免|立减|明细|discount|coupon|reward|rebate",RegexOption.IGNORE_CASE)
    private val read=Regex("查看|详情|明细|规则|说明|优惠|折扣|全部|更多|展开|details|offers?|discount|more|expand|rules?",RegexOption.IGNORE_CASE)
    private val expand=Regex("展开|全部|更多|详情|明细|more|expand|details",RegexOption.IGNORE_CASE)
    private val unsafe=Regex("领取|领券|领红包|收下|拆红包|开通|认证|购买|加购|购物车|下单|订单|支付|付款|结算|勾选|全选|选择规格|切换规格|修改规格|数量|使用优惠|使用券|立即使用|去使用|兑换|订阅|删除|移除|清空|换购|以旧换新|claim|redeem|checkout|payment|buy|subscribe|add.to.cart",RegexOption.IGNORE_CASE)
    private val arrows=setOf(">","〉","》","＞","›","»","→","∨","﹀","⌄","v","V","へ","^","⌃","∧","↓")
    private val closes=setOf("关闭","关闭面板","关闭弹窗","关闭优惠","×","✕","✖","X","x","Close","close")
    // Only whitespace is ignored. Numeric punctuation and every eligibility word survive.
    private fun text(value:String)=value.replace(Regex("\\s+"),"")
    private fun area(b:List<Int>)=(b[2]-b[0]).toLong()*(b[3]-b[1])
    private fun inside(a:List<Int>,b:List<Int>)=a[0]>=b[0]&&a[1]>=b[1]&&a[2]<=b[2]&&a[3]<=b[3]
    private fun overlap(a:List<Int>,b:List<Int>)=minOf(a[2],b[2])>maxOf(a[0],b[0])&&minOf(a[3],b[3])>maxOf(a[1],b[1])
    private fun contains(b:List<Int>,x:Int,y:Int)=x>=b[0]&&x<b[2]&&y>=b[1]&&y<b[3]
    private fun box(raw:Any?,w:Int,h:Int):List<Int>? {
        val b=when(raw) {
            is JSONArray -> if(raw.length()==4&&(0..3).all { raw.opt(it) is Int })(0..3).map(raw::getInt) else return null
            is JSONObject -> listOf("left","top","right","bottom").let { keys ->
                if(keys.any { raw.opt(it) !is Int })return null else keys.map(raw::getInt) }
            else -> return null
        }
        return b.takeIf { it[0]>=0&&it[1]>=0&&it[2]<=w&&it[3]<=h&&it[0]<it[2]&&it[1]<it[3] }
    }
    private fun small(b:List<Int>,w:Int,h:Int)=area(b)<=w.toLong()*h*.04 && b[2]-b[0]<=w*.65 && b[3]-b[1]<=h*.12
    private fun geometry(p:Proposal,w:Int,h:Int)=w>0&&h>0&&small(p.bounds,w,h)&&inside(p.bounds,p.contextBounds)&&
        area(p.contextBounds)<=w.toLong()*h*.25&&p.contextBounds[3]-p.contextBounds[1]<=h*.22
    fun parse(args:JSONObject,w:Int,h:Int):Proposal? {
        if(w<=0||h<=0)return null
        val raw=args.optJSONObject("readonly_offer")?:return null
        val keys=setOf("frame_ref","handoff_id","purpose","bounds","context_bounds","label","context_text","expected_change")
        if(raw.keys().asSequence().toSet()!=keys || listOf("frame_ref","handoff_id","purpose","label","context_text","expected_change").any { raw.opt(it) !is String })return null
        val p=Proposal(raw.getString("frame_ref"),raw.getString("handoff_id"),raw.getString("purpose"),
            box(raw.opt("bounds"),w,h)?:return null,box(raw.opt("context_bounds"),w,h)?:return null,
            raw.getString("label"),raw.getString("context_text"),raw.getString("expected_change"))
        if(!ref.matches(p.frameRef)||!ref.matches(p.handoffId)||expected[p.purpose]!=p.expectedChange||
            p.label.length>80||p.contextText.isBlank()||p.contextText.length>240||unsafe.containsMatchIn(p.label)||
            !geometry(p,w,h)||args.opt("x") !is Int||args.opt("y") !is Int||
            args.getInt("x")!=(p.bounds[0]+p.bounds[2])/2||args.getInt("y")!=(p.bounds[1]+p.bounds[3])/2)return null
        return p
    }
    private fun nodeText(n:JSONObject)=listOf("text","contentDescription","description").map { n.optString(it) }.filter { it.isNotBlank() }.distinct().joinToString(" ")
    private fun interactiveRisk(n:JSONObject)=n.optBoolean("editable")||n.optBoolean("checkable")||!n.isNull("checked")||
        Regex("EditText|CheckBox|RadioButton|Switch|SeekBar|NumberPicker").containsMatchIn(n.optString("className"))||unsafe.containsMatchIn(nodeText(n))

    fun find(state:JSONObject,records:JSONArray,p:Proposal):Proof? {
        val w=state.optInt("width");val h=state.optInt("height")
        if(w<=0||h<=0||!geometry(p,w,h)||expected[p.purpose]!=p.expectedChange||state.optBoolean("protectedShop")||
            !state.optBoolean("screenReady",false)||GuidedSurface.protectedShop(state)||unsafe.containsMatchIn(p.label))return null
        val rawNodes=state.optJSONArray("targets")?:JSONArray()
        val nodes=(0 until rawNodes.length()).mapNotNull(rawNodes::optJSONObject)
        if(nodes.any { GuidedSurface.protectedImageText(nodeText(it)) })return null
        val rows=(0 until records.length()).mapNotNull { i ->
            val r=records.optJSONObject(i)?:return@mapNotNull null
            if(GuidedSurface.protectedImageText(r.optString("text")))return null
            val b=box(r.opt("bounds"),w,h)?:return@mapNotNull null
            Row(r.optString("text"),b)
        }
        val local=rows.filter { inside(it.box,p.contextBounds) }
        // The model must quote one whole independently read nearby row, not an
        // arbitrary substring that drops a limit or joins two different cards.
        val context=local.filter { text(it.text)==text(p.contextText) }.singleOrNull()?:return null
        if(!offer.containsMatchIn(context.text))return null
        val label=text(p.label)
        val exact=nodes.filter { box(it.opt("bounds"),w,h)==p.bounds }
        if(exact.size>1)return null
        val target=exact.singleOrNull()
        val nativeBoxes=nodes.mapNotNull { n -> box(n.opt("bounds"),w,h)?.let { n to it } }
        val byRef=nodes.filter { it.optString("ref").isNotBlank() }.groupBy { it.optString("ref") }
        if(byRef.values.any { it.size!=1 })return null
        fun chain(node:JSONObject):List<JSONObject>? {
            val found=mutableListOf<JSONObject>();val seen=mutableSetOf<String>();var next:JSONObject?=node
            while(next!=null) {
                val current=next;val id=current.optString("ref")
                if(id.isBlank()||!seen.add(id)||found.size>=24)return null
                found+=current
                val parent=if(current.isNull("parentRef"))"" else current.optString("parentRef")
                next=if(parent.isBlank())null else byRef[parent]?.singleOrNull()?:return null
            }
            return found
        }
        val ancestry=target?.let { chain(it)?:return null }.orEmpty()
        if(target!=null&&(!target.optBoolean("enabled",true)||target.optBoolean("selected")||interactiveRisk(target)))return null
        val x=(p.bounds[0]+p.bounds[2])/2;val y=(p.bounds[1]+p.bounds[3])/2
        val clickable=nativeBoxes.filter { (n,b) -> n.optBoolean("clickable")&&contains(b,x,y) }
        if(clickable.any { chain(it.first)==null })return null
        if(target!=null&&clickable.any { (n,_) -> ancestry.none { it===n } })return null
        if(ancestry.filter { it.optBoolean("clickable") }.any { n ->
                val b=box(n.opt("bounds"),w,h)
                b==null||!contains(b,x,y)||!inside(b,p.contextBounds)||interactiveRisk(n)||!n.optBoolean("enabled",true)
            })return null
        // A small safe-looking child cannot authorize a large, multi-purpose parent.
        if(clickable.any { (n,b) -> !inside(b,p.contextBounds)||area(b)>w.toLong()*h*.08||
                !n.optBoolean("enabled",true)||interactiveRisk(n) })return null
        val clickRefs=clickable.map { it.first.optString("ref") }.toSet()
        val relevant=nodes.filter { n ->
            n===target || chain(n)?.any { it.optString("ref") in clickRefs || it===target }==true
        }
        if(relevant.any(::interactiveRisk))return null
        val riskAreas=clickable.map { it.second }+listOf(p.bounds)
        if(rows.any { r -> riskAreas.any { overlap(r.box,it) }&&unsafe.containsMatchIn(r.text) })return null
        val targetName=target?.let { text(nodeText(it)) }.orEmpty()
        if(targetName.isNotEmpty()&&targetName!=label)return null
        val observed=local.filter { text(it.text)==label&&overlap(it.box,p.bounds)&&
            contains(it.box,x,y)&&area(it.box)<=area(p.bounds)*2&&area(p.bounds)<=area(it.box)*2&&
            listOf(0,2).all { side -> abs(it.box[side]-p.bounds[side])<=maxOf(3,(w*.004).toInt()) }&&
            listOf(1,3).all { side -> abs(it.box[side]-p.bounds[side])<=maxOf(3,(h*.004).toInt()) } }
        val nativeArrow=target!=null&&targetName.isEmpty()&&target.optString("className")=="android.widget.ImageView"&&
            (label.isEmpty()||label in arrows)&&clickable.isNotEmpty()
        if(nativeArrow&&!target!!.optBoolean("clickable")&&clickable.size!=1)return null
        if(!nativeArrow&&observed.size!=1)return null
        if(!nativeArrow&&(label.isEmpty()||local.count { text(it.text)==label }!=1))return null
        val verticalGap=maxOf(0,maxOf(context.box[1]-p.bounds[3],p.bounds[1]-context.box[3]))
        val horizontalGap=maxOf(0,maxOf(context.box[0]-p.bounds[2],p.bounds[0]-context.box[2]))
        val sharedRowParent=ancestry.drop(1).any { parent ->
            val b=box(parent.opt("bounds"),w,h)
            b!=null&&inside(b,p.contextBounds)&&inside(context.box,b)&&b[3]-b[1]<=h*.08
        }
        if(verticalGap>h*.07 || horizontalGap>w*.30&&!sharedRowParent)return null
        if(nativeArrow&&!sharedRowParent && (verticalGap>h*.025||horizontalGap>w*.12))return null
        if(!nativeArrow&&label in arrows&&(verticalGap>h*.025||horizontalGap>w*.12))return null
        when(p.purpose) {
            "OPEN_OFFERS" -> if(label !in arrows&&!nativeArrow&&!read.containsMatchIn(label))return null
            "EXPAND_DETAILS" -> if(label !in arrows&&!nativeArrow&&!expand.containsMatchIn(label) ||
                Regex("收起|折叠|collapse",RegexOption.IGNORE_CASE).containsMatchIn(label))return null
            "CLOSE_VIEW" -> if(label !in closes||p.bounds[2]-p.bounds[0]>w*.15||p.bounds[3]-p.bounds[1]>h*.07)return null
            "SWITCH_SECTION" -> {
                if(label in arrows||label in closes||nativeArrow)return null
                val sameBand=local.filter { r -> text(r.text)!=label&&!unsafe.containsMatchIn(r.text)&&
                    small(r.box,w,h)&&minOf(r.box[3],p.bounds[3])>maxOf(r.box[1],p.bounds[1]) }
                val siblings=target?.optString("parentRef")?.takeIf { it.isNotBlank() }?.let { parent ->
                    nativeBoxes.filter { (n,b) -> n!==target&&n.optString("parentRef")==parent&&
                        nodeText(n).isNotBlank()&&!interactiveRisk(n)&&small(b,w,h)&&inside(b,p.contextBounds)&&
                        minOf(b[3],p.bounds[3])>maxOf(b[1],p.bounds[1]) }
                }.orEmpty()
                if(siblings.isEmpty()&&sameBand.none { offer.containsMatchIn(it.text) })return null
            }
            else -> return null
        }
        val signature=(ancestry+relevant).distinct().map { n ->
            listOf(n.optString("ref"),n.optString("parentRef"),nodeText(n),n.optString("resourceId"),n.optString("className"),
                box(n.opt("bounds"),w,h),n.optBoolean("clickable"),n.optBoolean("enabled",true),n.optBoolean("selected")).joinToString("|")
        }.sorted().joinToString("\n")+"\nocr_context:"+context.box+"\nocr_control:"+observed.map { it.box }
        return Proof(target?.optString("ref")?.takeIf { it.isNotBlank() },observed.singleOrNull()?.text?:targetName,
            listOf(context.text),p.bounds.toList(),p.contextBounds.toList(),p.purpose,signature)
    }
}
