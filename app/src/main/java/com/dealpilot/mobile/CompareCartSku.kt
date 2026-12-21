package com.dealpilot.mobile

import kotlin.math.abs

/** Only the local arrow and a separately verified title fragment may be opened. */
internal data class SkuRow(
    val title: String, val sku: String, val shop: String, val qty: Int,
    val crop: Box, val arrow: Box, val total: Long?, val titleBox: Box? = null
) {
    fun sameProduct(b: SkuRow) = title.keyText() == b.title.keyText() && sku.keyText() == b.sku.keyText() &&
        shop.keyText() == b.shop.keyText() && qty == b.qty
    fun stable(b: SkuRow) = sameProduct(b) && abs(arrow.x-b.arrow.x)<=3 && abs(arrow.y-b.arrow.y)<=3
}

/** Only consecutive misses with the same visible evidence may shorten a read.
 * This never substitutes an old row for a fresh confirmation or quote. */
internal data class MissingRow(val window:Int,val mask:CompareMask,val evidence:List<Cell>) {
    companion object {
        // A countdown or rotating banner far from the checked row should not buy
        // another six captures. This key only stops failed reads, never accepts one.
        fun from(p:ComparePage,mask:CompareMask,cells:List<Cell>):MissingRow {
            val marks=cells.filter { it.checked==true && it.x<p.width*.16 }
            val relevant=cells.filter { c -> c.checked!=null || c.y>=p.height*.74 ||
                marks.any { mark -> abs(c.y-mark.y)<=p.width/2 } }
            return MissingRow(p.window,mask,relevant)
        }
    }
}

/** A failed read breaks the pair. Never bridge a changed row or accept a partial total. */
internal suspend fun <T> observeCartRows(site: Store, saved: SkuRow? = null, quote: Boolean = false,
                                          info: (T)->SkuRow, trace: (String)->Unit,
                                          read: suspend (confirm: Boolean)->T): T {
    var prior: SkuRow?=null
    var last: CompareHold?=null
    var missed:MissingRow?=null
    var identical=0
    repeat(6) { i ->
        val frame=try { read(prior!=null) } catch (e: CompareHold) {
            if (e.observation.isEmpty() || e.restart || e.observation.startsWith("cart_timeout_") ||
                e.observation.startsWith("ocr_")) throw e
            trace("cart ${site.code} sample=${i+1} ${e.observation}")
            val key=e.missingRow
            identical=if (key!=null && missed==key && last?.observation==e.observation) identical+1 else 1
            missed=key
            if (!quote && key!=null && identical>=3) {
                trace("cart repeat_miss count=$identical")
                throw e
            }
            prior=null
            last=e
            return@repeat
        }
        missed=null
        identical=0
        val row=info(frame)
        if (saved!=null && !saved.sameProduct(row))
            throw CompareHold("勾选商品、规格或件数已变化，请重新核对","row_changed",restart=true)
        val before=prior
        val match=before!=null && if (quote) before.total!=null && before.total==row.total
            else before.stable(row)
        trace("cart ${site.code} sample=${i+1} qty=${row.qty} total=${row.total!=null} stable=$match")
        if (match || saved!=null && !quote) return frame
        prior=row
        last=null
    }
    throw last ?: if (quote) CompareHold("合计仍在变化，请等价格稳定后继续","unstable_total")
        else CompareHold("购物车还在变化，请让已勾选商品完整显示后继续")
}

