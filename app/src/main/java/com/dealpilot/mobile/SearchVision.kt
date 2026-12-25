package com.dealpilot.mobile

import android.graphics.Bitmap
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Rect
import androidx.core.graphics.createBitmap
import java.io.ByteArrayOutputStream
import kotlin.math.abs
import kotlin.math.min

/** Only the crop and the availability of the tool may cross the planner boundary.
 * The binding and tap point belong to the local executor. */
internal class SearchVisual(val crop:ByteArray,val canOpen:Boolean,private val binding:VisualBinding?=null) {
    private var claimed=false
    fun matchesJd(p:ComparePage):Boolean = !claimed && canOpen && binding?.jd!=null &&
        JdSearchEvidence.matches(p,binding)

    fun claim():VisualBinding? {
        if (claimed || !canOpen || binding?.canOpen!=true) return null
        claimed=true
        return binding
    }
}

internal data class VisualBinding(
    val site:Store,val window:Int,val width:Int,val height:Int,val homeTab:Box,
    val region:Box,val hint:Box,val label:String,val submit:Box?,val canOpen:Boolean,
    val jd:JdSearchAnchor?=null
) {
    // Never tap the right-hand search action. It submits a default suggestion.
    val point get()=jd?.point ?: Box(hint.x,hint.y,hint.x+1,hint.y+1)
}

/** A fallback for a home bar without a usable accessibility search node.
 * A hot word, magnifier, detached submit button or page title cannot qualify. */
internal object SearchVision {
    private val hints=setOf("全站搜索","搜索商品","搜商品","搜索宝贝","搜索京东商品","搜索淘宝商品","搜索天猫商品")
    private val hazard=Regex("验证|登录|授权|确认订单|订单详情|收银台|店内|本店")

    fun available(site:Store,p:ComparePage):Boolean =
        site.pkg==p.pkg && SearchBinding.home(p) && (site==Store.TB || SearchBinding.bar(p)==null) &&
            homeTab(p)!=null && p.nodes.none { it.optBoolean("password") }

    private fun homeTab(p:ComparePage)=p.nodes.singleOrNull {
        val name=p.label(it).replace(Regex("[，, ]"),"")
        it.box().top>p.height*.78 && it.box().right<=p.width*.31 &&
            name in setOf("首页","首页已选中","首页首页已选中") &&
            (it.optBoolean("selected") || name.endsWith("已选中"))
    }?.box()

    private fun safeRow(p:ComparePage,area:Box,hint:Box,submit:Box?):Boolean {
        val row=p.nodes.filter { it.box().overlaps(area) }
        if (row.any { it.optBoolean("editable") || !it.isNull("checked") }) return false
        var fieldSeen=false
        return row.all { n ->
            val label=p.label(n)
            val clickable=n.optBoolean("clickable")
            when {
                !clickable && (label.isBlank() || label in hints || label=="搜索") -> true
                p.pkg!=Store.TB.pkg || clickable && !n.optBoolean("enabled") -> false
                label=="搜索" && submit!=null && n.box().contains(submit) && n.box().left>hint.right -> true
                (label in hints || label in setOf("搜索栏","搜索框") || n===SearchBinding.bar(p)) &&
                    n.box().contains(hint) && (submit==null || !n.box().overlaps(submit)) &&
                    n.box().height<=p.height/10 && (!clickable || !fieldSeen) -> {
                    if (clickable) fieldSeen=true
                    true
                }
                else -> false
            }
        }
    }

    fun matches(p:ComparePage,b:VisualBinding):Boolean =
        if (b.jd!=null) JdSearchEvidence.matches(p,b)
        else p.window==b.window && p.width==b.width && p.height==b.height && available(b.site,p) &&
            homeTab(p)==b.homeTab && safeRow(p,b.region,b.hint,b.submit)

