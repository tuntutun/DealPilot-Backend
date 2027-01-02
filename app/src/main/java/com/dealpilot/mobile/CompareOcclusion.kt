package com.dealpilot.mobile

/** The window stack of a single display. Never retain a window, node, title or screenshot. */
internal enum class CoverSource { OWN, KEYBOARD, SYSTEM, OTHER }

/** sameApp: a window of the shopping app itself above the page, e.g. JD's 采销直播 picture-in-picture.
 * Still a blocker for any tap; only a read may look around it (see readRegion). */
internal data class CompareLayer(val id: Int, val type: Int, val source: CoverSource, val box: Box,
                                 val sameApp: Boolean = false) {
    fun describe(width: Int): String {
        val edge=when {
            box.right<=width/3 -> "左侧"
            box.left>=width*2/3 -> "右侧"
            else -> ""
        }
        return when (source) {
            CoverSource.OWN -> "DP 悬浮窗"
            CoverSource.KEYBOARD -> "键盘"
            CoverSource.SYSTEM -> edge+"系统浮窗"
            CoverSource.OTHER -> edge+"上层窗口"
        }
    }
    fun diagnostic() = "id=$id type=$type owner=$source bounds=${box.left},${box.top},${box.right},${box.bottom}"
}

/** A read can be retried, a dispatched action cannot. Only reads and pre-dispatch checks throw this. */
internal class CompareObstruction(val layer: CompareLayer, val target: Box, val field: String,
                                  private val width: Int) : Exception(field) {
    val hint get() = when (layer.source) {
        CoverSource.OWN -> "DP 悬浮窗还没收起，正在等待窗口更新"
        CoverSource.KEYBOARD -> "键盘挡住了$field，请先收起键盘"
        else -> layer.describe(width)+"挡住了$field，请挪开一点"
    }
    fun diagnostic() = "field=$field "+layer.diagnostic()
}

internal data class CompareMask(val pane: Box, val layers: List<CompareLayer>) {
    fun covers(box: Box) = layers.any { it.box.overlaps(box) }
    fun visible(cells: List<Cell>) = if (layers.isEmpty()) cells else cells.filterNot { covers(it.rect) }

    fun requireVisible(box: Box, field: String) {
        val layer=layers.firstOrNull { it.box.overlaps(box) } ?: return
        throw CompareObstruction(layer,box,field,pane.right)
    }

    // Taobao exposes semantic tabs whose lower edge can extend into
    // the full-width Android navigation strip. Recheck the actual point separately.
    fun requireTaobaoTab(box:Box,field:String) {
        val blocked=layers.firstOrNull { layer ->
            val edge=layer.box
            layer.box.overlaps(box) && !(layer.type==android.view.accessibility.AccessibilityWindowInfo.TYPE_SYSTEM &&
                layer.source in setOf(CoverSource.SYSTEM,CoverSource.OTHER) &&
                edge.left==pane.left && edge.right==pane.right && edge.bottom==pane.bottom &&
                edge.height in 1..pane.height/25 && edge.top>box.y && box.bottom-edge.top<=box.height/3)
        }
        if (blocked!=null) throw CompareObstruction(blocked,box,field,pane.right)
    }

    // Only an independent, small system shortcut on an edge of the display.
    // Never exempt the keyboard, another app, DP itself or an unknown window.
    private fun shortcut(layer: CompareLayer): Boolean {
        val b=layer.box
        return layer.source==CoverSource.SYSTEM && layer.type==android.view.accessibility.AccessibilityWindowInfo.TYPE_SYSTEM &&
            b.width in 1..pane.width/6 && b.height in 1..pane.height/8 &&
            (b.left<=pane.left+pane.width/40 || b.right>=pane.right-pane.width/40)
    }

    // An Android window buffer never includes this shortcut. Screen captures
    // and the physical checks immediately before an action keep their own masks.
    fun stableForShot(after:CompareMask, jdWindow:Boolean):Boolean {
        if (pane!=after.pane) return false
        if (!jdWindow) return layers.toSet()==after.layers.toSet()
        return layers.filterNot(::shortcut).toSet()==after.layers.filterNot(::shortcut).toSet()
    }