internal object CartSku {
    private val ignore = Regex("赠品|赠送|明细|立减|换新|优惠|到手价|结算|运费|补贴|降价|价保|已售|满减|下架|失效|售罄|无货|领券|退货|包邮|分期|[¥￥]")
    private val checkout = Regex("""^(?:去|领券)?结算[(（](\d+)[)）]$""")
    private val qtySuffix = Regex("""(?:^(?:[xX×]|数量[:：]?)|\s[×x])\s*([1-9]\d{0,2})[件双台]?$""")
    private val controls = Regex("""结算|付款|下单|领券|购买|加购|删除|移除|去换购|领取|分期|明细|运费|已享|价保|补贴|立减|优惠|退货|^[+＋−-]$|^共\s*\d+\s*件|[¥￥]""")
    private val store = Regex("旗舰店|店铺|专营店|专卖店|授权店|授权经销商|自营|超市|官方店|商行|商城|品牌店")
    private val trailing = Regex("""\s*[>＞〉›⌄∨﹀▼▾]+$""")
    private fun text(c: Cell) = c.text.trim().replace(trailing,"").trim()
    private fun plain(c: Cell) = c.label.replace(" ","")
    fun checkoutCount(c:Cell,w:Int,h:Int):Int? {
        if (c.y<=h*.74 || c.x<=w*.6) return null
        return checkout.matchEntire(plain(c))?.groupValues?.get(1)?.toIntOrNull()
    }
    private fun valid(c: Cell) = !ignore.containsMatchIn(c.text) && !ComparePage.personal.containsMatchIn(c.text) &&
        !ComparePage.gate.containsMatchIn(c.text)
    fun specLine(c: Cell, w: Int, h: Int) = c.rect.left > w*.25 && c.rect.right < w*.975 &&
        c.y > h*.12 && c.y < h*.85 && c.rect.height in h/140..h/21 && text(c).length in 1..100 &&
        c.checked==null && valid(c) && !controls.containsMatchIn(c.text) && !qtySuffix.matches(c.text)

    // JD often exposes just the number to OCR. Require both adjacent grey stepper marks.
    fun stepper(w: Int, h: Int, n: Cell, pixel: (Int,Int)->Int): Boolean {
        fun grey(x: Int,y: Int): Boolean {
            if (x !in 0 until w || y !in 0 until h) return false
            val argb=pixel(x,y)
            val r=argb shr 16 and 255
            val g=argb shr 8 and 255
            val b=argb and 255
            return maxOf(r,g,b)-minOf(r,g,b)<30 && r in 55..215
        }
        fun mark(side: Int, plus: Boolean): Boolean {
            val span=maxOf(3,w/155)
            for (dx in w/23..w/11) for (dy in -h/220..h/220) {
                val x=n.x+side*dx
                val y=n.y+dy
                if (grey(x,y) && (-span..span).all { grey(x+it,y) } &&
                    (-span..span).all { grey(x,y+it) }==plus &&
                    !grey(x-span,y-span) && !grey(x+span,y+span)) return true
            }
            return false
        }
        return mark(-1,false) && mark(1,true)
    }

    fun locate(site: Store, w: Int, h: Int, cells: List<Cell>,
               stepper: (Cell)->Boolean = { false }, find: (Cell)->Box?): SkuRow {
        val foot = cells.singleOrNull { checkoutCount(it,w,h)!=null }
            ?: throw CompareHold("请在${site.title}购物车单独勾选要比的商品，露出底部合计","footer_missing")
        val count = checkoutCount(foot,w,h)
        val body = cells.filter { it.y>h*.09 && it.y<minOf(foot.rect.top-h/80,h*85/100) }
        val checks=body.filter { it.checked==true && it.x<w*.16 && !Regex("店铺|全选|全店").containsMatchIn(it.text) }
        if (checks.isEmpty()) throw CompareHold("请把${site.title}购物车中已勾选的商品移到屏幕中间","check_missing")
        val rows = scan(site,w,h,cells,body,checks,foot,stepper,find)
        if (rows.isEmpty()) throw CompareHold("请让勾选商品的名称、灰色规格箭头和件数都露出来","row_missing checks=${checks.size}")
        val selected=rows.singleOrNull() ?: throw CompareHold("勾选了多件商品，请只保留要比的这一行")
        val row=selected.row
        if (count != row.qty) throw CompareHold("底部结算件数和商品行不一致，请核对件数",
            "count_mismatch footer=$count row=${row.qty}")
        val extra=checks.filter { it.rect!=selected.box }
        if (extra.isNotEmpty() && (extra.size!=1 || header(extra.single(),row.crop.top,w,body)==null))
            throw CompareHold("还看到其他勾选标记，请让商品行和店铺名称一起露出来","extra_check checks=${checks.size}")
        return row
    }

