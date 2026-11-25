package com.dealpilot.mobile

import org.json.JSONArray
import org.json.JSONObject
import kotlin.math.abs
import kotlin.math.ceil

/** A clock is a small labelled structure, never a resource ID or an arbitrary number. */
internal object StructuredCountdown {
    private val label = Regex("倒计时|距.{0,8}结束|还剩|剩余时间|限时")
    private val expiry = Regex("有效期|有效至|截至|截止|开始时间|结束时间|\\d{4}[年./-]")
    private val token = Regex("[0-9:：]+")
    private val clock = Regex("\\d{1,2}:\\d{2}(?::\\d{2})?")
    private data class Box(val l:Int,val t:Int,val r:Int,val b:Int) {
        val height get()=b-t
        fun contains(other:Box)=l<=other.l && t<=other.t && r>=other.r && b>=other.b
    }
    private data class Group(val parent:JSONObject,val labels:List<JSONObject>,val digits:List<JSONObject>,
                             val seconds:Int,val all:Map<String,JSONObject>)
    data class Match(val before:Set<String>,val after:Set<String>,val groups:Int)
    private fun nodes(state:JSONObject):List<JSONObject> = state.optJSONArray("targets")?.let { rows ->
        (0 until rows.length()).mapNotNull(rows::optJSONObject)
    }.orEmpty()
    private fun box(node:JSONObject):Box? {
        val b=node.optJSONObject("bounds")?:return null
        if(listOf("left","top","right","bottom").any { !b.has(it) })return null
        return Box(b.optInt("left"),b.optInt("top"),b.optInt("right"),b.optInt("bottom"))
            .takeIf { it.l>=0 && it.t>=0 && it.r>it.l && it.b>it.t }
    }
    private fun text(node:JSONObject)=node.optString("text").trim()
    private fun isLabel(node:JSONObject)=label.containsMatchIn(text(node)) && !expiry.containsMatchIn(text(node))
    private fun flags(node:JSONObject)=listOf("clickable","editable","selected","checked","enabled","scrollable")
        .map { node.opt(it)?.toString().orEmpty() }
    private fun signature(node:JSONObject)=listOf(node.optString("ref"),node.optString("parentRef"),
        node.optString("resourceId"),node.optString("className"),flags(node))
    private fun childOf(node:JSONObject,parent:JSONObject,all:Map<String,JSONObject>):Boolean {
        var ref=node.optString("parentRef")
        repeat(3) {
            if(ref==parent.optString("ref"))return true
            ref=all[ref]?.optString("parentRef").orEmpty()
        }
        return false
    }
    private fun candidateParents(state:JSONObject):List<JSONObject> {
        val all=nodes(state).associateBy { it.optString("ref") }
        val width=state.optInt("width");val height=state.optInt("height")
        if(width<=0||height<=0)return emptyList()
        val found=linkedMapOf<String,JSONObject>()
        for(anchor in all.values.filter(::isLabel)) {
            val anchorBox=box(anchor)?:continue
            var parent=all[anchor.optString("parentRef")]
            repeat(2) {
                parent?.let { node ->
                    val b=box(node)
                    if(b!=null && b.contains(anchorBox) && b.r-b.l<=width*.8 &&
                        b.height<=height*.045 && b.height<=anchorBox.height*2 && !node.optBoolean("editable") &&
                        !node.optBoolean("selected") && node.isNull("checked"))found.putIfAbsent(node.optString("ref"),node)
                    parent=all[node.optString("parentRef")]
                }
            }
        }
        return found.values.toList()
    }
    private fun groups(state:JSONObject):List<Group> {
        val all=nodes(state).associateBy { it.optString("ref") }
        return candidateParents(state).mapNotNull { parent ->
            val area=box(parent)?:return@mapNotNull null
            val children=all.values.filter { text(it).isNotEmpty() && childOf(it,parent,all) }
            val labels=children.filter(::isLabel)
            val digits=children.filter { token.matches(text(it)) }.sortedBy { box(it)?.l?:-1 }
            if(labels.size!=1 || digits.isEmpty() || digits.size>5 || children.size!=labels.size+digits.size ||
                digits.any { it.optBoolean("clickable") || it.optBoolean("editable") || it.optBoolean("selected") || !it.isNull("checked") })return@mapNotNull null
            val anchor=box(labels.single())?:return@mapNotNull null
            val boxes=digits.map { box(it)?:return@mapNotNull null }
            if(boxes.any { !area.contains(it) || it.l<anchor.r-2 ||
                    minOf(it.b,anchor.b)-maxOf(it.t,anchor.t)<minOf(it.height,anchor.height)*.6 })return@mapNotNull null
            if(boxes.first().l-anchor.r>anchor.height || boxes.zipWithNext().any { (a,b) ->
                    b.l<a.r-2 || b.l-a.r>maxOf(a.height,b.height)*.6 })return@mapNotNull null
            val value=digits.joinToString("") { text(it).replace('：',':') }
            if(!clock.matches(value))return@mapNotNull null
            val parts=value.split(':').map(String::toInt)
            if(parts.last()>59 || parts.size==3 && parts[1]>59)return@mapNotNull null
            val seconds=parts.fold(0) { total,n -> total*60+n }
            Group(parent,labels,digits,seconds,all)
        }.distinctBy { it.digits.map { n -> n.optString("ref") } }
    }
    private fun sameAncestorChain(a:Group,b:Group):Boolean {
        var left=a.all[a.parent.optString("parentRef")]
        var right=b.all[b.parent.optString("parentRef")]
        repeat(4) {
            if(left==null || right==null)return left==null && right==null
            if(signature(left!!)!=signature(right!!) || text(left!!)!=text(right!!) || box(left!!)!=box(right!!))return false
            left=a.all[left!!.optString("parentRef")];right=b.all[right!!.optString("parentRef")]
        }
        return true
    }
    fun match(before:JSONObject,after:JSONObject):Match {
        val empty=Match(emptySet(),emptySet(),0)
        val elapsed=after.optLong("capturedAtMs",-1)-before.optLong("capturedAtMs",-1)
        if(before.optLong("capturedAtMs",-1)<0 || after.optLong("capturedAtMs",-1)<0 || elapsed !in 0..15000)return empty
        if(listOf("packageName","observerEpoch","windowId","width","height").any {
                before.opt(it)?.toString()!=after.opt(it)?.toString() })return empty
        val left=linkedSetOf<String>();val right=linkedSetOf<String>();var count=0
        val next=groups(after)
        for(a in groups(before)) {
            val b=next.singleOrNull { signature(a.parent)==signature(it.parent) }?:continue
            val ap=box(a.parent)!!;val bp=box(b.parent)!!
            val widthSlack=minOf(before.optInt("width")*.02,ap.height*.45)
            if(ap.l!=bp.l || ap.t!=bp.t || ap.b!=bp.b || abs(ap.r-bp.r)>widthSlack ||
                text(a.parent)!=text(b.parent) || !sameAncestorChain(a,b) || a.digits.size!=b.digits.size ||
                a.labels.map { signature(it)+listOf(text(it),box(it)) }!=b.labels.map { signature(it)+listOf(text(it),box(it)) })continue
            val decrement=a.seconds-b.seconds
            if(decrement<0 || decrement>ceil(elapsed/1000.0).toInt()+2)continue
            if(a.digits.zip(b.digits).any { (old,current) ->
                    val x=box(old)!!;val y=box(current)!!
                    signature(old)!=signature(current) || text(old).replace(Regex("\\d+"),"N")!=text(current).replace(Regex("\\d+"),"N") ||
                        x.t!=y.t || x.b!=y.b || abs(x.l-y.l)>widthSlack || abs(x.r-y.r)>widthSlack })continue
            left.addAll(a.digits.map { it.optString("ref") });right.addAll(b.digits.map { it.optString("ref") });count++
        }
        return Match(left,right,count)
    }
    /** Kept small so a rejected clock can be diagnosed without exporting a page tree. */
    fun context(state:JSONObject):JSONArray {
        val all=nodes(state).associateBy { it.optString("ref") }
        return JSONArray(candidateParents(state).take(2).map { parent ->
            val children=all.values.filter { childOf(it,parent,all) }.take(8)
            JSONObject().put("nodes",JSONArray((listOf(parent)+children).map { node ->
                JSONObject().put("ref",node.optString("ref")).put("parent",node.optString("parentRef"))
                    .put("text",text(node).take(64)).put("resource",node.optString("resourceId").take(80))
                    .put("class",node.optString("className").take(64)).put("bounds",node.optJSONObject("bounds"))
            }))
        })
    }
}
