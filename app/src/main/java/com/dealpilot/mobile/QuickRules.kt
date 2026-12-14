package com.dealpilot.mobile

import org.json.JSONArray
import org.json.JSONObject
import kotlin.math.abs

internal data class QuickChoice(
    val text:String, val left:Int, val top:Int, val right:Int, val bottom:Int,
    val field:Boolean=false, val check:Boolean?=null
) {
    val x get()=(left+right)/2
    val y get()=(top+bottom)/2
    val label get()=text.replace(Regex("\\s+"),"")
    fun near(other:QuickChoice, width:Int) =
        label==other.label && abs(x-other.x)<width/40 && abs(y-other.y)<width/40
    fun contains(px:Int,py:Int)=px in left..right && py in top..bottom
}

internal data class QuickFrame(
    val site:String, val windowId:Int, val width:Int, val height:Int,
    val choices:List<QuickChoice>, val jpeg:ByteArray, val revision:Int
) {
    val labels get()=choices.map { it.label }.toSet()
    fun list()=JSONArray().also { list ->
        choices.forEachIndexed { i,item -> list.put(JSONArray(listOf(i,item.text.take(110),item.x,item.y))) }
    }
    fun has(vararg names:String)=choices.any { it.label in names }
    fun exact(vararg names:String)=choices.filter { it.label in names }.distinctBy { it.x/24 to it.y/24 }.singleOrNull()
    fun cartPage() = choices.any { it.label.contains("购物车") } &&
        choices.any { it.y>height*2/3 && (it.label.contains("结算") || it.label.contains("合计") || it.label=="全选") }
    fun stableContent(other:QuickFrame, row:QuickChoice?=null):Boolean {
        if (width!=other.width || height!=other.height || windowId!=other.windowId || revision!=other.revision) return false
        val anchors=choices.filter { it.label.length>=2 && it.check==null && !it.field &&
            if(row==null) it.y in height/8..height*9/10 else abs(it.y-row.y)<width/5 }
        return anchors.isNotEmpty() && anchors.count { other.match(it)!=null }*3 >= anchors.size*2
    }
    fun sameCart(other:QuickFrame):Boolean {
        if (!cartPage() || !other.cartPage() || !stableContent(other))return false
        fun unchanged(a:QuickFrame,b:QuickFrame)=a.choices.filter {
            it.check!=null || it.y>height*3/4 && it.label.any(Char::isDigit) &&
                (it.label.contains("合计") || it.label.contains("结算") || it.label.contains('¥') || it.label.contains('￥'))
        }.all { b.match(it)!=null }
        return unchanged(this,other) && unchanged(other,this)
    }
    fun match(box:QuickChoice) = choices.filter { it.near(box,width) }
        .minByOrNull { abs(it.x-box.x)+abs(it.y-box.y) }
    fun target(result:JSONObject)=choices.getOrNull(result.optInt("choice",-1))
    fun hasMarker(marker:String)=choices.any { it.label==marker || (marker=="领券中心" && it.label=="限时加补券" && site=="jd") }
    fun campaignButton(page:String, action:String):QuickChoice? {
        if (!hasMarker(page)) return null
        val matches=mutableListOf<QuickChoice>()
        for(item in choices) {
            if(item.label==action && matches.none { item.near(it,width) }) matches.add(item)
        }
        if (site=="jd" && page=="领券中心") {
            val area=choices.firstOrNull { it.label=="限时加补券" }
            if (area!=null) return matches.singleOrNull { it.x>area.x && abs(it.y-area.y)<width/18 }
        }
        return matches.singleOrNull()
    }
}

