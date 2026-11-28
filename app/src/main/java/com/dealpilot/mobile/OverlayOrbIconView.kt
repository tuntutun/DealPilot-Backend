package com.dealpilot.mobile

import android.animation.ObjectAnimator
import android.animation.ValueAnimator
import android.content.Context
import android.graphics.Canvas
import android.graphics.Color
import android.graphics.Paint
import android.graphics.RectF
import android.view.View
import android.view.animation.LinearInterpolator
import android.widget.FrameLayout

/** Static monochrome artwork; two cached layers rotate without a drawing timer. */
internal class OverlayOrbIconView(context: Context) : FrameLayout(context) {
    var icon = "spark"
        set(value) { if (field != value) { field = value; face.invalidate() } }
    var notice = false
        set(value) { if (field != value) { field = value; face.invalidate() } }
    var mainOrb = false
        set(value) { field = value; refresh() }
    var motionVisible = true
        set(value) { field = value; refresh() }
    var spinning = false
        set(value) { field = value; syncMotion() }
    private val face = Artwork(0)
    private val bar = Artwork(1)
    private val dot = Artwork(2)
    private var barAnimation: ObjectAnimator? = null
    private var dotAnimation: ObjectAnimator? = null
    private var savedTime = 690L
    init {
        clipChildren = false
        listOf(face, bar, dot).forEach {
            it.isClickable = false; it.isFocusable = false
            it.importantForAccessibility = IMPORTANT_FOR_ACCESSIBILITY_NO
            addView(it, LayoutParams(LayoutParams.MATCH_PARENT, LayoutParams.MATCH_PARENT))
        }
        bar.rotation = OverlayOrbMotion.bar(savedTime.toDouble() / OverlayOrbMotion.DURATION)
        dot.rotation = bar.rotation + OverlayOrbMotion.gap(savedTime.toDouble() / OverlayOrbMotion.DURATION)
        refresh()
    }
    private fun refresh() {
        face.invalidate()
        bar.visibility = if (mainOrb && motionVisible) VISIBLE else GONE
        dot.visibility = bar.visibility
        syncMotion()
    }
    private fun animator(view: View, values: FloatArray) = ObjectAnimator.ofFloat(view, View.ROTATION, *values).apply {
        duration = OverlayOrbMotion.DURATION; repeatCount = ValueAnimator.INFINITE
        interpolator = LinearInterpolator()
    }
    private fun syncMotion() {
        val run = mainOrb && motionVisible && spinning && isEnabled && isAttachedToWindow && isShown &&
            windowVisibility == VISIBLE && ValueAnimator.areAnimatorsEnabled()
        if (!run) { barAnimation?.pause(); dotAnimation?.pause(); return }
        if (barAnimation == null) {
            bar.setLayerType(LAYER_TYPE_HARDWARE, null); dot.setLayerType(LAYER_TYPE_HARDWARE, null)
            barAnimation = animator(bar, OverlayOrbMotion.barFrames)
            dotAnimation = animator(dot, OverlayOrbMotion.dotFrames)
            barAnimation!!.start(); dotAnimation!!.start()
            barAnimation!!.currentPlayTime = savedTime; dotAnimation!!.currentPlayTime = savedTime
        } else { barAnimation?.resume(); dotAnimation?.resume() }
    }
    override fun onAttachedToWindow() { super.onAttachedToWindow(); syncMotion() }
    override fun onDetachedFromWindow() {
        savedTime = (barAnimation?.currentPlayTime ?: savedTime) % OverlayOrbMotion.DURATION
        barAnimation?.cancel(); dotAnimation?.cancel(); barAnimation = null; dotAnimation = null
        bar.setLayerType(LAYER_TYPE_NONE, null); dot.setLayerType(LAYER_TYPE_NONE, null)
        super.onDetachedFromWindow()
    }
    override fun onVisibilityChanged(changedView: View, visibility: Int) {
        super.onVisibilityChanged(changedView, visibility)
        // Framework callbacks can occur before subclass field initialization.
        if (childCount == 3) syncMotion()
    }
    override fun onWindowVisibilityChanged(visibility: Int) {
        super.onWindowVisibilityChanged(visibility)
        if (childCount == 3) syncMotion()
    }
    override fun performClick(): Boolean { super.performClick(); return true }
    private inner class Artwork(private val kind: Int) : View(context) {
        private val paint = Paint(Paint.ANTI_ALIAS_FLAG)
        private val bounds = RectF(7.5f, 7.5f, 62.5f, 62.5f)
        override fun onDraw(canvas: Canvas) {
            super.onDraw(canvas)
            val scale = minOf(width, height) / 70f
            canvas.save(); canvas.translate((width - scale * 70) / 2, (height - scale * 70) / 2); canvas.scale(scale, scale)
            paint.color = Color.BLACK; paint.style = Paint.Style.FILL
            when (kind) {
                1 -> { paint.style = Paint.Style.STROKE; paint.strokeWidth = 4.5f; paint.strokeCap = Paint.Cap.ROUND
                    canvas.drawArc(bounds, -102f, 24f, false, paint) }
                2 -> canvas.drawCircle(35f, 7.5f, 2.5f, paint)
                else -> {
                    paint.color = Color.WHITE; canvas.drawCircle(35f, 35f, 33.5f, paint)
                    paint.style = Paint.Style.STROKE; paint.strokeWidth = .5f; paint.color = 0xFFD0D0D0.toInt()
                    if (mainOrb) { canvas.drawCircle(35f, 35f, 31.75f, paint); canvas.drawCircle(35f, 35f, 23.25f, paint) }

                    paint.style = Paint.Style.FILL; paint.color = if (this@OverlayOrbIconView.isEnabled) 0xFF303030.toInt() else 0xFF999999.toInt()
                    val size = if (mainOrb) 18f else 42f
                    canvas.save(); canvas.translate(35f-size/2,35f-size/2); canvas.scale(size/16,size/16)
                    canvas.drawPath(OverlayPixelGlyphs.paths[icon] ?: OverlayPixelGlyphs.paths.getValue("search"),paint);canvas.restore()
                    if (notice) { paint.color=Color.WHITE;canvas.drawCircle(62f,8f,4f,paint);paint.color=Color.BLACK;canvas.drawCircle(62f,8f,2.5f,paint) }
                }
            }
            canvas.restore()
        }
    }
}
