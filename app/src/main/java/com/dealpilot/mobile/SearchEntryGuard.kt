package com.dealpilot.mobile

import org.json.JSONObject

/** Revalidate the global home entry itself, not rotating feed/hint text around it. */
internal object SearchEntryGuard {
    private fun nodes(s: JSONObject) = s.optJSONArray("targets")?.let { a ->
        (0 until a.length()).map { a.getJSONObject(it) }
    }.orEmpty()
    private fun label(n: JSONObject) = GuidedSurface.navigationLabel(n.optString("text"))
        .replace(Regex("[,，\\s]"), "")
    private fun signature(n: JSONObject): List<Any?> {
        val r=n.optJSONObject("bounds")
        return listOf(n.optString("text"),n.optString("resourceId"),n.optString("className"),
            n.optBoolean("clickable"),n.optBoolean("editable"),n.optBoolean("enabled"),
            r?.optInt("left"),r?.optInt("top"),r?.optInt("right"),r?.optInt("bottom"))
    }
    fun hasNavigation(s: JSONObject): Boolean {
        val h=s.optInt("height"); val rows=nodes(s)
        if (rows.any { n -> (n.optJSONObject("bounds")?.optInt("top") ?: h) < h*.28 &&
                (n.optBoolean("editable") || Regex("店内|搜本店|外卖搜索|秒送搜索|小时达搜索|附近门店搜索").containsMatchIn(label(n))) }) return false
        val footer=rows.filter { (it.optJSONObject("bounds")?.optInt("top") ?: 0) > h*.78 }.map(::label)
        return listOf(Regex("首页(?:首页)?(?:已选中|未选中|按钮)*"),Regex("购物车(?:\\d+\\+?)?(?:已选中|未选中|按钮)*"),
            Regex("我的(?:淘宝|天猫|京东)?(?:已选中|未选中|按钮)*")).count { p -> footer.any(p::matches) } >= 2
    }
    fun stable(before: JSONObject, after: JSONObject, target: JSONObject?) =
        refusal(before,after,target)==null

    // A named Taobao field shares its row with a separate right-hand submit
    // button. Judge the field itself, not the fraction of the entire screen.
    fun shapeRefusal(state:JSONObject,target:JSONObject):String? {
        val r=target.optJSONObject("bounds") ?: return "bounds"
        val w=state.optInt("width"); val h=state.optInt("height")
        val left=r.optInt("left"); val right=r.optInt("right")
        val top=r.optInt("top"); val bottom=r.optInt("bottom")
        if (left<0 || right>w || top<0 || bottom>h*.28 || right<=left || bottom<=top) return "region"
        if (bottom-top>h*.10) return "height"
        if (state.optString("packageName")==Store.TB.pkg) {
            if (left>=w/2 || right<=w/2 || bottom-top<w/32 || right-left<3*(bottom-top)) return "shape"
        } else if (right-left<w*.55) return "width"
        return null
    }

    // Only constant codes leave this function. Never log the home hint or search text.
    fun refusal(before:JSONObject,after:JSONObject,target:JSONObject?):String? {
        target ?: return "entry_missing"
        if (listOf("packageName","windowId","width","height").any { before.opt(it) != after.opt(it) } ||
            before.optString("packageName") !in setOf("com.jingdong.app.mall","com.taobao.taobao","com.tmall.wireless") ||
            !hasNavigation(before) || !hasNavigation(after)) return "navigation"
        if (!target.optBoolean("clickable") || target.optBoolean("editable") || !target.optBoolean("enabled") ||
            target.optBoolean("password") || !target.isNull("checked"))
            return "disabled"
        if (label(target) !in setOf("搜索栏","搜索框","搜索商品","搜索宝贝")) return "role"
        shapeRefusal(after,target)?.let { return it }
        val key=signature(target)
        if (nodes(before).count { signature(it)==key }!=1 || nodes(after).count { signature(it)==key }!=1)
            return "signature"
        return null
    }
}
