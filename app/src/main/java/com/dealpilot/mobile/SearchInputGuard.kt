package com.dealpilot.mobile

import org.json.JSONObject

/** Suggestion/history rows may refresh after typing; the actual search chrome may not. */
internal object SearchInputGuard {
    private fun nodes(s: JSONObject) = s.optJSONArray("targets")?.let { rows ->
        (0 until rows.length()).map { rows.getJSONObject(it) }
    }.orEmpty()
    private fun label(n: JSONObject) = GuidedSurface.navigationLabel(n.optString("text"))
        .replace(Regex("[,，\\s]"), "")
    private fun signature(n: JSONObject): List<Any?> {
        val r = n.optJSONObject("bounds")
        return listOf(n.optString("text"), n.optString("value"), n.optString("resourceId"),
            n.optString("className"), n.optBoolean("clickable"), n.optBoolean("editable"),
            n.optBoolean("enabled", true), r?.optInt("left"), r?.optInt("top"),
            r?.optInt("right"), r?.optInt("bottom"))
    }
    private fun contains(parent: JSONObject, child: JSONObject): Boolean {
        val a = parent.optJSONObject("bounds") ?: return false
        val b = child.optJSONObject("bounds") ?: return false
        return a.optInt("left") <= b.optInt("left") && a.optInt("top") <= b.optInt("top") &&
            a.optInt("right") >= b.optInt("right") && a.optInt("bottom") >= b.optInt("bottom")
    }
    private fun overlaps(first: JSONObject, second: JSONObject): Boolean {
        val a = first.optJSONObject("bounds") ?: return false
        val b = second.optJSONObject("bounds") ?: return false
        return maxOf(a.optInt("left"), b.optInt("left")) < minOf(a.optInt("right"), b.optInt("right")) &&
            maxOf(a.optInt("top"), b.optInt("top")) < minOf(a.optInt("bottom"), b.optInt("bottom"))
    }
    private data class Chrome(val field: JSONObject, val submit: JSONObject?, val rows: List<List<Any?>>)
    private fun chrome(s: JSONObject, compare: Boolean): Chrome? {
        val w = s.optInt("width"); val h = s.optInt("height")
        if (w <= 0 || h <= 0 || s.optBoolean("truncated")) return null
        val all = nodes(s)
        val top = all.filter { n -> n.optJSONObject("bounds")?.let { r ->
            r.optInt("left") >= 0 && r.optInt("right") <= w && r.optInt("left") < r.optInt("right") &&
                r.optInt("top") >= 0 && r.optInt("bottom") <= h * .28 && r.optInt("top") < r.optInt("bottom")
        } == true }
        val field = top.singleOrNull { it.optBoolean("editable") && it.optBoolean("enabled", true) } ?: return null
        if (top.none { Regex("返回(?:上一页|按钮)?").matches(label(it)) }) return null
        if (top.any { Regex("店内|搜本店|外卖搜索|秒送搜索|小时达搜索|附近门店搜索").containsMatchIn(label(it)) }) return null
        val submit = if (compare) {
            val candidates = top.filter { n -> n.optBoolean("clickable") && !n.optBoolean("editable") &&
                n.optBoolean("enabled",true) && compareSubmit(n,top) }
            if (candidates.size>1) return null
            if (candidates.isEmpty() && all.none { node ->
                    node.optString("resourceId").startsWith("com.jd.lib.search.feature:id/") ||
                        label(node) in setOf("搜索历史","历史搜索","搜索发现","最近搜索","猜你想搜") ||
                        node in top && (label(node)=="拍照购" || label(node).startsWith("AI搜索") ||
                            node===field && label(node).startsWith("搜索"))
                }) return null
            candidates.singleOrNull()
        } else top.singleOrNull { n -> n.optBoolean("clickable") && !n.optBoolean("editable") && n.optBoolean("enabled", true) &&
            (Regex("搜索(?:按钮)?").matches(label(n)) || label(n).isBlank() && top.any { child ->
                child.optString("parentRef") == n.optString("ref") &&
                    Regex("搜索(?:按钮)?").matches(label(child)) && contains(n, child)
            }) } ?: return null
        // Search controls can occupy two rows (JD). Use their actual bottom edge,
        // not 28% of screen height, which also contains history and suggestions.
        val bottom = maxOf(field.getJSONObject("bounds").getInt("bottom"), submit?.getJSONObject("bounds")?.getInt("bottom") ?: 0)
        val rows = top.filter { it.getJSONObject("bounds").getInt("bottom") <= bottom }
            .map(::signature).sortedBy { it.toString() }
        return Chrome(field, submit, rows)
    }
    // The label may be inside a non-clickable wrapper. Only bind a unique, named control.
    fun compareSubmit(n: JSONObject, nodes: List<JSONObject>): Boolean {
        fun search(node: JSONObject) = label(node) in setOf("搜索","搜索按钮")
        if (label(n).isNotBlank()) return search(n)
        var current = n
        repeat(3) {
            val id=current.optString("ref").ifEmpty { return false }
            val child=nodes.singleOrNull { it.optString("parentRef")==id } ?: return false
            if (!contains(current,child) || child.optBoolean("clickable") || child.optBoolean("editable") ||
                !child.optBoolean("enabled",true)) return false
            if (label(child).isNotBlank()) return search(child)
            current=child
        }
        return false
    }

    fun stable(before: JSONObject, after: JSONObject, target: JSONObject?, intent: String, compare: Boolean=false): Boolean {
        if (target == null || intent !in setOf("TYPE_SEARCH", "SUBMIT_SEARCH") ||
            listOf("observerEpoch", "packageName", "windowId", "width", "height").any { before.opt(it) != after.opt(it) } ||
            after.optString("packageName") !in setOf("com.jingdong.app.mall", "com.taobao.taobao", "com.tmall.wireless") ||
            !after.optBoolean("screenReady") || after.optBoolean("protectedShop") || GuidedSurface.protectedShop(after)) return false
        val old = chrome(before,compare) ?: return false
        val current = chrome(after,compare) ?: return false
        if (old.rows != current.rows) return false
        val bound = if (intent == "TYPE_SEARCH") current.field else current.submit ?: return false
        if (!GuidedSurface.exactTarget(target, bound)) return false
        val all = nodes(after)
        // A modal can retain the editor under its backdrop. Never treat its
        // close button or a second input as ordinary suggestion-list motion.
        if (all.any { n -> n.optBoolean("editable") && n !== current.field ||
                Regex("^(?:关闭(?:按钮|弹窗|广告|浮层|窗口)?|跳过(?:广告)?|[×✕✖])$").matches(label(n)) ||
                Regex("poplayer|dialog|popupwindow|modal", RegexOption.IGNORE_CASE)
                    .containsMatchIn(n.optString("resourceId") + " " + n.optString("className")) }) return false
        val previous = nodes(before).map(::signature).toSet()
        // A tall same-window layer may cover only the tap point or one edge of
        // the control. Any intersection is unsafe, even below the chrome cutoff.
        if (all.any { n -> n.optBoolean("clickable") && signature(n) !in previous && overlaps(n, bound) }) return false
        return true
    }
}
