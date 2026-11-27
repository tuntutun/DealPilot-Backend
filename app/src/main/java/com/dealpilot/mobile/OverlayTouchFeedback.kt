package com.dealpilot.mobile

import android.animation.ValueAnimator
import android.view.MotionEvent
import android.view.View
import android.view.animation.OvershootInterpolator

/** Adds feedback without changing the framework's pressed/click or ScrollView cancellation state. */
internal object OverlayTouchFeedback {
    fun attach(view: View) {
        view.setOnTouchListener { target, event ->
            when (event.actionMasked) {
                MotionEvent.ACTION_DOWN -> animate(target, .94f, 75L)
                MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL -> animate(target, 1f, 180L)
                MotionEvent.ACTION_MOVE -> if (event.x < 0 || event.y < 0 || event.x > target.width || event.y > target.height) animate(target, 1f, 120L)
            }
            // In particular, never clear isPressed before View.onTouchEvent handles ACTION_UP.
            false
        }
    }
    private fun animate(view: View, scale: Float, duration: Long) {
        view.animate().cancel()
        if (ValueAnimator.areAnimatorsEnabled()) view.animate().scaleX(scale).scaleY(scale)
            .setDuration(duration).setInterpolator(OvershootInterpolator(.5f)).start()
        else { view.scaleX = 1f; view.scaleY = 1f }
    }
}
