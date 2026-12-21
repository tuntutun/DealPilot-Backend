package com.dealpilot.mobile

import android.graphics.Bitmap
import org.json.JSONArray
import kotlin.math.abs

/** When full-frame OCR drops a small Taobao ×N, zoom only the right edge near
 * the checked item. A store header can precede it. Never infer N from checkout. */
internal object CartQuantityZoom {
    private val chip=Regex("[×xX][1-9]\\d{0,2}")

    fun region(p:ComparePage, cells:List<Cell>):Box? {
        if (p.pkg!=Store.TB.pkg) return null
        val w=p.width
        val h=p.height
        val marks=cells.filter { it.checked==true && it.x<w*.16 && it.y in h/10..h*85/100 }
        if (marks.size !in 1..2) return null
        val y=marks.maxOf { it.y }
        val box=Box(w*74/100,maxOf(h/10,y-w/3),w,minOf(h*85/100,y+w/4))
        if (cells.any { it.rect.overlaps(box) && chip.matches(it.text.replace(" ","")) }) return null
        return box
    }

    fun translate(region:Box, local:List<Cell>):List<Cell> = local.mapNotNull { c ->
        val label=c.text.replace(" ","")
        val b=c.rect
        if (!chip.matches(label) || b.left<=0 || b.top<=0 || b.right>=region.width*2 ||
            b.bottom>=region.height*2 || b.width<4 || b.height<4) return@mapNotNull null
        Cell(label, Box(region.left+b.left/2,region.top+b.top/2,region.left+b.right/2,region.top+b.bottom/2))
    }
}

internal fun checkedQuantityCells(image:Bitmap, p:ComparePage, cells:List<Cell>,
                                  read:(Bitmap)->JSONArray):List<Cell> {
    val extra=cartQuantityCells(image,p,cells,read)
    val region=CartQuantityZoom.region(p,cells+extra) ?: return extra
    val crop=Bitmap.createBitmap(image,region.left,region.top,region.width,region.height)
    try {
        val zoom=Bitmap.createScaledBitmap(crop,region.width*2,region.height*2,true)
        try {
            return extra+CartQuantityZoom.translate(region,CompareImages.ocr(read(zoom)))
        } finally { zoom.recycle() }
    } finally { crop.recycle() }
}

/** Full-frame OCR often drops the small ×1 chip. Re-read just the quantity column locally. */
internal fun cartQuantityCells(image: Bitmap, p: ComparePage, lines: List<Cell>,
                               read: (Bitmap) -> JSONArray): List<Cell> {
    val left=p.width*76/100
    val top=p.height/9
    val part=Bitmap.createBitmap(image,left,top,p.width-left,p.height*73/100)
    return try {
        CompareImages.ocr(read(part)).mapNotNull { cell ->
            val label=cell.text.replace(" ","")
            if (!Regex("""(?:[×xX]?[1-9]\d{0,2}|[+＋−-])""").matches(label)) return@mapNotNull null
            val b=cell.rect
            val box=Box(b.left+left,b.top+top,b.right+left,b.bottom+top)
            Cell(label,box).takeUnless { lines.any { old -> old.rect.overlaps(box) && old.text==label } }
        }
    } finally { part.recycle() }
}

/** Only a local title fragment above the checked row's grey arrow is eligible.
 * The detail page supplies a name, never the selected SKU or quantity. */
internal object CartTitleGuard {
    private val controls=Regex("按钮|选择规格|选规格|领券|优惠|明细|结算|支付|下单|删除|移除|全选|勾选|加购|加购物车|加入购物车|购买|数量|确认|保存|换购|找相似|收藏|分享|去使用|立即领取|换新|^[+＋−-]$|[¥￥]")
    private val controlTypes=Regex("(Button|CheckBox|Switch|EditText|Spinner|SeekBar|Toggle)$")
    private val controlId=Regex("(^|_)(btn|button|checkbox|check_box|delete|remove|submit|coupon|pay|checkout|add_cart|cart_add|quantity)(_|$)",RegexOption.IGNORE_CASE)

    fun target(site: Store, prior: ComparePage, current: ComparePage, previous: SkuRow, row: SkuRow): Box? {
        if (prior.frame>=current.frame || prior.identity!=current.identity || prior.pkg!=site.pkg ||
            prior.selected!=current.selected || prior.qty!=current.qty || previous===row || !previous.stable(row))
            return null
        val before=previous.titleBox ?: return null
        val title=row.titleBox ?: return null
        if (abs(title.x-before.x)>3 || abs(title.y-before.y)>3 ||
            abs(title.width-before.width)>6 || abs(title.height-before.height)>6) return null
        // OCR runs off-thread. A refreshed cart can replace the item under the same
        // coordinates without changing its activity, selection count or quantity.
        fun nativeTitles(p: ComparePage, box: Box)=p.cells.filter {
            it.rect.height<=box.height*2 && it.text.isNotBlank() &&
                box.x in it.rect.left until it.rect.right && box.y in it.rect.top until it.rect.bottom
        }.map { it.text.keyText() }.toSet()
        if (nativeTitles(prior,before)!=nativeTitles(current,title)) return null
        return title.takeIf { allowed(prior,previous,before) && allowed(current,row,title) }
    }