    /** A store selector belongs on a separate header immediately above this item.
     * Shop names need not end in 旗舰店. A second item, even one with unreadable
     * specs, must not be dismissed just because its thumbnail contains store text. */
    private fun header(mark:Cell, top:Int, w:Int, body:List<Cell>):Cell? {
        if (top-mark.y !in w/45..w/5 || mark.rect.bottom>top) return null
        val aligned=body.filter { it.checked==null && abs(it.y-mark.y)<=maxOf(w/70,it.rect.height/2) }
        val label=aligned.filter { c ->
            c.rect.left in maxOf(w/12,mark.rect.right-w/64)..w/4 && c.rect.right>=w/5 &&
                c.rect.height in w/56..w/14 && text(c).length in 2..60 && valid(c) &&
                !controls.containsMatchIn(c.text) &&
                (store.containsMatchIn(c.text) || trailing.containsMatchIn(c.text) || c.rect.width>=w/5)
        }.minByOrNull { it.rect.left } ?: return null
        // A separate product line or quantity between the two anchors defeats header ownership.
        if (body.any { c -> c!==label && c.checked==null && c.rect.left>w/4 && c.y in mark.y-w/22 until top &&
                (qtySuffix.containsMatchIn(c.text) || c.rect.left<w*.6 && c.rect.width>=w/16 &&
                    c.rect.height>=w/60 && c.text.length>=2 && !controls.containsMatchIn(c.text)) }) return null
        return label
    }

    private data class Title(val name:String,val top:Int,val box:Box?,val cells:List<Cell>)

    /** Start directly above the SKU. Bind fragments on that baseline, then one
     * adjacent wrapped line. Never turn their bounding union into a tap target. */
    private fun title(spec:Cell,w:Int,body:List<Cell>):Title? {
        val choices=body.filter { c ->
            c.checked==null && c.rect.left>w/4 && c.rect.right<=w && c.rect.bottom<=spec.rect.top+w/90 &&
                spec.y-c.y in w/50..w/5 && c.rect.height in w/58..w/14 && c.rect.width>=w/50 &&
                c.text.length in 1..120 && !ComparePage.personal.containsMatchIn(c.text) &&
                !ComparePage.gate.containsMatchIn(c.text) && !controls.containsMatchIn(c.text) &&
                !((c.x>w*.7 || c.rect.left>w*.6) && (qtySuffix.matches(c.text) || c.text.toIntOrNull()!=null))
        }
        val starts=choices.filter { it.rect.left<w*.56 && abs(it.rect.left-spec.rect.left)<w*.13 }
        val last=starts.maxByOrNull { it.y } ?: return null
        if (spec.y-last.y>w/8) return null
        val first=starts.filter { it.rect.bottom<=last.rect.top+w/180 && it.y<last.y &&
            abs(it.rect.left-last.rect.left)<w*.07 &&
            last.y-it.y<=maxOf(it.rect.height,last.rect.height)*1.8 &&
            it.rect.height in last.rect.height*2/3..last.rect.height*3/2 &&
            (it.rect.right>w*.62 || it.rect.width>=last.rect.width)
        }.maxByOrNull { it.y }
        fun parts(anchor:Cell):List<Cell> {
            val parts=mutableListOf<Cell>()
            for (c in choices.filter { abs(it.y-anchor.y)<anchor.rect.height*.48 }.sortedBy { it.rect.left }) {
                val previous=parts.lastOrNull()
                if (previous==null && c !in starts) continue
                if (previous!=null) {
                    if (c.rect.left-previous.rect.right>w/20) break
                    if (previous.rect.right-c.rect.left>w/120) continue
                }
                parts+=c
            }
            return parts
        }
        val lines=listOfNotNull(first,last).flatMap(::parts)
        fun name(c:Cell)=if (c.rect.right>w*.85) qtySuffix.replace(text(c),"").trim() else text(c)
        val title=lines.joinToString(" ") { name(it) }.trim()
        if (title.length !in 2..160 || title.count { it.isLetterOrDigit() }<2) return null
        val safe=lines.filter { c ->
            ComparePage.safeText(c.text) && !qtySuffix.containsMatchIn(c.text) && !c.selected &&
                c.text.count { it.isLetterOrDigit() }>=2 && c.rect.width>=w/25 && c.rect.right<w*.96 &&
                !Regex("数量|按钮|选规格|选服务|进店|编辑|更多|找相似").containsMatchIn(c.text) &&
                body.none { it!==c && it.rect.overlaps(c.rect) && (it.checked!=null ||
                    controls.containsMatchIn(it.text) || qtySuffix.containsMatchIn(it.text)) }
        }.maxByOrNull { it.rect.width }
        return Title(title,lines.minOf { it.rect.top },safe?.rect,lines)
    }

