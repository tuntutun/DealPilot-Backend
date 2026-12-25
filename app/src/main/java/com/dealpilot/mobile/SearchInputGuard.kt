package com.dealpilot.mobile

import org.json.JSONObject

/** Recheck the bound controls, allowing suggestion and history rows to refresh. */
internal object SearchInputGuard {
    private fun nodes(s: JSONObject) = s.optJSONArray("targets")?.let { rows ->
        (0 until rows.length()).map { rows.getJSONObject(it) }
    }.orEmpty()
    private val separators=Regex("[,，\\s]")
    private val dismiss=Regex("^(?:关闭(?:按钮|弹窗|广告|浮层|窗口)?|跳过(?:广告)?|[×✕✖])$")
    private val dialog=Regex("poplayer|dialog|popupwindow|modal", RegexOption.IGNORE_CASE)
    private fun label(n: JSONObject) = GuidedSurface.navigationLabel(n.optString("text")).replace(separators, "")
    private fun signature(n: JSONObject): List<Any?> {
        val r = n.optJSONObject("bounds")
        return listOf(n.optString("text"), n.optString("value"), n.optString("resourceId"),
            n.optString("className"), n.optBoolean("clickable"), n.optBoolean("editable"),
            n.optBoolean("enabled", true), r?.optInt("left"), r?.optInt("top"),
            r?.optInt("right"), r?.optInt("bottom"))
    }
    /** Only Android's explicit hint bit lets a rotating suggestion replace text. */
    fun sameField(a:JSONObject,b:JSONObject):Boolean {
        if (a.optBoolean("hintShown")!=b.optBoolean("hintShown")) return false
        if (!a.optBoolean("hintShown")) return signature(a)==signature(b)
        return a.optBoolean("editable") && b.optBoolean("editable") &&
            a.optBoolean("enabled",true) && b.optBoolean("enabled",true) &&
            a.optString("className")==b.optString("className") &&
            a.optString("resourceId")==b.optString("resourceId") && a.box()==b.box()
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
    private val back = Regex("返回(?:上一页|按钮)?")
    private const val jd = "com.jingdong.app.mall"

    private fun header(s: JSONObject, all: List<JSONObject>): List<JSONObject> {
        val w = s.optInt("width"); val h = s.optInt("height")
        if (w <= 0 || h <= 0 || s.optBoolean("truncated")) return emptyList()
        return all.filter { n -> n.optJSONObject("bounds")?.let { r ->
            r.optInt("left") >= 0 && r.optInt("right") <= w && r.optInt("left") < r.optInt("right") &&
                r.optInt("top") >= 0 && r.optInt("bottom") <= h * .28 && r.optInt("top") < r.optInt("bottom")
        } == true }
    }

    /** Floating comparison only. Return the actual observed node, never a suggestion
     * or a synthetic point. The caller still has to rebind and verify the exact query. */
    fun submitTarget(s: JSONObject): JSONObject? {
        val all=nodes(s)
        if (s.optString("packageName")!=jd) return null
        val top=header(s,all)
        val field=top.singleOrNull { it.optBoolean("editable") } ?: return null
        if (top.any { ComparePage.localSearch.containsMatchIn(label(it)) }) return null
        val candidates=top.filter { n -> n.optBoolean("clickable") && n.optBoolean("enabled") &&
            !n.optBoolean("editable") && n.isNull("checked") && compareSubmit(n,top) }
        if (!field.optBoolean("enabled",true) || !s.optBoolean("screenReady") ||
            s.optBoolean("protectedShop") || GuidedSurface.protectedShop(s) ||
            all.any { modal(it) || it!==field && it.optBoolean("editable") } ||
            listOf("searchScope","search_scope").any { s.has(it) && s.optString(it)!="GLOBAL" }) return null
        val named=top.singleOrNull { !it.optBoolean("editable") && label(it) in setOf("搜索","搜索按钮") } ?: return null
        if (!named.optBoolean("enabled") || !named.isNull("checked")) return null
        val target=if (candidates.isNotEmpty()) candidates.singleOrNull() ?: return null
            else jdLabel(s,all,top,field,named) ?: return null
        if (overlaps(field,target) || all.any { it!==target && it.optBoolean("clickable") && overlaps(it,target) })
            return null
        // Higher windows are checked against live regions at dispatch, after hiding
        // DP's own overlay. Snapshot window rectangles may include inactive pixels.
        return target
    }

    /** JD sometimes exposes only a visible, enabled "搜索 按钮" without an action.
     * It must be the isolated right-hand control of the global search editor. */
    private fun jdLabel(s:JSONObject, all:List<JSONObject>, top:List<JSONObject>,
                        field:JSONObject, target:JSONObject):JSONObject? {
        if (field.optString("value").isBlank() || field.optBoolean("hintShown") ||
            target.optBoolean("clickable") || !target.has("clickable") || target.optBoolean("selected") ||
            target.optString("text").replace(separators,"") !in setOf("搜索","搜索按钮") ||
            top.count { back.matches(label(it)) }!=1 || all.none {
                it.optString("resourceId").startsWith("com.jd.lib.search.feature:id/") ||
                    it in top && (label(it)=="拍照购" || label(it).startsWith("AI搜索") ||
                        label(it).startsWith("智能模式") || label(it).startsWith("搜索京东商品"))
            }) return null
        val w=s.getInt("width"); val h=s.getInt("height")
        val box=target.box(); val editor=field.box()
        if (box.x<w*.62 || box.width !in w/20..w/3 || box.height !in h/80..h/11 ||
            editor.width<w*.3 || box.y-editor.y !in -h/32..h/10) return null
        // Do not fall through a disabled, actionable or unrelated wrapper to its child.
        var child=target
        val seen=mutableSetOf<String>()
        while (true) {
            val ref=child.optString("ref")
            if (ref.isBlank() || !seen.add(ref) || all.count { it.optString("ref")==ref }!=1) return null
            val parent=child.optString("parentRef")
            if (parent.isBlank() || parent=="null") break
            child=all.singleOrNull { it.optString("ref")==parent }?.takeIf {
                !it.optBoolean("clickable") && !it.optBoolean("editable") && it.optBoolean("enabled") &&
                    it.isNull("checked") && label(it).isBlank() && contains(it,child)
            } ?: return null
        }
        if (all.any { it!==target && overlaps(it,target) && label(it).isNotBlank() }) return null
        return target
    }

    private fun modal(n:JSONObject) = dismiss.matches(label(n)) ||
        dialog.containsMatchIn(n.optString("resourceId") + " " + n.optString("className"))

    private fun chrome(s: JSONObject, compare: Boolean, typing:Boolean): Chrome? {
        val all = nodes(s)
        val top = header(s,all)
        val field = top.singleOrNull { it.optBoolean("editable") && it.optBoolean("enabled", true) } ?: return null
        // After the home entry was opened, a transient back icon is not an editor identity.
        if ((!compare || !typing) && top.none { back.matches(label(it)) }) return null
        if (compare && (field.optBoolean("password") || !field.isNull("checked") ||
                listOf("searchScope","search_scope").any { s.has(it) && s.optString(it)!="GLOBAL" })) return null
        if (top.any { Regex("店内|搜本店|外卖搜索|秒送搜索|小时达搜索|附近门店搜索").containsMatchIn(label(it)) }) return null
        val submit = if (compare) {
            val candidates = top.filter { n -> n.optBoolean("clickable") && !n.optBoolean("editable") &&
                n.optBoolean("enabled",true) && compareSubmit(n,top) }
            if (!typing && candidates.size>1) return null
            if (candidates.isEmpty() && all.none { node ->
                    node.optString("resourceId").startsWith("com.jd.lib.search.feature:id/") ||
                        label(node) in setOf("搜索历史","历史搜索","搜索发现","最近搜索","猜你想搜") ||
                        node in top && (label(node)=="拍照购" || label(node).startsWith("AI搜索") ||
                            node===field && label(node).startsWith("搜索"))
                }) return null
            if (typing) null else if (s.optString("packageName")==jd) submitTarget(s) else candidates.singleOrNull()
        } else top.singleOrNull { n -> n.optBoolean("clickable") && !n.optBoolean("editable") && n.optBoolean("enabled", true) &&
            (Regex("搜索(?:按钮)?").matches(label(n)) || label(n).isBlank() && top.any { child ->
                child.optString("parentRef") == n.optString("ref") &&
                    Regex("搜索(?:按钮)?").matches(label(child)) && contains(n, child)
            }) } ?: return null
        if (compare) return Chrome(field,submit,emptyList())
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

    fun stable(before: JSONObject, after: JSONObject, target: JSONObject?, intent: String, compare: Boolean=false,
               rejected:(String)->Unit={}): Boolean {
        fun reject(reason:String):Boolean { rejected(reason); return false }
        if (target == null || intent !in setOf("TYPE_SEARCH", "SUBMIT_SEARCH") ||
            listOf("observerEpoch", "packageName", "windowId", "width", "height").any { before.opt(it) != after.opt(it) } ||
            after.optString("packageName") !in setOf("com.jingdong.app.mall", "com.taobao.taobao", "com.tmall.wireless") ||
            !after.optBoolean("screenReady") || after.optBoolean("protectedShop") || GuidedSurface.protectedShop(after))
            return reject("window_or_guard")
        val typing=intent=="TYPE_SEARCH"
        val old = chrome(before,compare,typing) ?: return reject("prior_controls")
        val current = chrome(after,compare,typing) ?: return reject("live_controls")
        if (compare && !sameField(old.field,current.field)) return reject("editor_changed")
        if (old.rows != current.rows) return reject("header_changed")
        val bound = if (typing) current.field else current.submit ?: return reject("missing_submit")
        if (!GuidedSurface.exactTarget(target, bound)) return reject("binding")
        if (compare && !typing && old.submit?.let { signature(it)==signature(bound) }!=true)
            return reject("submit_changed")
        if (compare && intent=="SUBMIT_SEARCH" && after.optString("packageName")==jd) {
            val prior=old.submit ?: return false
            if (!GuidedSurface.exactTarget(prior,bound) || prior.optBoolean("clickable")!=bound.optBoolean("clickable") ||
                target.optBoolean("clickable")!=bound.optBoolean("clickable")) return false
            if (!bound.optBoolean("clickable") && (current.field.optString("value").isBlank() ||
                    old.field.optBoolean("hintShown") || current.field.optBoolean("hintShown"))) return false
        }
        val all = nodes(after)
        // A modal can retain the editor under its backdrop. Never treat its
        // close button or a second input as ordinary suggestion-list motion.
        if (all.any { n -> n.optBoolean("editable") && n !== current.field }) return reject("multiple_editors")
        if (all.any(::modal)) return reject("modal")
        val previous = nodes(before).map(::signature).toSet()
        // A tall same-window layer may cover only the tap point or one edge of
        // the control. Any intersection is unsafe, even below the chrome cutoff.
        if (all.any { n -> (!compare || n!==current.field) && n.optBoolean("clickable") &&
                signature(n) !in previous && (overlaps(n,bound) || compare && overlaps(n,current.field)) }) return reject("overlap")
        return true
    }
}
