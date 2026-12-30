package com.dealpilot.mobile

/** Only the current search controls can leave the phone, never history or product rows. */
internal object SearchHeader {
    fun available(p:ComparePage,results:Boolean):Boolean =
        p.globalSearch && !p.isCartSurface() && !p.detail && !p.sheet && !p.protected && !p.blocked &&
            !p.state.optBoolean("truncated") && p.state.optBoolean("screenReady") && !ComparePopup.modal(p) &&
            if (results) !p.collapsedTaobaoResults && !p.suggestions && (p.resultsHeader || p.emptySearchResults)
            else !p.resultsHeader && p.searchField!=null && p.nodes.count { it.optBoolean("editable") }==1

    fun same(before:ComparePage,now:ComparePage,results:Boolean,query:String):Boolean {
        if (before.identity!=now.identity || !available(now,results)) return false
        if (results) return now.resultQueryMatches(query)!=false &&
            if (before.emptySearchResults) now.emptySearchResults && now.listings().isEmpty()
            else before.sameResultPage(now,query)
        val field=before.searchField ?: return false
        val fresh=now.searchField ?: return false
        return SearchInputGuard.sameField(field,fresh)
    }

    fun areas(p:ComparePage,results:Boolean,words:List<Cell>,mask:CompareMask):List<Box> {
        if (!available(p,results)) return emptyList()
        val header=Box(0,p.height/40,p.width,p.height/4)
        val boxes=if (results) {
            // Include the entire visible search line, even when OCR split off a conflicting
            // suffix. OCR only locates the row. It must not decide what the model sees.
            val bottom=p.cells.filter { it.label in setOf("综合","销量","筛选","价格排序") }
                .minOfOrNull { it.rect.top } ?: p.height/6
            val top=Box(p.width/16,p.height/30,p.width*15/16,minOf(bottom,p.height/6))
            val anchor=words.filter { top.contains(it.rect) && it.text.isNotBlank() &&
                it.rect.height in p.height/100..p.height/15 && it.x<p.width*.8 }
                .minByOrNull { it.y }
            val area=if (anchor!=null) {
                val row=words.filter { top.contains(it.rect) && it.rect.top<anchor.y && it.rect.bottom>anchor.y }
                Box(top.left,row.minOf { it.rect.top },top.right,row.maxOf { it.rect.bottom })
            } else {
                // OCR can miss a rendered title. Use only a bounded strip above a real sort bar.
                if (!p.resultsHeader || top.height<p.height/30) return emptyList()
                top
            }
            listOf(area)
        } else {
            val field=p.searchField ?: return emptyList()
            if (field.optBoolean("password") || !field.optBoolean("enabled",true)) return emptyList()
            val editor=field.box()
            if (editor.height>p.height/10 || editor.width<p.width/5) return emptyList()
            listOfNotNull(editor,p.find(ReadAction.SUBMIT)?.box()?.takeIf { header.contains(it) })
        }
        if (boxes.isEmpty() || boxes.any { b ->
                b.width<=0 || b.height<=0 || !header.contains(b) || !mask.pane.contains(b) || mask.covers(b) ||
                    (words+p.cells).any { b.overlaps(it.rect) && (ComparePage.personal.containsMatchIn(it.text) ||
                        ComparePage.localSearch.containsMatchIn(it.text) || ComparePage.gate.containsMatchIn(it.text)) }
            }) return emptyList()
        return boxes
    }
}