    // A card tap is separately checked at the final physical point.
    // Require the middle and at least 90% of the whole card to be unobstructed.
    fun requireResultCard(site:Store,box:Box,field:String) {
        val overlap=layers.filter { it.box.overlaps(box) }
        if (overlap.isEmpty()) return
        val edge=overlap.singleOrNull()?.takeIf(::shortcut)?.box
        // Only Taobao's wide list rows can tolerate a shortcut on the right.
        // Keep narrow tiles, the thumbnail side and all controls fully protected.
        if (edge!=null && box.height>=pane.height/10 && when (site) {
                Store.JD -> box.width>=pane.width/3
                Store.TB -> box.width>=pane.width*2/3 && edge.right>=pane.right-pane.width/40
                Store.TM -> false
            }) {
            val middle=Box(box.left+box.width/4,box.top+box.height/4,
                box.right-box.width/4,box.bottom-box.height/4)
            val w=minOf(box.right,edge.right)-maxOf(box.left,edge.left)
            val h=minOf(box.bottom,edge.bottom)-maxOf(box.top,edge.top)
            if (!edge.overlaps(middle) && w.toLong()*h*10<=box.width.toLong()*box.height) return
        }
        requireVisible(box,field)
    }

    // A window covering most of the app cannot be safely separated. Small edge shortcuts
    // are masked first, then checked against the actual fields, including the check column.
    fun requireIsolated() {
        val layer=layers.firstOrNull { w ->
            w.source==CoverSource.OWN || w.box.width>=pane.width*.85 && w.box.height>=pane.height*.64
        } ?: return
        throw CompareObstruction(layer,pane,"购物页面",pane.right)
    }

    fun union(next: CompareMask): CompareMask {
        if (pane!=next.pane) throw CompareHold("页面尺寸变了，请重新核对")
        return copy(layers=(layers+next.layers).distinct())
    }

    /** Protect the right-hand title/SKU area, not the entire thumbnail or the store checkbox. */
    fun row(row: SkuRow, width: Int, height: Int) {
        requireVisible(row.arrow,if (row.summaryOnly) "已选规格摘要" else "灰色规格箭头")
        requireVisible(Box(width/4,row.crop.top,row.crop.right,row.crop.bottom),"商品名称或规格")
    }

    fun footer(cells: List<Cell>, width: Int, height: Int, quote: Boolean) {
        val button=cells.firstOrNull { it.y>height*.74 && it.x>width*.6 && "结算" in it.text } ?: return
        requireVisible(button.rect,"底部结算件数")
        if (quote) {
            // The total sits level with or above the checkout count. Extending a
            // symmetric band below it includes the navigation bar on Taobao.
            val band=Box(width/5,button.y-height/25,button.rect.left,button.rect.bottom)
            requireVisible(band,"购物车合计区域")
            for (cell in cells) if (cell.rect.right<=button.rect.left && cell.y>button.rect.bottom &&
                    cell.y-button.y<height/25 && ("合计" in cell.text || "总计" in cell.text))
                requireVisible(cell.rect,"购物车合计")
        }
    }

    /** Attribute a missing field only when there is an anchor on the same line. */
    fun missing(error: CompareHold, cells: List<Cell>, width: Int, height: Int) {
        if (layers.isEmpty()) return
        val marks=cells.filter { it.checked==true && it.x<width*.16 &&
            it.y in height/9..height*85/100 && "店铺" !in it.text && "全选" !in it.text }
        when {
            error.observation=="check_missing" -> {
                val lines=cells.filter { c -> CartSku.specLine(c,width,height) &&
                    cells.any { title -> title.rect.left>width/4 && title.rect.left<width*.56 &&
                        c.y-title.y in height/64..height/17 && title.text.length>=4 } }
                val candidate=lines.singleOrNull() ?: return
                requireVisible(Box(width/30,candidate.y-height/90,width/8,candidate.y+height/24),"商品勾选区域")
            }
            error.observation.startsWith("row_missing") -> {
                val mark=marks.singleOrNull() ?: return
                val spec=cells.singleOrNull { c -> CartSku.specLine(c,width,height) &&
                    mark.y-c.y in -height/50..height/24 } ?: return
                val r=spec.rect
                requireVisible(Box(r.right-width/38,r.top,r.right+width/13,r.bottom),"灰色规格箭头区域")
            }
            error.observation=="footer_missing" -> {
                val total=cells.firstOrNull { it.y>height*.74 && ("合计" in it.text || "总计" in it.text) } ?: return
                requireVisible(Box(width*65/100,total.y-height/30,width,total.y+height/30),"底部结算件数区域")
            }
        }
    }

