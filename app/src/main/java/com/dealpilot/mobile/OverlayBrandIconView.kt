package com.dealpilot.mobile

import android.content.Context
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.Path
import android.view.View

/** The same open D as the app's drawer entry; adjacent words carry the task state. */
internal class OverlayBrandIconView(context: Context, private val icon: String, color: Int) : View(context) {
    private val pen = Paint(Paint.ANTI_ALIAS_FLAG).apply {
        this.color = color; style = Paint.Style.STROKE; strokeWidth = 2f
        strokeCap = Paint.Cap.ROUND; strokeJoin = Paint.Join.ROUND
    }
    init { importantForAccessibility = IMPORTANT_FOR_ACCESSIBILITY_NO }
    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        canvas.save(); canvas.scale(width / 32f, height / 32f)
        val outline = Path().apply {
            moveTo(23.8f,9f); cubicTo(21.6f,6.4f,19f,5f,16f,5f)
            lineTo(7f,5f); lineTo(7f,27f); lineTo(16f,27f)
            cubicTo(19f,27f,21.6f,25.6f,23.8f,23f)
        }
        canvas.drawPath(outline,pen)
        fun line(x:Float,y:Float,endX:Float,endY:Float) = canvas.drawLine(x,y,endX,endY,pen)
        when(icon) {
            "pause" -> { line(13f,13f,13f,19f); line(18f,13f,18f,19f) }
            "retry","info" -> { line(16f,12f,16f,17f); canvas.drawPoint(16f,20f,pen) }
            "search" -> { line(12f,19f,18f,13f); line(14f,13f,18f,13f); line(18f,13f,18f,17f) }
            "offer","document" -> { line(12f,14f,19f,14f); line(12f,18f,17f,18f) }
            "cart" -> { line(12f,16f,15f,19f); line(15f,19f,20f,13f) }
            "bag","select" -> { line(12f,13f,12f,19f); line(12f,19f,19f,19f); line(19f,19f,19f,13f) }
            "hand" -> canvas.drawCircle(16f,16f,2f,pen)
            else -> line(12f,16f,19f,16f)
        }
        canvas.restore()
    }
}
