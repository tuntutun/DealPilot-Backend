package com.dealpilot.mobile

import android.animation.ValueAnimator
import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.Path
import android.graphics.RadialGradient
import android.graphics.RectF
import android.graphics.Shader
import android.os.SystemClock
import android.view.View

/** Logo-blue bubbles with opaque, contrasting glyphs; drawing resources are reused per frame. */
internal class OverlayOrbIconView(context: Context) : View(context) {
    var icon = "spark"
        set(value) { field = value; invalidate() }
    var notice = false
        set(value) { field = value; invalidate() }
    var spinning = false
        set(value) { field = value; invalidate() }
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG)
    private val ringBounds = RectF()
    private var glass: Shader? = null
    private var radius = 0f
    private var centerX = 0f
    private var centerY = 0f
    private var iconUnit = 1f

    override fun onSizeChanged(w: Int, h: Int, oldw: Int, oldh: Int) {
        super.onSizeChanged(w, h, oldw, oldh)
        radius = (w.coerceAtMost(h) / 2f - 1f).coerceAtLeast(1f)
        centerX = w / 2f; centerY = h / 2f; iconUnit = w / 52f
        glass = RadialGradient(centerX - radius * .25f, centerY - radius * .5f, radius * 1.9f,
            GLASS_COLORS, null, Shader.TileMode.CLAMP)
        ringBounds.set(centerX - radius + 4f, centerY - radius + 4f, centerX + radius - 4f, centerY + radius - 4f)
    }
    override fun performClick(): Boolean {
        super.performClick()
        return true
    }
    override fun onDraw(canvas: Canvas) {
        super.onDraw(canvas)
        paint.style = Paint.Style.FILL; paint.shader = if (isEnabled) glass else null; paint.color = 0xFFE4E9F4.toInt()
        canvas.drawCircle(centerX, centerY, radius, paint); paint.shader = null
        paint.style = Paint.Style.STROKE; paint.strokeWidth = resources.displayMetrics.density
        paint.color = if (isEnabled) 0xFF6687FF.toInt() else 0xFFD6DFEF.toInt(); canvas.drawCircle(centerX, centerY, radius - .5f, paint)
        if (spinning && ValueAnimator.areAnimatorsEnabled()) {
            paint.color = 0xB3FFFFFF.toInt()
            val angle = (SystemClock.uptimeMillis() % 3400L) * 360f / 3400f
            canvas.drawArc(ringBounds, angle, 94f, false, paint)
            if (isAttachedToWindow && visibility == VISIBLE) postInvalidateDelayed(32L)
        }
        canvas.save()
        canvas.translate(centerX - 12 * iconUnit, centerY - 12 * iconUnit); canvas.scale(iconUnit, iconUnit)
        paint.color = if (isEnabled) Color.WHITE else 0xFF687B9C.toInt()
        paint.strokeWidth = 1.65f; paint.strokeCap = Paint.Cap.ROUND; paint.strokeJoin = Paint.Join.ROUND
        canvas.drawPath(GLYPHS[icon] ?: GLYPHS.getValue("spark"), paint)
        canvas.restore()
        if (notice) {
            paint.style = Paint.Style.FILL; paint.color = Color.WHITE
            canvas.drawCircle(width - 5 * iconUnit, 5 * iconUnit, 4 * iconUnit, paint)
            paint.color = 0xFF2D5BFF.toInt()
            canvas.drawCircle(width - 5 * iconUnit, 5 * iconUnit, 2.5f * iconUnit, paint)
        }
    }
    companion object {
        private val GLASS_COLORS = intArrayOf(0xFF4770FF.toInt(), 0xFF2D5BFF.toInt(), 0xFF234BD6.toInt())
        private fun path(vararg points: Float) = Path().apply {
            moveTo(points[0], points[1])
            for (i in 2 until points.size step 2) lineTo(points[i], points[i + 1])
        }
        // Paths are immutable after construction and shared by the small UI-thread-only icon views.
        private val GLYPHS = mapOf(
            "spark" to path(12f,3f,14.6f,9.4f,21f,12f,14.6f,14.6f,12f,21f,9.4f,14.6f,3f,12f,9.4f,9.4f,12f,3f),
            "pause" to path(8f,5f,8f,19f).apply { moveTo(16f,5f); lineTo(16f,19f) },
            "play" to path(8f,5f,19f,12f,8f,19f,8f,5f),
            "close" to path(6f,6f,18f,18f).apply { moveTo(6f,18f); lineTo(18f,6f) },
            "check" to path(5f,12f,10f,17f,20f,6f),
            "retry" to Path().apply { addArc(RectF(4f,4f,20f,20f),-160f,290f); moveTo(4f,4f); lineTo(4f,10f); lineTo(10f,10f) },
            "edit" to path(4f,20f,5f,15f,16f,4f,20f,8f,9f,19f,4f,20f).apply { moveTo(14f,6f); lineTo(18f,10f); moveTo(13f,20f); lineTo(21f,20f) },
            "home" to path(3f,11f,12f,4f,21f,11f).apply { moveTo(6f,10f); lineTo(6f,20f); lineTo(18f,20f); lineTo(18f,10f); moveTo(10f,20f); lineTo(10f,14f); lineTo(14f,14f); lineTo(14f,20f) },
            "hand" to path(6f,13f,6f,9f,9f,9f,9f,4f,12f,4f,12f,9f,15f,9f,15f,7f,18f,7f,18f,16f,15f,21f,9f,21f,3f,15f,4f,13f,9f,16f)
        )
    }
}