    /** Check for the long, plain field between placeholder and button. A lone
     * label on a blank page needs contrasting boundaries above AND below. */
    private fun field(hint:Box,w:Int,submit:Box?,pixel:(Int,Int)->Int):Boolean {
        val start=hint.right+w/32
        val end=min(w*7/10,(submit?.left ?: w)-w/24)
        if (end-start<w/7) return false
        fun light(x:Int,y:Int):Boolean {
            val c=pixel(x,y)
            return c ushr 24==255 && minOf(c shr 16 and 255,c shr 8 and 255,c and 255)>=216
        }
        val columns=(0..8).map { start+(end-start)*it/8 }
        val half=w/64
        if (columns.any { x -> !light(x,hint.y-half) || !light(x,hint.y) || !light(x,hint.y+half) }) return false
        if (submit!=null) return true
        return listOf(-1,1).all { direction ->
            (w/40..w/17).any { dy -> columns.all { x -> !light(x,hint.y+direction*dy) } }
        }
    }

    fun locate(site:Store,p:ComparePage,lines:List<Cell>,mask:CompareMask,
               pixel:(Int,Int)->Int):VisualBinding? {
        if (!available(site,p)) return null
        val w=p.width
        val h=p.height
        val top=lines.filter { it.y<h*.25 }
        if (top.any { hazard.containsMatchIn(it.text) || ComparePage.localSearch.containsMatchIn(it.text) ||
                ComparePage.gate.containsMatchIn(it.text) || ComparePage.limits.containsMatchIn(it.text) }) return null
        val placeholder=top.singleOrNull { it.text.trim() in hints } ?: return null
        val caption=placeholder.text.trim()
        if (caption.contains("京东") && site!=Store.JD || caption.contains("淘宝") && site!=Store.TB ||
            caption.contains("天猫") && site!=Store.TM) return null
        val hint=placeholder.rect
        if (hint.left<w*.065 || hint.right>w*.55 || hint.width !in w/15..w/2 ||
            hint.height !in w/65..w/16 || hint.width !in hint.height*2..hint.height*10) return null
        val area=Box(w/24,hint.y-w/16,w*23/24,hint.y+w/16)
        if (area.top<h*.025 || area.bottom>h*.25 || !mask.pane.contains(area) ||
            mask.covers(area)) return null
        val others=lines.filter { it!==placeholder && area.overlaps(it.rect) }
        val submit=others.singleOrNull()?.takeIf {
            it.text.trim()=="搜索" && it.rect.left>w*.68 && it.rect.width in w/25..w/6 &&
                it.rect.height in w/65..w/16 && abs(it.y-hint.y)<w/40 && area.contains(it.rect)
        }?.rect
        if (others.isNotEmpty() && submit==null || !safeRow(p,area,hint,submit)) return null
        val strong=field(hint,w,submit,pixel)
        return VisualBinding(site,p.window,w,h,homeTab(p) ?: return null,area,hint,caption,submit,strong)
    }

    /** Whitelist the exact recognized label rectangles, keeping their relative
     * positions. No other pixels (header, hot words, profile, feed) are copied. */
    fun crop(bitmap:Bitmap,b:VisualBinding):ByteArray =
        maskedHeader(bitmap,b.region,listOfNotNull(b.hint,b.submit))

    fun maskedHeader(bitmap:Bitmap,region:Box,visible:List<Box>):ByteArray {
        val image=createBitmap(640,112)
        try {
            val canvas=Canvas(image)
            canvas.drawColor(Color.WHITE)
            val scale=min(640f/region.width,112f/region.height)
            canvas.translate((640-region.width*scale)/2,(112-region.height*scale)/2)
            canvas.scale(scale,scale)
            canvas.translate(-region.left.toFloat(),-region.top.toFloat())
            for (label in visible) {
                val box=Rect(label.left,label.top,label.right,label.bottom)
                canvas.drawBitmap(bitmap,box,box,null)
            }
            return ByteArrayOutputStream().use {
                check(image.compress(Bitmap.CompressFormat.JPEG,90,it))
                it.toByteArray()
            }
        } finally { image.recycle() }
    }
}
