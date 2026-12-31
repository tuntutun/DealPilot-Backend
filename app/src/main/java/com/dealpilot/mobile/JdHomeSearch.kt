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

    private data class Tab(val role:Int,val box:Box,val selected:Boolean)
    private fun footer(p:ComparePage)=p.nodes.mapNotNull { node ->
        val b=node.box()
        if (b.top<=p.height*.78) return@mapNotNull null
        val label=compact(p,node)
        val role=tabs.indexOfFirst { it.matches(label) }
        if (role<0) return@mapNotNull null
        Tab(role,b,!label.contains("未选中") && (node.optBoolean("selected") || "已选中" in label))
    }

    // MainFrame hosts other tabs as well. Require an aligned, ordered navigation
    // row and its selected Home control before discounting any feed text.
    private fun selectedHome(p:ComparePage,row:List<Tab>):Boolean {
        if (!p.jdMainFrame || p.suggestions || p.window<0) return false
        val home=row.singleOrNull { it.role==0 } ?: return false
        val cart=row.singleOrNull { it.role==1 } ?: return false
        val mine=row.singleOrNull { it.role==2 } ?: return false
        return home.selected && !cart.selected && !mine.selected &&
            home.box.right<=p.width*.30 && home.box.right<=cart.box.left && cart.box.right<=mine.box.left &&
            row.all { it.box.left>=0 && it.box.right<=p.width && it.box.bottom<=p.height &&
                it.box.width>0 && it.box.height>0 && kotlin.math.abs(it.box.y-home.box.y)<=p.height*.015 }
    }

    fun selectedMain(p:ComparePage)=usable(p) && selectedHome(p,footer(p))

    /** A feed refresh can remove the product action that required this check
     * in the first place. Do not downgrade to a weaker binding on the new tree. */
    fun stillHome(old:ComparePage,fresh:ComparePage):Boolean =
        old.identity==fresh.identity && (!selectedHome(old,footer(old)) || selectedHome(fresh,footer(fresh)))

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

    fun entry(p:ComparePage, reject:((String)->Unit)?=null):JSONObject? = resolve(p,false,reject)

    private fun resolve(p:ComparePage, purchaseConflict:Boolean, reject:((String)->Unit)?):JSONObject? {
        fun denied(reason:String):JSONObject? { reject?.invoke(reason); return null }
        if (p.isCartSurface() || CartSurface.hasHeading(p.state) || !usable(p) || GuidedSurface.isCart(p.state))
            return denied("surface")
        val row=footer(p)
        if (row.distinctBy { it.role }.size<2) return denied("navigation")
        if (row.any { it.role!=0 && it.selected } || p.nodes.any { n ->
                n.box().top>p.height*.78 && compact(p,n).let { tabs.first().matches(it) && "未选中" in it }
            }) return denied("other_tab")
        val selected=selectedHome(p,row)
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
            if (label!="搜索" && !((selected || p.confirmedHome) &&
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
        val entry=candidates.singleOrNull { root -> candidates.all { it===root || descendant(p,it,root) } }
            ?: return denied("ambiguous_wrapper")
        if (purchaseBar(p,row.minOf { it.box.top },selected)!=purchaseConflict) return denied("purchase_bar")
        return entry
    }

    /** Only the OCR corroboration path may inspect a bar rejected solely by the
     * purchase heuristic. This never returns an executable control. */
    data class FeedBar(val tabs:List<Box>,val selected:Box,val region:Box,val submit:Box,val gap:Pair<Int,Int>)

    fun feedBar(p:ComparePage,reject:(String)->Unit={}):FeedBar? {
        fun denied(reason:String):FeedBar? { reject(reason); return null }
        if (!p.jdMainFrame || p.window<0) return denied("main_window")
        val entry=resolve(p,true,reject) ?: return null
        val bar=entry.box()
        val row=footer(p).sortedBy { it.role }
        val home=row.singleOrNull { it.role==0 } ?: return denied("home_tab")
        // Some JD versions mark only the header's Home tab as selected.
        val selected=if (home.selected) home.box else p.nodes.singleOrNull { n ->
            val text=compact(p,n)
            n.box().bottom<=bar.top && tabs.first().matches(text) && "未选中" !in text &&
                (n.optBoolean("selected") || "已选中" in text)
        }?.box() ?: return denied("home_selection")
        if (!selectedHome(p,row.map { if (it.role==0) it.copy(selected=true) else it }) ||
            p.nodes.any { n -> n.box().top>p.height*.78 && n.box()!=home.box &&
                kotlin.math.abs(n.box().y-home.box.y)<p.height*.015 &&
                (n.optBoolean("selected") || "已选中" in compact(p,n)) }) return denied("tab_conflict")
        val submit=p.nodes.filter { n ->
            val b=n.box()
            b.left>p.width*.67 && bar.contains(b) && p.label(n)=="搜索" && descendant(p,n,entry)
        }
        val button=submit.singleOrNull { n -> submit.all { it===n || descendant(p,it,n) } } ?: return denied("submit_control")
        val gap=nativeGap(p,entry) ?: return denied("no_safe_gap")
        return FeedBar(row.map { it.box },selected,bar,button.box(),gap)
    }

    private val purchaseLabels=setOf("加入购物车","加购物车","选规格","立即购买","加入购物袋","马上购买")
    private fun purchaseBar(p:ComparePage,bottom:Int,selected:Boolean):Boolean {
        val actions=p.cells.filter { it.y>p.height*.65 && it.label in purchaseLabels }
        if (actions.isEmpty()) return false
        val header=p.cells.filter { it.y<p.height*.28 }.map { it.label }
        if ("商品" in header && ("详情" in header || "评价" in header)) return true
        // A fixed bar may sit directly above the tabs. Two different actions at
        // the same height need evidence of separate scrolling cards, even on Home.
        return actions.any { action ->
            val b=action.rect
            if (b.height !in 1..(p.height*.08).toInt() || b.bottom>p.height ||
                b.width<=0 || b.left<0 || b.right>p.width) return@any true
            val peers=actions.filter { it.label!=action.label && kotlin.math.abs(it.y-action.y)<p.height/40 }
            // The two-column feed scrolls underneath the floating tab strip.
            // Only a small add icon belonging to a scrolling card can cross it.
            if (b.bottom>bottom) return@any !selected || peers.isNotEmpty() ||
                !overlappingFeedIcon(p,action,bottom)
            when {
                selected && (peers.isNotEmpty() || action.label=="加入购物袋" ||
                    action.y>p.height*.85 && b.width>p.width*.35) ->
                    peers.any { (it.x<p.width/2)==(action.x<p.width/2) } || !inFeedCard(p,action,bottom)
                selected -> b.width>p.width*.50
                p.confirmedHome && peers.isEmpty() && action.label!="加入购物袋" -> b.width>p.width*.35
                else -> action.label !in setOf("加入购物车","加购物车","选规格") || b.width>p.width*.18
            }
        }
    }

    private fun overlappingFeedIcon(p:ComparePage,action:Cell,tabsTop:Int):Boolean {
        val icon=action.rect
        val button=p.node(action.ref) ?: return false
        if (action.label !in setOf("加入购物车","加购物车") ||
            !button.optBoolean("enabled") || !button.optBoolean("clickable") ||
            button.optBoolean("editable") || !button.isNull("checked") ||
            icon.width>p.width/7 || icon.height>p.height/16 ||
            icon.width !in icon.height*2/3..icon.height*3/2) return false
        var child=button
        var card:Box?=null
        repeat(12) {
            val parent=p.node(child.optString("parentRef")) ?: return false
            val b=parent.box()
            if (!b.contains(icon)) return false
            if (parent.optBoolean("verticalScroll")) {
                val item=card ?: return false
                return b.contains(item) && b.width>=p.width*.8 && b.bottom>=tabsTop
            }
            if (b.left>=0 && b.right<=p.width && b.width in p.width/3..p.width/2 &&
                (b.right<=p.width/2 || b.left>=p.width/2) &&
                b.top<=tabsTop-p.height/10 && b.height>=p.height/10 &&
                b.right-icon.right<=p.width/20 && b.bottom-icon.bottom<=p.height/30)
                card=b
            child=parent
        }
        return false
    }

    private fun inFeedCard(p:ComparePage,action:Cell,bottom:Int):Boolean {
        var node=p.node(action.ref) ?: return false
        var card=false
        repeat(12) {
            node=p.node(node.optString("parentRef")) ?: return false
            val b=node.box()
            if (!b.contains(action.rect)) return false
            if (node.optBoolean("verticalScroll")) return card
            if (b.bottom<=bottom && b.width<=p.width*.50 && b.height>=p.height*.10 &&
                (b.right<=p.width*.50 || b.left>=p.width*.50)) card=true
        }
        return false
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
        val (left,right)=nativeGap(p,entry) ?: return null
        var gaps=listOf(left to right)
        for (box in avoid) {
            if (bar.y !in box.top until box.bottom) continue
            gaps=gaps.flatMap { (l,r) -> listOf(l to minOf(r,box.left),maxOf(l,box.right) to r) }
                .filter { (l,r) -> r-l>=40 }
        }
        val (l,r)=gaps.maxByOrNull { it.second-it.first } ?: return null
        return (l+r)/2 to bar.y
    }

    // A rebound JD bar may expose an identical, clickable child and a separate
    // feed wrapper. Use the same chip/camera exclusions for the final physical point.
    fun permitsPoint(p:ComparePage,entry:JSONObject,point:Box):Boolean {
        if (this.entry(p)!==entry || point.width!=1 || point.height!=1 || point.y!=entry.box().y) return false
        val (left,right)=nativeGap(p,entry) ?: return false
        return point.x in left until right
    }

    private fun nativeGap(p:ComparePage, entry:JSONObject):Pair<Int,Int>? {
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
        return left to right
    }
}

internal fun ComparePage.jdEntryPoint(entry:JSONObject):Pair<Int,Int>?=JdHomeSearch.point(this,entry)
