package com.dealpilot.mobile

import org.json.JSONArray
import org.json.JSONObject
import java.net.URI
import java.time.LocalDate

/** Narrow capabilities for the user-started shortcuts, never used by the generic click executor. */
internal object QuickPolicy {
    val apps = linkedMapOf(
        "jd" to "com.jingdong.app.mall", "tb" to "com.taobao.taobao", "pd" to "com.xunmeng.pinduoduo",
        "mt" to "com.sankuai.meituan", "dd" to "com.sdu.didi.psnger", "hx" to "com.huaxiaozhu.rider",
        "gd" to "com.autonavi.minimap", "fz" to "com.taobao.trip", "tc" to "com.tongcheng.android"
    )
    val names = mapOf("jd" to "京东", "tb" to "淘宝", "pd" to "拼多多", "mt" to "美团",
        "dd" to "滴滴", "hx" to "花小猪", "gd" to "高德", "fz" to "飞猪", "tc" to "同程")
    val shops = setOf("jd", "tb", "pd")
    val categories = linkedMapOf("food" to listOf("mt","tb","jd"), "shop" to listOf("tb","jd","pd"),
        "flash" to listOf("mt","tb"), "ride" to listOf("hx","dd","gd"), "stay" to listOf("fz","dd","tc"),
        "flight" to listOf("dd","tc"))
    val ids = categories.flatMap { (category, sites) -> sites.map { "$it-$category" } }
    private val domains = mapOf("jd" to listOf("jd.com"), "tb" to listOf("taobao.com", "tmall.com"),
        "pd" to listOf("pinduoduo.com", "yangkeduo.com"), "mt" to listOf("meituan.com"),
        "dd" to listOf("didiglobal.com", "xiaojukeji.com"), "hx" to listOf("xiaojukeji.com"),
        "gd" to listOf("amap.com"), "fz" to listOf("fliggy.com"), "tc" to listOf("ly.com"))
    val free = setOf("一键领取","一键领券","一键领神券","一键全领","全部领取","免费领取")
    val dismiss = setOf("关闭广告", "跳过广告")
    val login = setOf("立即登录", "登录", "验证码登录", "短信登录", "请先登录", "请登录")
    private val dangerous = Regex("开通|续费|授权|付费|支付|去结算|下单|订阅|购买会员|兑换|金币|扣费|充值|先关注|邀请好友|分享后|做任务|签到后|同意并|免密|先买|人脸|验证码|滑块|安全验证|先下单")
    private val receipt = Regex("^(?:恭喜[你您][，,！!]?)?(?:已成功领取|成功领取|领取成功|已领取|领取了|领券成功|成功领到)[，,:：！! ]*([1-9][0-9]{0,2}) *张(?:优惠券|券|神券)?[！!。]?$")
    fun count(text: String) = receipt.matchEntire(text.trim())?.groupValues?.get(1)?.toIntOrNull()
    fun unsafe(labels: Collection<String>) = labels.any { dangerous.containsMatchIn(it) }
    fun site(pkg: String?) = apps.entries.firstOrNull { it.value == pkg }?.key
    fun route(id: String, data: JSONObject): Boolean {
        if (id !in ids || data.optString("action") !in free) return false
        val marker = data.optString("page")
        if (marker.length !in 2..40 || marker in free || dangerous.containsMatchIn(marker)) return false
        val site = id.substringBefore('-')
        if (!data.has("url")) return id == "$site-shop" && data.optString("entry") == "领券中心" && marker == "领券中心"
        val uri = runCatching { URI(data.getString("url")) }.getOrNull() ?: return false
        val host = uri.host?.lowercase() ?: return false
        return uri.scheme == "https" && uri.rawUserInfo == null && uri.port == -1 &&
            domains[site].orEmpty().any { host == it || host.endsWith(".$it") }
    }
    fun queue(available: Collection<String>, selected: Set<String>, locked: Set<String>) =
        apps.keys.flatMap { site -> ids.filter { it.startsWith("$site-") && it in available && it in selected && it !in locked } }

    fun ranks(prices: JSONObject): List<Pair<String, Long>> = shops.mapNotNull { site ->
        prices.optJSONObject(site)?.optLong("minor")?.takeIf { it > 0 }?.let { site to it }
    }.sortedBy { it.second }
}

/** Commit before sending a click. A crash or a late receipt must not cause an automatic replay. */
internal class QuickLedger(private val data: JSONObject, private val save: (String) -> Boolean) {
    private val day get() = LocalDate.now().toString()
    val selected get() = if (data.has("selection")) strings(data.optJSONArray("selection")) else QuickPolicy.ids.toSet()
    val total get() = data.optLong("total")
    val history get() = data.optJSONArray("history") ?: JSONArray()
    val enabled get() = data.optBoolean("enabled")
    fun setEnabled(value: Boolean) = write("enabled", value)
    fun select(ids: Set<String>) = write("selection", JSONArray(ids.intersect(QuickPolicy.ids.toSet()).toList()))
    private fun write(key: String, value: Any): Boolean {
        data.put(key, value)
        return save(data.toString())
    }
    fun locked(date: String = day) = if (data.optString("day") == date) strings(data.optJSONArray("done")) + pending(date) else emptySet()
    fun pending(date: String = day) = if (data.optString("day") == date) strings(data.optJSONArray("pending")) else emptySet()
    fun begin(id: String, date: String = day): Boolean {
        if (id !in QuickPolicy.ids || id in locked(date)) return false
        if (data.optString("day") != date) data.put("day",date).put("done",JSONArray()).put("pending",JSONArray())
        return write("pending", JSONArray((pending(date) + id).toList()))
    }
    fun finish(id: String, count: Int?, confirmedFailure: Boolean = false) {
        val date = data.optString("day")
        if (id !in pending(date)) return
        val done = locked(date) - pending(date)
        if (!confirmedFailure) {
            data.put("done", JSONArray((done + id).toList()))
            if (count != null && count in 1..999) data.put("total", total + count)
        }
        write("pending", JSONArray((pending(date) - id).toList()))
    }
    val latest get() = data.optJSONObject("latest")
    fun record(id: String, target: String, prices: JSONObject, skipped: JSONObject = JSONObject(), query: String = "") {
        val rows = JSONArray().put(JSONObject().put("id",id).put("target",target).put("prices",JSONObject(prices.toString())))
        rows.getJSONObject(0).put("skipped",JSONObject(skipped.toString())).put("query",query)
        data.put("latest",rows.getJSONObject(0))
        val previous = history
        for (index in 0 until previous.length()) {
            val row = previous.optJSONObject(index) ?: continue
            if (row.optString("id") != id && rows.length() < 30) rows.put(row)
        }
        write("history", rows)
    }
    companion object {
        fun strings(items: JSONArray?) = (0 until (items?.length() ?: 0)).map { items!!.optString(it) }.toSet()
    }
}
