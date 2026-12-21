package com.dealpilot.mobile

import org.json.JSONObject

/** Only the floating comparison uses this resolver. The chat's navigation guard stays separate. */
internal object JdHomeSearch {
    private val bars=setOf("搜索栏","搜索框","搜索商品","搜索宝贝")
    private val tabs=listOf(Regex("首页(?:首页)?(?:已选中|未选中)*"),Regex("购物车(?:\\d+\\+?)?(?:已选中|未选中)*"),
        Regex("我的(?:京东)?(?:已选中|未选中)*"))
    private val modal=Regex("poplayer|dialog|popupwindow|modal",RegexOption.IGNORE_CASE)
    private val hazard=Regex("活动|开心收下|subscribe|checkout",RegexOption.IGNORE_CASE)
    private val separators=Regex("[,，\\s]")
    private fun compact(p:ComparePage,n:JSONObject)=p.label(n).replace(separators,"")

    fun hasNavigation(p:ComparePage, words:List<Cell>):Boolean {
        val items=words.filter { it.y > p.height*.78 }.mapNotNull { word ->
            val label=word.label.replace(separators,"")
            tabs.firstOrNull { it.matches(label) }?.let { it to word.y }
        }
        return items.any { (tab,y) -> items.any { (other,dy) ->
            tab!=other && kotlin.math.abs(dy-y)<p.height/18
        } }
    }

    private fun usable(p:ComparePage)=p.pkg==Store.JD.pkg && p.state.optBoolean("screenReady") &&
        !p.state.optBoolean("protectedShop") && !p.state.optBoolean("truncated") &&
        !p.protected && !p.blocked && !p.sheet && p.globalSearch && !p.resultsHeader &&
        !GuidedSurface.popupClose(p.state) && !GuidedSurface.offerSurface(p.state) &&
        p.nodes.none { n ->
            n.optBoolean("editable") && n.box().top<p.height*.28 ||
                modal.containsMatchIn(n.optString("className")+" "+n.optString("resourceId"))
        }

    fun homeTab(p:ComparePage):JSONObject? {
        if (!usable(p) || p.jdSearchHome) return null
        val home=p.nodes.singleOrNull { n ->
            compact(p,n) in setOf("首页","首页未选中") && n.box().top>p.height*.78 &&
                n.box().right<=p.width*.3 && n.optBoolean("clickable") && n.optBoolean("enabled") &&
                !n.optBoolean("editable") && !n.optBoolean("selected") && n.isNull("checked")
        } ?: return null
        // When a warm start restores the cart, its header search is local to that cart.
        if (p.isCartSurface() || GuidedSurface.isCart(p.state))
            return home.takeIf { GuidedSurface.searchHomeTarget(p.state,it) }
        if (p.detail && !p.jdMainFrame || !Box(0,0,p.width,p.height).contains(home.box())) return null
        val adjacent=p.nodes.filter { it.box().left>=home.box().right &&
            kotlin.math.abs(it.box().top-home.box().top)<p.height*.015 }.map { compact(p,it) }
        return home.takeIf { tabs.drop(1).all { pattern -> adjacent.any(pattern::matches) } }
    }

    /** A MAIN classification alone cannot authorize a tap. Recheck all live evidence
     * on each frame and again on the bound tree. Only the selected Home tab qualifies. */
    fun afterMain(p:ComparePage, window:Int):ComparePage {
        if (p.window!=window || !p.jdMainFrame || !JdSearchLanding.canInspect(p) ||
            !hasNavigation(p,p.cells) || p.nodes.none { n ->
                val text=compact(p,n)
                n.box().top>p.height*.78 && n.box().right<=p.width*.30 &&
                    tabs.first().matches(text) && !text.contains("未选中") &&
                    (n.optBoolean("selected") || text.contains("已选中"))
            }) return p
        return ComparePage(p.state,p.frame,true,confirmedHome=true)
    }