    private fun quantity(title:Title,spec:Cell,w:Int,body:List<Cell>,stepper:(Cell)->Boolean):Int? {
        val region=body.filter { it.checked==null && it.y in title.top-w/60..spec.y+w/6 && it.x>w*.6 }
        fun bothSigns(n:Cell):Boolean {
            fun near(side:Int,signs:Set<String>)=region.any { sign -> sign.text in signs &&
                abs(sign.y-n.y)<w/45 && (sign.x-n.x)*side in w/36..w/8 }
            return near(-1,setOf("-","−")) && near(1,setOf("+","＋"))
        }
        return region.mapNotNull { c ->
            val chip=qtySuffix.find(c.text.trim())
            if (chip!=null) {
                val merged=c in title.cells && c.rect.right>w*.85
                val separate=chip.range.first==0 && c.x>w*.7 && c.rect.width<w*.25 &&
                    body.none { it.checked==null && it.y>spec.y && abs(it.y-c.y)<w/45 &&
                        it.rect.left in w/4..w*55/100 && it.text.length>=2 && valid(it) }
                if (merged || separate) return@mapNotNull chip.groupValues[1].toIntOrNull()
            }
            c.text.trim().toIntOrNull()?.takeIf { it in 1..999 && c.x>w*.74 &&
                c.y>=spec.y && (stepper(c) || bothSigns(c)) }
        }.distinct().singleOrNull()
    }

    private fun scan(site: Store, w: Int, h: Int, cells: List<Cell>, body: List<Cell>, checks: List<Cell>,
                     foot: Cell, stepper: (Cell)->Boolean, find: (Cell)->Box?): List<CartMark> {
        return body.mapNotNull { spec ->
            if (!specLine(spec,w,h)) return@mapNotNull null
            val near=checks.filter { it.y-spec.y in -w/24..minOf(h/24,w/11) }
            if (near.isEmpty()) return@mapNotNull null
            val title=title(spec,w,body) ?: return@mapNotNull null
            val selected=near.singleOrNull { mark -> mark.y>=title.top && body.none { c ->
                c.checked==null && c.rect.left in w/12..w/4 && abs(c.y-mark.y)<w/45 &&
                    store.containsMatchIn(c.text)
            } } ?: return@mapNotNull null
            val arrow = find(spec) ?: return@mapNotNull null
            if (arrow.x !in w*32/100..w*95/100 || abs(arrow.y-spec.y)>spec.rect.height/2 ||
                arrow.x !in spec.rect.right-w/38..spec.rect.right+w/13) return@mapNotNull null
            val shop = body.filter { it.rect.left < w*.32 && title.top-it.y in w/40..w*2/5 &&
                store.containsMatchIn(it.text) && ComparePage.safeText(it.text) }.maxByOrNull { it.y }
            val heading=checks.singleOrNull { it!==selected && it.y<title.top }?.let { header(it,title.top,w,body) }
            val qty=quantity(title,spec,w,body,stepper) ?: return@mapNotNull null
            val row=Box(w/10,title.top-h/160,w*97/100,minOf(foot.rect.top-h/100,spec.rect.bottom+h/110))
            val summary=text(spec).removeSuffix(" v").trim()
            if (summary.isBlank() || !row.contains(arrow) ||
                body.any { it.x>w*.6 && it.y in title.top..spec.y+w/6 &&
                    (it.text.contains("失效") || it.text.contains("已下架")) }) return@mapNotNull null
            val name=(heading ?: shop)?.let(::text).orEmpty()
            val item=SkuRow(title.name,summary,name,qty,row,arrow,
                if (selected.checked==true) CartReader.footer(site,cells,w,h,foot) else null,title.box)
            CartMark(item,selected.rect,selected.checked==true)
        }
    }