    /** A native checkbox can still report checked beneath a popup. Don't count a shop-level control. */
    fun selectedRow(cells: List<Cell>, width: Int, height: Int) {
        if (layers.isEmpty()) return
        for (mark in cells) {
            if (mark.checked!=true || mark.x>=width*.16 || mark.y !in height/9..height*85/100 ||
                mark.label.contains("全选") || mark.label.contains("店铺") || !covers(mark.rect)) continue
            val hasProduct=cells.any { other ->
                other.rect.left>width/4 && other.rect.left<width*.60 &&
                    mark.y-other.y in -height/50..height/24 && other.text.isNotBlank()
            }
            val shop=cells.any { other ->
                other.rect.left in width/12..width/4 && kotlin.math.abs(other.y-mark.y)<height*.02 &&
                    ComparePage.shopName.matches(other.label)
            }
            if (hasProduct && !shop) requireVisible(mark.rect,"商品勾选框")
        }
    }
}

/** One covered read: the region with the app's own window still drawn, overlay in thousandths. */
internal class CoverQuestion(val field:String, val overlay:List<Int>, val closable:Boolean,
                             val choices:List<String>, val attempt:Int, val photo:ByteArray) {
    fun context()=org.json.JSONObject().put("field",field).put("overlay",org.json.JSONArray(overlay))
        .put("closable",closable).put("choices",org.json.JSONArray(choices)).put("attempt",attempt)
}
internal class CoverShot(val photo:ByteArray, val overlay:List<Int>)
/** A close control inside the covering window, bound by its own bounds and label. */
internal data class CoverClose(val window:Int, val box:Box, val label:String)

/** What the model chose for a window of the shopping app over a region the phone reads. */
internal enum class CoverStep { READ_AROUND, CLOSE, WAIT, ASK_USER }
internal val COVER_FIELDS=setOf("商品主图","规格面板")
internal const val MAX_COVER_JUDGES=2

/** Wait for a known covering window to move. When the shopping app's own window covers a read
 * region, `judge` may ask the model for one step and carry it out; nothing else here dispatches. */
internal class CoverWait(
    private val now: () -> Long, private val pulse: suspend () -> Unit,
    private val report: (String) -> Unit, private val trace: (String) -> Unit
) {
    suspend fun <T> read(layers: () -> CompareMask, judge: (suspend (CompareObstruction, Int) -> CoverStep?)? = null,
                         attempt: suspend () -> T): T {
        var since: Long?=null
        var announced=false
        var judged=0
        try {
            while (true) {
                try {
                    return attempt()
                } catch (cover: CompareObstruction) {
                    if (judge!=null && cover.layer.sameApp && cover.field in COVER_FIELDS && judged<MAX_COVER_JUDGES) {
                        judged++
                        val step=judge(cover,judged)
                        trace("cover_step field=${cover.field} step=$step attempt=$judged")
                        if (step!=null && step!=CoverStep.ASK_USER) continue
                    }
                    val start=since ?: now().also {
                        since=it
                        trace("cover "+cover.diagnostic())
                    }
                    do {
                        val elapsed=now()-start
                        if (elapsed>=10_000 || cover.layer.source==CoverSource.OWN && elapsed>=2_000) {
                            val hint=if (cover.layer.source==CoverSource.OWN) "DP 悬浮窗未能收起，请点继续重试"
                                else cover.hint+"，再点继续"
                            throw CompareHold(hint)
                        }
                        if (!announced && elapsed>=2_000) {
                            announced=true
                            report(cover.hint)
                        }
                        pulse()
                        // Our panel was reattached by the attempt's finally block. Retry hiding it.
                        if (cover.layer.source==CoverSource.OWN) break
                    } while (layers().layers.any { it.id==cover.layer.id && it.box.overlaps(cover.target) })
                    trace("cover recheck ms="+(now()-start))
                }
            }
        } finally {
            if (announced) report("")
        }
    }
}
