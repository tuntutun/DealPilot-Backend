package com.dealpilot.mobile

import android.app.Activity
import android.content.Context
import android.content.Intent
import android.graphics.Color
import android.os.Bundle
import android.view.Gravity
import android.widget.TextView
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.withTimeoutOrNull
import java.util.UUID

/** Main-thread only. An activity restored after cancellation, rotation or
 * process death can never restart a shop. It does not receive a shop intent. */
internal class HandoffSlot<T:Any> {
    private var ticket:String?=null
    private var ready:CompletableDeferred<T>?=null

    fun current(id:String?)=id!=null && id==ticket
    fun visible(id:String?,owner:T)=current(id) && ready?.complete(owner)==true

    suspend fun present(timeout:Long,show:(String)->Unit,consume:(T)->Unit) {
        if (ticket!=null) throw CompareHold("正在切换页面，请稍后继续","handoff_busy")
        val id=UUID.randomUUID().toString()
        val gate=CompletableDeferred<T>()
        ticket=id
        ready=gate
        try {
            show(id)
            val owner=withTimeoutOrNull(timeout) { gate.await() }
                ?: throw CompareHold("切换页面超时，未打开京东","handoff_timeout")
            consume(owner)
        } finally {
            ticket=null
            ready=null
            gate.cancel()
        }
    }
}

/** On Xiaomi devices switch from a visible DP activity, rather than asking
 * the accessibility service to start JD while DP is in the background. */
internal class SearchHandoffActivity:Activity() {
    companion object {
        private val slot=HandoffSlot<SearchHandoffActivity>()
        private const val TOKEN="handoff"
        fun needed(site:Store,manufacturer:String)=site==Store.JD &&
            manufacturer.lowercase() in setOf("xiaomi","redmi","poco")

        suspend fun fromForeground(context:Context,launch:(Context)->Unit) {
            slot.present(2500,{ id ->
                val intent=Intent(context,SearchHandoffActivity::class.java)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK).putExtra(TOKEN,id)
                try { context.startActivity(intent) }
                catch (_:RuntimeException) { throw CompareHold("未能显示比价进度，请回到比价界面","handoff_blocked") }
            }) { activity ->
                try {
                    if (!activity.hasWindowFocus() || activity.isFinishing || activity.isDestroyed ||
                        !activity.window.decorView.isShown)
                        throw CompareHold("当前页面已切换，未打开京东","handoff_changed")
                    launch(activity)
                } finally { activity.finish() }
            }
        }
    }

    override fun onCreate(savedInstanceState:Bundle?) {
        super.onCreate(savedInstanceState)
        val id=intent.getStringExtra(TOKEN)
        if (!slot.current(id)) { finish(); return }
        setContentView(TextView(this).apply {
            gravity=Gravity.CENTER
            setTextColor(Color.rgb(25,55,49))
            setBackgroundColor(Color.rgb(246,251,249))
            textSize=18f
            setText(R.string.search_handoff_jd)
        })
        window.decorView.postDelayed({ if (!isFinishing && !isDestroyed) finish() },2600)
    }

    override fun onPause() {
        super.onPause()
        if (!isFinishing) finish()
    }

    override fun onWindowFocusChanged(hasFocus:Boolean) {
        super.onWindowFocusChanged(hasFocus)
        if (!hasFocus) return
        val decor=window.decorView
        decor.postOnAnimation {
            decor.postOnAnimation {
                if (!isFinishing && !isDestroyed && hasWindowFocus() && decor.isShown &&
                    !slot.visible(intent.getStringExtra(TOKEN),this)) finish()
            }
        }
    }
}
