package com.dealpilot.mobile

import android.content.Context
import android.graphics.Canvas
import android.graphics.Paint
import android.graphics.Path
import android.graphics.RectF
import android.view.View

/** Static 24-unit line icons; the task status carries meaning without decorative animation. */
internal class OverlayPanelIconView(context: Context, private val icon: String, color: Int) : View(context) {
    private val pen=Paint(Paint.ANTI_ALIAS_FLAG).apply {this.color=color;style=Paint.Style.STROKE;strokeWidth=1.7f;strokeCap=Paint.Cap.ROUND;strokeJoin=Paint.Join.ROUND}
    init {importantForAccessibility=IMPORTANT_FOR_ACCESSIBILITY_NO}
    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        canvas.save();canvas.scale(width/24f,height/24f)
        fun line(x:Float,y:Float,x2:Float,y2:Float)=canvas.drawLine(x,y,x2,y2,pen)
        fun path(vararg points:Float){val p=Path();p.moveTo(points[0],points[1]);for(i in 2 until points.size step 2)p.lineTo(points[i],points[i+1]);canvas.drawPath(p,pen)}
        when(icon){
            "dp"->{
                canvas.save();canvas.scale(.75f,.75f)
                val mark=Path();mark.moveTo(14f,5f);mark.lineTo(14f,19f)
                mark.arcTo(RectF(4f,14f,14f,24f),0f,270f);mark.lineTo(14f,14f)
                mark.moveTo(18f,27f);mark.lineTo(18f,13f)
                mark.arcTo(RectF(18f,8f,28f,18f),180f,270f);mark.lineTo(18f,18f)
                canvas.drawPath(mark,pen);canvas.restore()
            }
            "fold"->path(15f,6f,9f,12f,15f,18f)
            "expand"->path(9f,6f,15f,12f,9f,18f)
            "pause"->{line(8f,5f,8f,19f);line(16f,5f,16f,19f)}
            "play"->path(8f,5f,19f,12f,8f,19f,8f,5f)
            "more"->{for(x in listOf(5f,12f,19f))canvas.drawCircle(x,12f,.8f,pen)}
            "grip"->{for(y in listOf(8f,12f,16f))line(8f,y,16f,y)}
            "home"->{path(3f,10f,12f,3f,21f,10f);path(6f,9f,6f,21f,18f,21f,18f,9f);path(10f,21f,10f,14f,14f,14f,14f,21f)}
            "edit"->{path(5f,15f,16f,4f,20f,8f,9f,19f,4f,20f,5f,15f);line(13f,7f,17f,11f)}
            "stop"->canvas.drawRoundRect(RectF(5f,5f,19f,19f),2f,2f,pen)
            "retry"->{canvas.drawArc(RectF(4f,4f,20f,20f),-135f,290f,false,pen);path(4f,3f,4f,9f,10f,9f)}
            "hand","select"->{val p=Path();p.moveTo(8f,12f);p.lineTo(8f,5f);p.cubicTo(8f,2f,12f,2f,12f,5f);p.lineTo(12f,11f);p.cubicTo(13f,8f,15f,8f,15f,11f);p.cubicTo(16f,9f,18f,9f,18f,12f);p.cubicTo(20f,10f,21f,12f,21f,14f);p.lineTo(21f,16f);p.cubicTo(21f,23f,13f,23f,9f,19f);p.lineTo(4f,14f);p.cubicTo(2f,11f,5f,9f,8f,12f);canvas.drawPath(p,pen)}
            "offer"->{path(3f,5f,21f,5f,21f,9f);canvas.drawArc(RectF(18f,9f,24f,15f),90f,180f,false,pen);path(21f,15f,21f,19f,3f,19f,3f,15f);canvas.drawArc(RectF(0f,9f,6f,15f),-90f,180f,false,pen);line(3f,9f,3f,5f);for(y in listOf(8f,12f,16f))line(15f,y,15f,y+1f)}
            "bag"->{path(5f,8f,19f,8f,21f,21f,3f,21f,5f,8f);canvas.drawArc(RectF(8f,2f,16f,13f),180f,180f,false,pen)}
            "cart"->{path(2f,4f,5f,4f,8f,16f,19f,16f,22f,7f,6f,7f);canvas.drawCircle(9f,21f,1f,pen);canvas.drawCircle(18f,21f,1f,pen)}
            "document"->{path(5f,3f,15f,3f,20f,8f,20f,21f,5f,21f,5f,3f);path(15f,3f,15f,8f,20f,8f);line(9f,12f,16f,12f);line(9f,16f,16f,16f)}
            else->{canvas.drawCircle(10f,10f,6f,pen);line(15f,15f,21f,21f)}
        }
        canvas.restore()
    }
}