    /** Count only rows with a product title, local grey arrow, item checkbox and quantity. */
    fun inventory(site: Store, w: Int, h: Int, cells: List<Cell>,
                  stepper: (Cell)->Boolean, find: (Cell)->Box?): CartSlice {
        val top=cells.filter { it.y<h*.23 }.map(::plain)
        val header=Regex("^(?:我的)?购物车[(（]([0-9]{1,4})[)）]$")
        val count=top.mapNotNull { header.matchEntire(it)?.groupValues?.get(1)?.toIntOrNull() }.distinct().singleOrNull()
        val idle=CartSlice(emptyList(),null,null,false)
        if (cells.any { Regex("计算中|更新中|正在加载|重算中|刷新中|加载失败|网络异常").containsMatchIn(it.text) }) return idle
        val empty=cells.any { it.y in h/8..h*70/100 &&
            Regex("^(?:您的|你的)?购物车(?:里)?(?:还|竟然|暂时)?(?:空空如也|是空的|暂无商品|没有商品|没有宝贝|空空的|空空|空了)[，,。！!~～]?.{0,10}$").matches(plain(it)) }
        val foot=cells.singleOrNull { checkoutCount(it,w,h)!=null }
        val checked=foot?.let { checkoutCount(it,w,h) }
        val body=cells.filter { it.y>h*.09 && it.y<minOf((foot?.rect?.top ?: h)-h/80,h*85/100) }
        val checks=body.filter { it.checked!=null && it.x<w*.16 && !Regex("店铺|全选|全店").containsMatchIn(it.text) }
        if (empty && top.any { it.startsWith("购物车") || it.startsWith("我的购物车") } &&
            count in listOf(null,0) && checked in listOf(null,0) && checks.isEmpty() &&
            body.none { specLine(it,w,h) && find(it)!=null }) return CartSlice(emptyList(),0,0,true)
        if (foot==null) return idle
        val rows=scan(site,w,h,cells,body,checks,foot,stepper,find)
        val unsafe=checked==0 && checks.any { it.checked==true }
        return CartSlice(rows,if (unsafe) null else checked,count,false)
    }

    fun fallbackTotal(site: Store, lines: List<Cell>, w: Int, h: Int, enlarged: List<Cell>): Long? {
        if (lines.any { Regex("计算中|更新中|正在加载|重算中|刷新中|价格变动").containsMatchIn(it.text) }) return null
        val checkoutCell=lines.singleOrNull { checkoutCount(it,w,h)!=null } ?: return null
        val amounts=enlarged.filter { it.rect.right<=checkoutCell.rect.left && it.y>h*.74 &&
            abs(it.y-checkoutCell.y)<h*.04 }.map {
            if (plain(it) in setOf("C全选","O全选","0全选")) it.copy(text="全选") else it
        }
        // Bare digits (especially a swallowed decimal point) are never a price.
        return CartReader.footer(site,amounts,w,h,checkoutCell)
    }

    // Cart edit sheets can leave the underlying cart visible in the same Android window.
    fun panel(words: List<Cell>, w: Int, h: Int): Box? {
        val header = Regex("^(外观|机身颜色|颜色分类|颜色|尺码|鞋码|尺寸|型号|套餐|套餐类型|网络类型|购买方式|版本|版本选择|存储版本|规格|规格分类|款式|包装|容量|内存|存储容量|内存容量|选择规格|已选|选择颜色|选择版本|商品规格|修改规格|更换规格|已选择|口味|口味分类|香型|净含量|包装规格|组合|分类|款式分类|适用机型|版型|重量|系列|尺寸大小|种类|色号|材质|大小|品类|包装方式|包装形式|选择款式|选择尺码)([（(：: ，,].*)?$")
        val visible = words.filter { it.y in h/7..h*91/100 && it.rect.height<h*.08 }
        val first = visible.filter { header.matches(it.label.trim()) }.minByOrNull { it.y } ?: return null
        val end = words.filter { it.y>first.y && it.y>h*.62 &&
            Regex("^(确定|确认|完成|确认修改|修改|确定修改|保存|确认更换|确认选择|确定选择|保存修改|确认规格|确定更换)$").matches(it.label) }.minOfOrNull { it.rect.top }
            ?: return null
        if (end-first.y<h*.06 || words.any { it.y>first.y && it.label in setOf("立即购买","加入购物车","去结算") }) return null
        val top = maxOf(h/10,first.rect.top-h/20,end-h*67/100)
        if (top>=first.rect.bottom) return null
        return Box(w/32,top,w-w/32,minOf(end,h*96/100))
    }
}
