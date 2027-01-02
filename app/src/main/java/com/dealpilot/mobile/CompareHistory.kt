package com.dealpilot.mobile

import android.content.Context
import android.content.Intent
import android.widget.Toast
import java.io.File
import org.json.JSONArray
import org.json.JSONObject

/** Private local summaries, one current slot, and a durable, task-specific stop request. */
internal object CompareHistory {
    private fun prefs(c:Context) = c.getSharedPreferences("dp_compare_history",Context.MODE_PRIVATE)
    fun version(c:Context) = prefs(c).getLong("version",0L)
    private fun edit(c:Context) = prefs(c).edit().putLong("version",version(c)+1)
    private fun read(c:Context,key:String) = prefs(c).getString(key,null)?.let {
        runCatching { JSONObject(it) }.getOrNull()
    }
    fun current(c:Context) = read(c,"current")
    fun previouslyAdded(c:Context,run:CompareRun):Boolean =
        prefs(c).all.asSequence().filter { it.key.startsWith("row_") }
            .mapNotNull { (_,value) -> (value as? String)?.let { runCatching { JSONObject(it) }.getOrNull() } }
            .any { run.priorAddition(it) }
    fun stopRequest(c:Context) = read(c,"stop")
    fun alignStop(c:Context,id:String,revision:Int) {
        val stop=stopRequest(c) ?: return
        if (stop.optString("task")==id && stop.optInt("revision")!=revision)
            edit(c).putString("stop",stop.put("revision",revision).toString()).apply()
    }
    fun acknowledge(c:Context,id:String) {
        if (stopRequest(c)?.optString("task")==id) edit(c).remove("stop").apply()
    }
    fun save(c:Context,r:CompareRun) {
        if (!r.accepted) return
        val state=when {
            r.interrupted -> "interrupted"
            r.pause.isNotEmpty() -> "paused"
            else -> "running"
        }
        edit(c).putString("current",r.record(state,r.pause).toString()).apply()
    }
    fun finish(c:Context,row:JSONObject,stop:JSONObject?) {
        val id=row.getString("id")
        val e=edit(c).putString("row_$id",row.toString())
        if (current(c)?.optString("id")==id) e.remove("current")
        if (stop!=null) e.putString("stop",stop.toString())
        e.apply()
    }
    fun applyReview(c:Context,run:CompareRun,reply:JSONObject):Boolean {
        val key="row_"+run.id
        val row=read(c,key) ?: return false
        if (row.optInt("revision")!=run.revision || row.optString("status")!="done" ||
            !run.acceptReview(reply)) return false
        val updated=run.record("done",row.optString("reason"))
        for (field in listOf("summary","detail","exact","calls"))
            row.put(field,updated.get(field))
        edit(c).putString(key,row.toString()).apply()
        return true
    }

    fun route(c:Context,id:String?=null) {
        edit(c).putString("route",if (id!=null && prefs(c).contains("row_$id")) "result:$id" else "records").apply()
        c.startActivity(Intent(c,MainActivity::class.java).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK or
            Intent.FLAG_ACTIVITY_CLEAR_TOP or Intent.FLAG_ACTIVITY_SINGLE_TOP))
    }
    private fun visible(row:JSONObject):JSONObject {
        row.put("savingCents",row.verifiedSaving())
        for (key in listOf("instance","seq","rowStamp","revision")) row.remove(key)
        return row
    }
    fun attach(c:Context,payload:JSONObject) {
        val p=prefs(c)
        val rows=p.all.keys.filter { it.startsWith("row_") }.mapNotNull { read(c,it) }
            .sortedByDescending { it.optLong("updated") }.map(::visible)
        payload.put("compareRecords",JSONArray(rows))
        current(c)?.let { row ->
            if (row.optString("status")=="running" && PhoneAccessibilityService.instance?.comparison==null)
                row.put("status","interrupted").put("reason","屏幕辅助已断开，请恢复后继续或结束此单")
            payload.put("compareCurrent",visible(row))
        }
        p.getString("route",null)?.let {
            payload.put("compareRoute",it)
            p.edit().remove("route").apply()
        }
    }

    fun command(c:Context,action:String,id:String) {
        if (!comparisonId.matches(id)) return
        fun notice(text:String) = Toast.makeText(c,text,Toast.LENGTH_SHORT).show()
        val controller=PhoneAccessibilityService.instance?.comparison
        if (action in setOf("pause","stop","resume")) {
            val live=current(c)?.takeIf { it.optString("id")==id } ?: return
            if (controller?.control(action,id)==true) return
            if (action=="stop" && controller==null) {
                val stop=JSONObject().put("protocol",2).put("task",id).put("action","stop")
                    .put("revision",live.optInt("revision")+1).put("instance",live.optString("instance"))
                finish(c,live.put("status","stopped").put("reason","已结束，连接后同步")
                    .put("updated",System.currentTimeMillis()),stop)
            } else notice("请先恢复屏幕辅助和服务连接")
            return
        }
        val key="row_$id"
        val row=read(c,key)?.takeIf { it.optString("id")==id } ?: return
        when (action) {
            "archive","unarchive" -> edit(c).putString(key,row.put("archived",action=="archive").toString()).apply()
            "delete" -> {
                controller?.forget(id)
                edit(c).remove(key).apply()
            }
            "source","target","repeat" -> {
                if (current(c)!=null) { notice("请先继续或结束当前比价"); return }
                if (action=="repeat" && row.optBoolean("legacy")) return
                val platform=row.optString(if (action=="target") "target" else "source")
                if (storeOf(platform)==null) { notice("旧记录没有保存平台"); return }
                if (controller==null) notice("请先开启屏幕辅助和悬浮球")
                else controller.openPlatform(platform,if (action=="repeat") row else null)
            }
        }
    }

    /** Run once on the service I/O dispatcher. Raw traces stay untouched. */
    @Synchronized fun migrate(c:Context) {
        val p=prefs(c)
        if (p.getBoolean("migrated",false)) return
        val dir=File(c.filesDir,"compare-runs")
        val e=p.edit()
        val last=c.getSharedPreferences("dp_compare_read",Context.MODE_PRIVATE).getString("last","").orEmpty()
        val prefix=Regex("""任务 ([0-9a-f]{10})$""").find(last)?.groupValues?.get(1)
        for (file in dir.listFiles().orEmpty()) {
            val id=file.nameWithoutExtension
            if (!comparisonId.matches(id) || file.extension!="jsonl" || file.length()>2_000_000 ||
                p.contains("row_$id") || current(c)?.optString("id")==id) continue
            val row=runCatching { file.useLines { legacyComparison(id,it) } }.getOrNull() ?: continue
            if (prefix!=null && id.startsWith(prefix) && !last.contains("已有任务"))
                row.put("detail","旧版记录\n"+last.take(800))
            e.putString("row_$id",row.toString())
        }
        e.putBoolean("migrated",true).putLong("version",version(c)+1).apply()
    }
}
