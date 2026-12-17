package com.dealpilot.mobile

import android.graphics.*
import android.util.Base64
import org.json.JSONArray
import java.io.ByteArrayOutputStream

/** No cart or full-display encoder. Cards and the main product are clipped before leaving the phone. */
internal data class CompareShot(val bitmap: Bitmap, val mask: CompareMask)

internal object CompareImages {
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

    fun cart(image: Bitmap, lines: List<Cell>, page: ComparePage, mask: CompareMask?=null): List<Cell> {
        val w = image.width
        val h = image.height
        val stride = w * 15 / 100
        val top = h / 10
        val pixels = IntArray(stride * (h*75/100))
        image.getPixels(pixels,0,stride,0,top,stride,h*75/100)
        val native=mask?.visible(page.cells) ?: page.cells
        val checks = native.filter { it.checked != null && it.x < w*.18 }
        val found = if (checks.none { it.y < h*.8 }) CompareCartChecks.detect(w,h,pixels,stride,top) else checks
        // Preserve native quantity and +/- labels if the OCR engine lost the row stepper.
        val quantity = native.filter { c ->
            c.x > w*.6 && c.y < h*.84 && c.text.matches(Regex("""(?:数量[:：]?|[xX×])?[0-9]{1,3}|[+＋−-]""")) &&
                lines.none { it.rect.overlaps(c.rect) && it.text == c.text }
        }
        val cells=lines+found+quantity
        return mask?.visible(cells) ?: cells
    }

    fun productBox(p: ComparePage, words: List<Cell>): Box {
        val w = p.width
        val h = p.height
        val safe = Box(0,h/13,w,h*86/100)
        val stop = words.filter { it.y > h*.18 && Regex("为你推荐|猜你喜欢|商品评价|看了又看|相似商品|图文详情").containsMatchIn(it.text) }
            .minOfOrNull { it.rect.top } ?: safe.bottom
        val image = p.nodes.filter { it.optString("className").contains("Image") }
            .map { it.box() }.filter { it.width > w*.18 && it.height > w*.16 && it.height < h*.6 &&
                it.bottom <= stop && it.top >= h*.025 && it.right <= w && it.left >= 0 }
            .maxByOrNull { it.width * it.height }
        if (image != null && !p.sheet) return image
        if (p.sheet) {
            val anchor = words.filter { it.y in h/6..h*79/100 &&
                Regex("^已选|^选择规格|^颜色|^购买数量|^尺码|^版本|^款式|^尺寸|^容量|^型号|^套餐|^机身颜色|^存储").containsMatchIn(it.label) }
                .minOfOrNull { it.rect.top } ?: throw CompareHold("请展开已选规格后继续")
            val bottom = minOf(h*91/100,words.filter { it.y>anchor &&
                it.label in setOf("加入购物车","立即购买","确定","确认") }.minOfOrNull { it.rect.top } ?: h*90/100)
            return Box(w/32,maxOf(safe.top,anchor-h/12,bottom-h*67/100),w*31/32,bottom)
        }
        if (!p.detail || stop < h*.32) throw CompareHold("请回到商品主图或规格面板")
        return Box(w/18,h/8,w*17/18,minOf(stop,h*46/100))
    }

    fun crop(image: Bitmap, region: Box, words: List<Cell>, limit: Int=760): ByteArray {
        if (region.width < 30 || region.height < 30 || region.height > image.height*.68 ||
            region.top < image.height*.023 || region.bottom > image.height*.965 ||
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
