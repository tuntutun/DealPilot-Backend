package com.dealpilot.mobile

import android.graphics.*
import android.util.Base64
import org.json.JSONArray
import java.io.ByteArrayOutputStream

/** Only masked, cropped evidence may leave the phone. Checkout OCR stays local. */
internal data class CompareShot(val bitmap: Bitmap, val mask: CompareMask, val mode:ShotMode=ShotMode.DISPLAY)

internal object CompareImages {
    /** Keep unverified buffers unchanged so the ordinary placement check rejects them. */
    fun trimCartWindow(source:Bitmap, site:Store, pane:Box, display:Box):Bitmap {
        if (!source.hasAlpha() || source.width<=pane.width) return source
        val crop=cartWindowCrop(site,display,pane,source.width,source.height) { area ->
            IntArray(area.width*area.height).also {
                source.getPixels(it,0,area.width,area.left,area.top,area.width,area.height)
            }
        } ?: return source
        return renderWindow(source,Rect(crop.left,crop.top,crop.right,crop.bottom),pane,display)
    }

    /** Consumes the window buffer and restores screen coordinates for native nodes. */
    fun placeWindow(source:Bitmap,pane:Box,display:Box):Bitmap {
        val region=windowPlacement(display,pane,source.width,source.height)
            ?: throw CompareCaptureFailure(CompareCaptureFault.COPY)
        if (region==display) return source
        return renderWindow(source,null,region,display)
    }

    private fun renderWindow(source:Bitmap,crop:Rect?,region:Box,display:Box):Bitmap {
        val result=Bitmap.createBitmap(display.width,display.height,Bitmap.Config.ARGB_8888)
        val canvas=Canvas(result)
        canvas.drawColor(Color.WHITE)
        canvas.drawBitmap(source,crop,Rect(region.left,region.top,region.right,region.bottom),null)
        source.recycle()
        return result
    }

    /** The display image is private and mutable. Mask before any OCR, crop or local pixel reads. */
    fun isolate(bitmap: Bitmap, mask: CompareMask): CompareShot {
        val canvas=Canvas(bitmap)
        val pane=mask.pane
        canvas.save()
        canvas.clipOutRect(pane.left,pane.top,pane.right,pane.bottom)
        canvas.drawColor(Color.WHITE)
        canvas.restore()
        val blank=Paint().apply { color=Color.WHITE }
        for (layer in mask.layers) {
            val b=layer.box
            canvas.drawRect(b.left.toFloat(),b.top.toFloat(),b.right.toFloat(),b.bottom.toFloat(),blank)
        }
        return CompareShot(bitmap,mask)
    }

    fun ocr(records: JSONArray) = records.objects().map {
        val b = it.getJSONArray("bounds")
        Cell(it.getString("text").trim(), Box(b.getInt(0), b.getInt(1), b.getInt(2), b.getInt(3)))
    }

    fun cart(image: Bitmap, lines: List<Cell>, page: ComparePage, mask: CompareMask?=null,
             read: ((Bitmap)->JSONArray)?=null): List<Cell> {
        val w = image.width
        val h = image.height
        val stride = w * 15 / 100
        val top = h / 10
        val pixels = IntArray(stride * (h*75/100))
        image.getPixels(pixels,0,stride,0,top,stride,h*75/100)
        val native=mask?.visible(page.cells) ?: page.cells
        val marks=CompareCartChecks.detect(w,h,pixels,stride,top)
        val visible=mask?.visible(marks) ?: marks
        val cells=cartCells(w,h,lines,native,visible)
        val evidence=mask?.visible(cells) ?: cells
        if (read==null || evidence.any { CartSku.checkoutCount(it,w,h)!=null }) return evidence
        // No amount or bare number is admissible. Re-read only the lower-right
        // checkout button at 2x, never the per-row column or the cart header.
        val region=Box(w/2,h*72/100,w,h)
        val part=Bitmap.createBitmap(image,region.left,region.top,region.width,region.height)
        try {
            val zoom=Bitmap.createScaledBitmap(part,region.width*2,region.height*2,true)
            try {
                val extra=checkoutZoom(w,h,region,ocr(read(zoom)))
                return evidence+(mask?.visible(extra) ?: extra)
            } finally { zoom.recycle() }
        } finally { part.recycle() }
    }

