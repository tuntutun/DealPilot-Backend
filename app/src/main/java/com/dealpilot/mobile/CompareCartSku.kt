package com.dealpilot.mobile

import kotlin.math.abs

/** Local evidence for one checked row. The arrow is the only actionable part of the row. */
internal data class SkuRow(
    val title: String, val sku: String, val shop: String, val qty: Int,
    val crop: Box, val arrow: Box, val total: Long?
) {
    fun sameProduct(b: SkuRow) = title.keyText() == b.title.keyText() && sku.keyText() == b.sku.keyText() &&
        shop.keyText() == b.shop.keyText() && qty == b.qty
    fun stable(b: SkuRow) = sameProduct(b) && abs(arrow.x-b.arrow.x)<=3 && abs(arrow.y-b.arrow.y)<=3
}

/** A failed read breaks the pair. Never bridge a changed row or accept a partial total. */
internal suspend fun <T> observeCartRows(site: Store, saved: SkuRow? = null, quote: Boolean = false,
                                          info: (T)->SkuRow, trace: (String)->Unit,
                                          read: suspend (confirm: Boolean)->T): T {
    var prior: SkuRow?=null
    var last: CompareHold?=null
    repeat(6) { i ->
        val frame=try { read(prior!=null) } catch (e: CompareHold) {
            if (e.observation.isEmpty() || e.restart) throw e
            trace("cart ${site.code} sample=${i+1} ${e.observation}")
            prior=null
            last=e
            return@repeat
        }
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
    private val qtySuffix = Regex("""(?:^(?:[xX×]|数量[:：]?)|\s[×x])([1-9]\d{0,2})[件双台]?$""")
    private val store = Regex("旗舰店|店铺|专营店|专卖店|授权店|授权经销商|自营|超市|官方店|商行|商城|品牌店")
    private val trailing = Regex("""\s*[>＞〉›⌄∨﹀▼▾]+$""")
    private fun text(c: Cell) = c.text.trim().replace(trailing,"").trim()
    private fun plain(c: Cell) = c.label.replace(" ","")
    private fun valid(c: Cell) = !ignore.containsMatchIn(c.text) && !ComparePage.personal.containsMatchIn(c.text) &&
        !ComparePage.gate.containsMatchIn(c.text)
    fun specLine(c: Cell, w: Int, h: Int) = c.rect.left > w*.25 && c.rect.right < w*.975 &&
        c.y > h*.12 && c.y < h*.85 && c.rect.height in h/140..h/21 && text(c).length in 1..100 &&
        valid(c) && !qtySuffix.matches(c.text)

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
        val foot = cells.singleOrNull { it.y>h*.74 && it.x>w*.6 && checkout.matches(plain(it)) }
            ?: throw CompareHold("请在${site.title}购物车单独勾选要比的商品，露出底部合计","footer_missing")
        val count = checkout.matchEntire(plain(foot))!!.groupValues[1].toIntOrNull()
        val body = cells.filter { it.y>h*.09 && it.y<minOf(foot.rect.top-h/80,h*85/100) }
        val checks = body.filter { it.checked==true && it.x<w*.16 && !Regex("店铺|全选").containsMatchIn(it.text) }
        if (checks.isEmpty()) throw CompareHold("请把${site.title}购物车中已勾选的商品移到屏幕中间","check_missing")
        val rows = scan(site,w,h,cells,body,checks,foot,stepper,find).map { it.row }
        if (rows.isEmpty()) throw CompareHold("请让勾选商品的名称、灰色规格箭头和件数都露出来","row_missing checks=${checks.size}")
        val row = rows.singleOrNull() ?: throw CompareHold("勾选了多件商品，请只保留要比的这一行")
        if (count != row.qty) throw CompareHold("底部结算件数和商品行不一致，请核对件数",
            "count_mismatch footer=$count row=${row.qty}")
        if (checks.any { check ->
                check.y !in row.crop.top..row.crop.bottom+h/24 && body.none { s ->
                    s.rect.left in w/12..w/4 && abs(s.y-check.y)<h*.02 && store.containsMatchIn(s.text) }
            }) throw CompareHold("还看到其他勾选标记，请让商品行和店铺名称一起露出来","extra_check checks=${checks.size}")
        return row
    }

    private fun scan(site: Store, w: Int, h: Int, cells: List<Cell>, body: List<Cell>, checks: List<Cell>,
                     foot: Cell, stepper: (Cell)->Boolean, find: (Cell)->Box?): List<CartMark> {
        return body.mapNotNull { spec ->
            if (!specLine(spec,w,h)) return@mapNotNull null
            val selected = checks.singleOrNull { check -> check.y-spec.y in -h/50..h/24 &&
                body.none { s -> s.rect.left in w/12..w/4 && abs(s.y-check.y)<h*.015 && store.containsMatchIn(s.text) }
            } ?: return@mapNotNull null
            val title = body.filter { it.rect.left>w*.25 && it.rect.left<w*.56 && abs(it.rect.left-spec.rect.left)<w*.13 &&
                spec.y-it.y in h/64..h/17 && it.rect.bottom<=spec.rect.top+h/200 && it.rect.width>w*.14 &&
                it.text.length in 4..125 && !ComparePage.personal.containsMatchIn(it.text) &&
                !Regex("¥|￥|明细|结算|运费|退款").containsMatchIn(it.text) }.maxByOrNull { it.y } ?: return@mapNotNull null
            val arrow = find(spec) ?: return@mapNotNull null
            if (arrow.x !in w*32/100..w*95/100 || abs(arrow.y-spec.y)>spec.rect.height/2 ||
                arrow.x !in spec.rect.right-w/38..spec.rect.right+w/13) return@mapNotNull null
            val shop = body.filter { it.rect.left < w*.32 && title.y-it.y in h/50..h/5 &&
                store.containsMatchIn(it.text) && ComparePage.safeText(it.text) }.maxByOrNull { it.y }
            val region = body.filter { it.y in title.rect.top-h/100..spec.y+h/12 && it.x>w*.6 }
            val quantities = region.mapNotNull { c ->
                qtySuffix.find(c.text.trim().replace(Regex("^([×xX]) +"),"$1"))?.groupValues?.get(1)?.toIntOrNull()
                    ?: c.text.trim().toIntOrNull()?.takeIf { it in 1..999 && c.x>w*.74 &&
                        c.y>=spec.y && (stepper(c) || region.any { sign -> sign.text in setOf("+","＋","-","−") &&
                            abs(sign.y-c.y)<h*.02 && abs(sign.x-c.x)<w*.15 }) }
            }.distinct()
            val qty = quantities.singleOrNull() ?: return@mapNotNull null
            val row = Box(w/10, title.rect.top-h/160,w*97/100,minOf(foot.rect.top-h/100,spec.rect.bottom+h/110))
            val summary = text(spec).removeSuffix(" v").trim()
            val name = if (title.rect.right>w*.85) qtySuffix.replace(text(title),"").trim() else text(title)
            if (name.isBlank() || summary.isBlank() || selected.y<title.y ||
                region.any { it.text.contains("失效") || it.text.contains("已下架") }) return@mapNotNull null
            val item=SkuRow(name,summary,shop?.let(::text).orEmpty(),qty,row,arrow,
                if (selected.checked==true) CartReader.footer(site,cells,w,h,foot) else null)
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
        val foot=cells.singleOrNull { it.y>h*.74 && it.x>w*.6 && checkout.matches(plain(it)) }
        val checked=foot?.let { checkout.matchEntire(plain(it))!!.groupValues[1].toIntOrNull() }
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
        val checkoutCell=lines.singleOrNull { it.y>h*.74 && it.x>w*.6 && checkout.matches(plain(it)) } ?: return null
        val amounts=enlarged.filter { it.rect.right<=checkoutCell.rect.left && it.y>h*.74 &&
            abs(it.y-checkoutCell.y)<h*.04 }.map {
            if (plain(it) in setOf("C全选","O全选","0全选")) it.copy(text="全选") else it
        }
        // Bare digits (especially a swallowed decimal point) are never a price.
        return CartReader.footer(site,amounts,w,h,checkoutCell)
    }

    // Cart edit sheets can leave the underlying cart visible in the same Android window.
    fun panel(words: List<Cell>, w: Int, h: Int): Box? {
        val header = Regex("^(外观|机身颜色|颜色分类|颜色|尺码|鞋码|尺寸|型号|套餐|套餐类型|网络类型|购买方式|版本|版本选择|存储版本|规格|规格分类|款式|包装|容量|内存|存储容量|内存容量|选择规格|已选|选择颜色|选择版本|商品规格|修改规格|更换规格)([（(：: ，,].*)?$")
        val visible = words.filter { it.y in h/7..h*91/100 && it.rect.height<h*.08 }
        val first = visible.filter { header.matches(it.label.trim()) }.minByOrNull { it.y } ?: return null
        val end = words.filter { it.y>first.y && it.y>h*.62 &&
            Regex("^(确定|确认|完成|确认修改|修改|确定修改|保存|确认更换|确认选择)$").matches(it.label) }.minOfOrNull { it.rect.top }
            ?: return null
        if (end-first.y<h*.06 || words.any { it.y>first.y && it.label in setOf("立即购买","加入购物车","去结算") }) return null
        val top = maxOf(h/10,first.rect.top-h/20,end-h*67/100)
        if (top>=first.rect.bottom) return null
        return Box(w/32,top,w-w/32,minOf(end,h*96/100))
    }
}
