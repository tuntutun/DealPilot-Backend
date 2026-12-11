package com.dealpilot.mobile

/** A screenshot is evidence, never a reusable input capability. */
internal class ReadonlyOfferSession {
    data class Capture(val task:String,val ref:String,val handoff:String)
    private var capture:Capture?=null
    private val attempts=mutableMapOf<Pair<String,String>,Int>()
    private val requests=mutableSetOf<String>()
    fun invalidate() { capture=null }
    fun bind(task:String,ref:String,handoff:String):Boolean {
        capture=null
        if(task.isBlank() || !Regex("[a-f0-9]{32}").matches(ref) || !Regex("[a-f0-9]{32}").matches(handoff))return false
        capture=Capture(task,ref,handoff)
        return true
    }
    fun permits(task:String,ref:String,handoff:String,request:String):Boolean = request.isNotBlank() &&
        capture==Capture(task,ref,handoff) && request !in requests && (attempts[task to handoff] ?: 0)<2
    private val scrolls=mutableMapOf<Pair<String,String>,Int>()
    /** Read-only scrolls of an offer popup with no native nodes: own budget of 6 per handoff. */
    fun permitsScroll(task:String,ref:String,handoff:String,request:String):Boolean = request.isNotBlank() &&
        capture==Capture(task,ref,handoff) && request !in requests && (scrolls[task to handoff] ?: 0)<6
    fun consumeScroll(task:String,ref:String,handoff:String,request:String):Boolean {
        if(!permitsScroll(task,ref,handoff,request))return false
        scrolls[task to handoff]=(scrolls[task to handoff] ?: 0)+1
        requests.add(request);capture=null
        return true
    }
    fun consume(task:String,ref:String,handoff:String,request:String):Boolean {
        if(!permits(task,ref,handoff,request))return false
        attempts[task to handoff]=(attempts[task to handoff] ?: 0)+1
        requests.add(request);capture=null
        return true
    }
}