/** The model selects a line or a checkbox from the current frame, never an arbitrary point. */
internal object QuickRules {
    private val danger=Regex("支付|付款|购买|下单|订单|确认收货|买单|先用|立即买|立即抢|抢单|预订|预定|定金|订金|付费|免付|签约|转账|红包提现|开通|续费|授权|订阅|兑换|金币|扣费|充值|关注|分享|邀请|同意|免密|验证|删除|清空|移入|结算|拼单|拼团|抢购|先用后付|白条|秒杀价购买|选服务|保障服务|增值服务|去使用|签到|发起拼|入会|[￥¥]购")
    val gates=setOf("立即登录","请先登录","短信登录","登录后领取","安全验证","滑块验证","请输入验证码","身份验证","登录/注册")
    val dismissals=setOf("关闭广告","跳过广告","关闭弹窗","暂不需要","我知道了","关闭","暂不升级")
    private val adds=setOf("加入购物车","加购物车","加入购物袋","加购","添加到购物车","确认加入购物车","确定加入购物车")
    private val entries=setOf("领券","领券中心","领券大厅","优惠券中心","天天领券","去领券","百亿补贴领券中心")
    fun guarded(label:String)=danger.containsMatchIn(label)
    fun allowed(op:String,frame:QuickFrame,c:QuickChoice,plan:JSONObject=JSONObject(),added:Boolean=false,armed:Boolean=false):Boolean {
        val t=c.label
        if (c.x !in 1 until frame.width || c.y !in 1 until frame.height || c.right<=c.left || c.bottom<=c.top ||
            t.isEmpty() || guarded(t) || frame.labels.any { it in gates }) return false
        if (frame.labels.any { it in setOf("确认订单","订单确认","收银台","提交订单","确认支付","输入支付密码","支付方式") }) return false
        if (c.check!=null && op !in setOf("mark","unmark") || c.field && op!="search") return false
        val page=plan.optString("page")
        val match=plan.optBoolean("matched")
        val selected=plan.optBoolean("selected")
        if (frame.choices.any { it!=c && it.contains(c.x,c.y) && it.text.length<48 && guarded(it.label) }) return false
        if (op !in setOf("free","entry","coupon") && (t in QuickPolicy.free || t in entries || t in adds && op !in setOf("add","confirm_add") || t.contains("领取"))) return false
        return when(op) {
            "free" -> ((t in QuickPolicy.free && plan.has("pageMarker")) ||
                (match && page in setOf("coupon","detail","sku") &&
                    (t in QuickPolicy.free || page=="coupon" && t in setOf("立即领取","领取","领取优惠券")))) &&
                frame.choices.none { it.y in c.top-frame.width/16..c.bottom+frame.width/16 &&
                    Regex("开通|续费|授权|支付|付费|兑换|关注|分享|入会|订阅|做任务|签到|消耗|积分抵|充值|先买").containsMatchIn(it.label) }
            "entry" -> t in entries || t==plan.optString("pageMarker")
            "dismiss" -> t in dismissals
            "coupon" -> !added && page in setOf("detail","sku") && match && t in entries+setOf("优惠券","领优惠券","领取优惠券")
            "result" -> !added && page=="results" && t.length>=3 && c.y>frame.height/11
            "options" -> !added && match && page=="detail" &&
                (t.startsWith("已选") || t.startsWith("选择") || t in setOf("规格","尺码","选规格","颜色分类"))
            "variant" -> !added && match && page=="sku" && t !in adds && t !in SelectedSkuCart.confirmLabels && t.length<=78 &&
                t !in setOf("确认加购","完成","全选","搜索","下一步","+","-","购物车","选购","结账","确定选择")
            "add" -> !added && match && selected && page in setOf("sku","detail") && t in adds
            "confirm_add" -> !added && armed && match && selected && page=="sku" && t in adds+SelectedSkuCart.confirmLabels+"确认加购" &&
                frame.labels.none { it in setOf("确认订单","提交订单","支付方式","收货地址","去付款") }
            "cart" -> t in setOf("去购物车","购物车","查看购物车","去购物车看看","查看购物袋","购物袋")
                || t.matches(Regex("购物车[0-9]{1,3}\\+?"))
            "mark","unmark" -> page=="cart" && frame.cartPage() && c.check!=null && c.check==(op=="unmark") &&
                c.x<frame.width/5 && c.y in frame.height/9..frame.height*83/100 &&
                (op=="unmark" || match && selected) && frame.choices.none {
                    it.label in setOf("全选","全不选","删除") && abs(it.y-c.y)<frame.width/15
                }
            "search" -> !added && c.y<frame.height/3 && t.length<49 && (c.field || t !in setOf("购物车","全选","返回","登录","关闭","确定","确认")) && page in setOf("home","results","search","detail")
            "submit" -> !added && (t=="搜索" || t=="搜一搜" || t=="搜同款") && c.y<frame.height/3
            else -> false
        }
    }

    fun hint(code:String)=when(code) {
        "focus" -> "请保持目标应用在前台"
        "window" -> "请关闭分屏或其他窗口后重试"
        "keyboard" -> "请收起键盘再识别"
        "changed" -> "画面已变化，请停留在目标页重试"
        "capture" -> "系统截图失败，请检查屏幕辅助"
        "model" -> "模型请求失败，请重试"
        "timeout" -> "模型响应超时，请重试"
        "network" -> "未连接到识别服务，请检查网络"
        "control","action","format" -> "模型未返回可核对的操作"
        "mismatch" -> "未核实同款、规格或数量"
        "cart" -> "未确认购物车单品实付合计"
        "permission" -> "设备登录已失效，请在 DP 设置中重新连接"
        "configuration" -> "模型服务尚未配置，请检查服务端连接"
        "incomplete" -> "请展开已选规格，让商品型号和选中项同时可见"
        else -> "暂时无法核实，请重试"
    }
}