    private fun allowed(p: ComparePage, row: SkuRow, title: Box): Boolean {
        val w=p.width
        val h=p.height
        val arrow=row.arrow
        if (!p.state.optBoolean("screenReady") || p.blocked || p.protected || p.sheet || p.detail ||
            !(p.cart || p.headedCart || p.state.optBoolean("cartHeaderCandidate"))) return false
        if (row.title.keyText().length<2 || row.qty<1 || row.sku.isBlank() || controls.containsMatchIn(row.title) ||
            ComparePage.personal.containsMatchIn(row.title) || !row.crop.contains(title) || !row.crop.contains(arrow) ||
            title.left<w/4 || title.x !in w*30/100..w*79/100 || title.right>w*98/100 ||
            title.width<w/25 || title.height !in h/200..h/20 || title.top<h/9 ||
            title.bottom>=arrow.top || arrow.y-title.y !in h/100..h/7 ||
            arrow.x !in w*32/100..w*95/100 || arrow.y !in h/8..h*85/100) return false
        if (p.cells.any { it.checked==false && it.x<w*.16 && it.y-arrow.y in -h/50..h/24 &&
                "全选" !in it.label && "店铺" !in it.label }) return false
        return p.nodes.none { n ->
            val box=n.box()
            if (!box.overlaps(title)) return@none false
            val text=p.label(n)
            n.optBoolean("editable") || !n.isNull("checked") ||
                controlTypes.containsMatchIn(n.optString("className")) ||
                controlId.containsMatchIn(n.optString("resourceId").substringAfterLast('/')) ||
                controls.containsMatchIn(text) ||
                n.optBoolean("clickable") && (!n.optBoolean("enabled") ||
                    text.isBlank() && !box.contains(title) ||
                    box.height<=title.height*2 && ComparePage.unsafe.containsMatchIn(text))
        }
    }

    // Some cart engines expose "title ... x1" as a single box. Never tap that box.
    // Require a separate local OCR token above the arrow and left of the quantity controls.
    fun bindFragment(row:SkuRow, w:Int, cells:List<Cell>):Box? {
        val title=row.title.keyText().trimEnd('.','…')
        if (title.length<2 || controls.containsMatchIn(row.title)) return null
        return cells.filter { c ->
            val key=c.text.keyText().trimEnd('.','…')
            key.length>=2 && title.startsWith(key) && ComparePage.safeText(c.text) &&
                c.checked==null && !c.selected && !controls.containsMatchIn(c.text) &&
                row.crop.contains(c.rect) && c.rect.left>w/4 && c.rect.right<=w*73/100 &&
                c.rect.bottom<row.arrow.top && c.rect.width>=w/14 && c.rect.height in w/60..w/12
        }.singleOrNull()?.rect
    }

    fun titleFragment(row:SkuRow, image:Bitmap, read:(Bitmap)->JSONArray):SkuRow {
        if (row.titleBox!=null) return row
        val left=image.width/4
        val top=row.crop.top
        val width=image.width*73/100-left
        val height=row.arrow.top-top
        if (height !in image.width/32..image.width/4 || top<0 || top+height>image.height) return row
        val crop=Bitmap.createBitmap(image,left,top,width,height)
        val cells=try {
            CompareImages.ocr(read(crop)).map { c ->
                val r=c.rect
                c.copy(rect=Box(left+r.left,top+r.top,left+r.right,top+r.bottom))
            }
        } finally { crop.recycle() }
        return row.copy(titleBox=bindFragment(row,image.width,cells))
    }

    /** Re-bind the entire checked row to a fresh masked image. A missing field is not permission to tap. */
    fun recheck(site: Store, p: ComparePage, shot: CompareShot, read: (Bitmap)->JSONArray): SkuRow? {
        val image=shot.bitmap
        val mask=shot.mask
        if (image.width!=p.width || image.height!=p.height) return null
        val lines=mask.visible(CompareImages.ocr(read(image)))
        if (lines.any { ComparePage.gate.containsMatchIn(it.text) }) throw CompareHold("请先完成登录或验证")
        if (lines.any { ComparePage.limits.containsMatchIn(it.text) }) throw CompareExit(site.title+"今天限制访问，已停止")
        if (CartSku.panel(lines+mask.visible(p.cells),p.width,p.height)!=null) return null
        mask.selectedRow(p.cells+lines,p.width,p.height)
        mask.footer(p.cells+lines,p.width,p.height,false)
        val cells=CompareImages.cart(image,lines,p,mask)
        fun locate(words: List<Cell>)=CartSku.locate(site,p.width,p.height,words,
            { CartSku.stepper(p.width,p.height,it,image::getPixel) }) {
                CartSpecArrow.find(p.width,p.height,it.rect,image::getPixel)
            }
        val fresh=try { locate(cells) } catch (e: CompareHold) {
            mask.missing(e,p.cells+lines,p.width,p.height)
            if (!e.observation.startsWith("row_missing")) throw e
            val extras=mask.visible(checkedQuantityCells(image,p,cells,read))
            if (extras.isEmpty()) throw e
            locate(cells+extras)
        }
        mask.row(fresh,p.width,p.height)
        val bound=titleFragment(fresh,image,read)
        val title=bound.titleBox ?: return null
        if (lines.any { it.rect.overlaps(title) && controls.containsMatchIn(it.label) }) return null
        return bound
    }
}