    internal fun checkoutZoom(w:Int,h:Int,region:Box,local:List<Cell>):List<Cell> = local.mapNotNull { c ->
        val b=c.rect
        if (b.left<=0 || b.top<=0 || b.right>=region.width*2 || b.bottom>=region.height*2 ||
            b.width<4 || b.height<4) return@mapNotNull null
        val translated=Cell(c.text,Box(region.left+b.left/2,region.top+b.top/2,
            region.left+b.right/2,region.top+b.bottom/2))
        translated.takeIf { CartSku.checkoutCount(it,w,h)!=null }
    }

    /** Reconcile only cart controls and missing text in the item columns. Never
     * import a full accessibility container or a native price into the OCR result. */
    internal fun cartCells(w:Int, h:Int, lines:List<Cell>, native:List<Cell>, marks:List<Cell>):List<Cell> {
        val checks=CompareCartChecks.reconcile(w,h,marks,native)
        val values=lines.toMutableList()
        val amount=Regex("合计|总计|实付|[¥￥]")
        for (c in native) {
            if (c.checked!=null || c.rect.left<0 || c.rect.right>w || c.rect.height !in 1..h/11) continue
            val count=CartSku.checkoutCount(c,w,h)
            if (count!=null) {
                val prior=values.filter { CartSku.checkoutCount(it,w,h)!=null }
                if (prior.isEmpty()) values+=c
                else if (prior.any { CartSku.checkoutCount(it,w,h)!=count || !it.rect.overlaps(c.rect) })
                    throw CompareHold("底部结算件数正在变化，请稍后继续","checkout_conflict")
                continue
            }
            if (c.y !in h/10..h*84/100 || c.rect.height !in w/72..w/14 || c.rect.width<=0) continue
            if (c.rect.left !in w/11..w*54/100 || c.text.length !in 2..100 ||
                !ComparePage.safeText(c.text) || amount.containsMatchIn(c.text)) continue
            if (c.rect.left<=w/4 && c.rect.right<w/5) continue
            if (values.none { it.rect.overlaps(c.rect) }) values+=c
        }
        return values+checks
    }

    fun productBox(p: ComparePage, words: List<Cell>,reviewDetail:Boolean=false): Box {
        val w = p.width
        val h = p.height
        val safe = Box(0,h/13,w,h*86/100)
        val stop=minOf(safe.bottom,CandidateBinding.productEnd(words,h))
        // A heading in the image carousel can otherwise crop away the very
        // product image needed to tell a detail from a picker.
        if (reviewDetail && p.sheet && stop>=h*.32)
            return Box(w/32,safe.top,w*31/32,minOf(stop,h*74/100))
        val image = p.nodes.filter { it.optString("className").contains("Image") }
            .map { it.box() }.filter { it.width > w*.18 && it.height > w*.16 && it.height < h*.6 &&
                it.bottom <= stop && it.top >= h*.025 && it.right <= w && it.left >= 0 }
            .maxByOrNull { it.width * it.height }
        if (image != null && !p.sheet) return image
        if (p.sheet) {
            val anchor = words.filter { it.y in h/6..h*79/100 &&
                Regex("^已选|^选择规格|^颜色|^购买数量|^尺码|^版本|^款式|^尺寸|^容量|^型号|^套餐|^机身颜色|^存储").containsMatchIn(it.label) }
                .minOfOrNull { it.rect.top } ?: throw CompareHold("请展开已选规格后继续","product_region")
            val bottom = minOf(h*91/100,words.filter { it.y>anchor &&
                it.label in setOf("加入购物车","立即购买","确定","确认") }.minOfOrNull { it.rect.top } ?: h*90/100)
            return Box(w/32,maxOf(safe.top,anchor-h/12,bottom-h*67/100),w*31/32,bottom)
        }
        if (!p.detail || stop < h*.32) throw CompareHold("请回到商品主图或规格面板","product_region")
        return Box(w/18,h/8,w*17/18,minOf(stop,h*46/100))
    }