    fun entry(p:ComparePage, reject:((String)->Unit)?=null):JSONObject? {
        fun denied(reason:String):JSONObject? { reject?.invoke(reason); return null }
        if (p.isCartSurface() || CartSurface.hasHeading(p.state) || !usable(p) || GuidedSurface.isCart(p.state))
            return denied("surface")
        val footer=p.nodes.filter { it.box().top>p.height*.78 }.mapNotNull { n ->
            val label=compact(p,n)
            val tab=tabs.firstOrNull { it.matches(label) } ?: return@mapNotNull null
            tab to n.box().top
        }
        if (footer.distinctBy { it.first }.size<2) return denied("navigation")
        val bottom=footer.minOf { it.second }
        // JD's home feed can have a small add icon above the tabs. A purchase bar is a different page.
        val lower=p.cells.filter { it.y>p.height*.65 &&
            it.label in setOf("加入购物车","加购物车","选规格","立即购买","加入购物袋","马上购买") }
        if (lower.any { c ->
                // A small standalone feed action above the selected bottom tab is not
                // a fixed purchase bar. Reject large, paired or tab-overlapping controls.
                val feed=p.confirmedHome && c.label!="加入购物袋" && c.rect.bottom<=bottom &&
                    c.rect.width in 1..(p.width*.35).toInt() &&
                    c.rect.height<=p.height*.08 && lower.none { other ->
                        other.label!=c.label && kotlin.math.abs(other.y-c.y)<p.height/40 }
                !feed && when (c.label) {
                    "加入购物车","加购物车","选规格" -> c.rect.bottom>bottom || c.rect.width>p.width*.18 || c.rect.height>p.height*.08
                    else -> true
                }
            }) return denied("purchase_bar")
        val candidates=linkedSetOf<JSONObject>()
        fun add(n:JSONObject) {
            val b=n.box()
            if (n.optBoolean("clickable") && n.optBoolean("enabled") && !n.optBoolean("editable") &&
                n.isNull("checked") && b.left>=0 && b.right<=p.width && b.top>=0 && b.bottom<=p.height*.28 &&
                b.width>=p.width*.55 && b.height in 1..p.height/10 &&
                !ComparePage.unsafe.containsMatchIn(p.label(n)) && !hazard.containsMatchIn(p.label(n)))
                candidates+=n
        }
        for (n in p.nodes) {
            if (n.box().top>=p.height*.28) continue
            val label=p.label(n)
            if (label in bars || n.optString("className").substringAfterLast('.')=="SearchBoxDynamic") add(n)
            val parent=p.node(n.optString("parentRef"))
            if (parent!=null && p.label(parent) in bars && parent.box().contains(n.box()) &&
                label.isBlank() && !parent.optBoolean("clickable")) add(n)
            // In some feeds the text is attached to the child, not the clickable bar.
            if (label!="搜索" && !(p.confirmedHome &&
                    (label in bars || label.endsWith("搜索栏") && !n.optBoolean("clickable")))) continue
            var child=n
            for (depth in 1..5) {
                val owner=p.node(child.optString("parentRef")) ?: break
                if (!owner.box().contains(child.box())) break
                add(owner)
                child=owner
            }
        }
        // Collapse the two nested clickable wrappers of the same JD search bar.
        if (candidates.isEmpty()) return denied("no_bar")
        if (candidates.map { it.box() }.distinct().size!=1) return denied("multiple_bars")
        return candidates.singleOrNull { root -> candidates.all { it===root || descendant(p,it,root) } }
            ?: denied("ambiguous_wrapper")
    }

    private fun descendant(p:ComparePage, node:JSONObject, ancestor:JSONObject):Boolean {
        var current=node
        repeat(40) {
            current=p.node(current.optString("parentRef")) ?: return false
            if (current===ancestor) return true
        }
        return false
    }

    fun point(p:ComparePage, entry:JSONObject, avoid:List<Box> = emptyList()):Pair<Int,Int>? {
        if (this.entry(p)!==entry) return null
        val bar=entry.box()
        // Exclude structural wrappers and the full-width non-clickable hint. The hot-word
        // chips have their own, smaller hit boxes, including the empty wrapper around the text.
        val obstacles=p.nodes.filter { n ->
            val b=n.box()
            if (n===entry || !b.overlaps(bar) || b.top>bar.y+bar.height/10 || b.bottom<=bar.y-bar.height/10)
                return@filter false
            val label=p.label(n)
            if (b.contains(bar) && descendant(p,entry,n)) return@filter false
            if (b==bar && descendant(p,n,entry) && (label in bars || label.isBlank() ||
                    !n.optBoolean("clickable") && label.endsWith("搜索栏"))) return@filter false
            // JD also exports the feed and its full-screen frame separately from the header.
            if (b==Box(0,0,p.width,p.height) && label.isBlank() &&
                (!n.optBoolean("clickable") || p.nodes.any { it.optString("parentRef")==n.optString("ref") &&
                    !it.box().overlaps(bar) })) return@filter false
            true
        }
        val edge=obstacles.filter { it.box().left>bar.x && p.label(it) in setOf("拍照购","拍照搜索","搜索") }
            .minOfOrNull { it.box().left } ?: bar.right
        val right=obstacles.map { it.box() }.filter { it.left>bar.x && it.left<=edge && it.right>=edge }
            .minOfOrNull { it.left } ?: edge
        val left=obstacles.map { it.box() }.filter { it.left<right }.maxOfOrNull { it.right } ?: bar.left
        if (right-left<40) return null
        var gaps=listOf(left to right)
        for (box in avoid) {
            if (bar.y !in box.top until box.bottom) continue
            gaps=gaps.flatMap { (l,r) -> listOf(l to minOf(r,box.left),maxOf(l,box.right) to r) }
                .filter { (l,r) -> r-l>=40 }
        }
        val (l,r)=gaps.maxByOrNull { it.second-it.first } ?: return null
        return (l+r)/2 to bar.y
    }
}

internal fun ComparePage.jdEntryPoint(entry:JSONObject):Pair<Int,Int>?=JdHomeSearch.point(this,entry)