    // Only the live action strip. Exclude the feed, delivery row and system area.
    fun toolbarBox(p:ComparePage,words:List<Cell>,mask:CompareMask,reviewed:Cell?=null):Box? {
        if (p.sheet && !p.inlineSpecs && reviewed==null || !p.detail || p.isCartSurface() || p.protected || p.blocked ||
            p.resultsHeader || p.explicitSheet || !p.state.optBoolean("screenReady")) return null
        val button=reviewed?.rect ?: SkuEntry.probe(p).button?.box() ?: words.filter {
            SkuEntry.isAdd(it.label) && it.rect.top>=p.height*.68 && it.rect.width>=30
        }.map { it.rect }.distinct().singleOrNull() ?: return null
        val pad=if (reviewed!=null) p.height/55 else 0
        val strip=Box(0,button.top-pad,p.width,button.bottom+pad)
        if (strip.height !in 30..p.height/8 || strip.height*2>p.width || strip.bottom>p.height || mask.covers(strip) ||
            words.any { it.rect.overlaps(strip) && ComparePage.personal.containsMatchIn(it.text) }) return null
        return strip
    }

    fun crop(image: Bitmap, region: Box, words: List<Cell>, limit: Int=760,toolbar:Boolean=false,picker:Boolean=false): ByteArray {
        if (region.width < 30 || region.height < 30 || region.height > image.height*(if (picker) .88 else .68) ||
            region.top < image.height*.023 || (!toolbar && region.bottom > image.height*.965) ||
            (toolbar && (region.top<image.height*.68 || region.height>image.height/8)) ||
            !Box(0,0,image.width,image.height).contains(region))
            throw CompareHold("请让商品完整显示后继续")
        val scale = minOf(1f,limit.toFloat()/maxOf(region.width,region.height))
        val out = Bitmap.createBitmap((region.width*scale).toInt(),(region.height*scale).toInt(),Bitmap.Config.ARGB_8888)
        try {
            val canvas = Canvas(out)
            canvas.scale(scale,scale)
            canvas.translate(-region.left.toFloat(),-region.top.toFloat())
            canvas.drawBitmap(image,0f,0f,null)
            val mask = Paint().apply { color = Color.WHITE }
            for (word in words) if (ComparePage.personal.containsMatchIn(word.text)) {
                val r = word.rect
                canvas.drawRect(0f,r.top-10f,image.width.toFloat(),r.bottom+10f,mask)
            }
            return jpeg(out)
        } finally { out.recycle() }
    }

    fun encoded(bytes: ByteArray): String = Base64.encodeToString(bytes, Base64.NO_WRAP)
    fun numbered(pair: List<ByteArray>, first: Int): String {
        require(pair.size in 1..2)
        val out = Bitmap.createBitmap(520*pair.size,610,Bitmap.Config.ARGB_8888)
        try {
            val canvas = Canvas(out)
            canvas.drawColor(Color.WHITE)
            val paint = Paint(Paint.ANTI_ALIAS_FLAG or Paint.FILTER_BITMAP_FLAG).apply { textSize=40f; color=Color.BLACK }
            for ((i, bytes) in pair.withIndex()) {
                val picture = BitmapFactory.decodeByteArray(bytes,0,bytes.size)
                val ratio = minOf(510f/picture.width,550f/picture.height)
                val left = 520f*i+5f
                canvas.drawText("#"+(first+i),left,43f,paint)
                canvas.drawBitmap(picture,null,RectF(left,52f,left+picture.width*ratio,52f+picture.height*ratio),paint)
                picture.recycle()
            }
            return encoded(jpeg(out))
        } finally { out.recycle() }
    }

    private fun jpeg(bitmap: Bitmap) = ByteArrayOutputStream().use { out ->
        check(bitmap.compress(Bitmap.CompressFormat.JPEG,86,out))
        out.toByteArray()
    }
}
