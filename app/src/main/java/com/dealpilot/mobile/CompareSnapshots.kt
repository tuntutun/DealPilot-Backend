package com.dealpilot.mobile

import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.util.Base64

/** Debug builds only: when a comparison pauses or stops, keep the pictures behind it next to
 * the run log, files/compare-runs/<task>/<NN>-<reason>/. Nothing here is uploaded.
 *
 * - m<k>-<stage>-<i>.jpg: the exact (already masked) frames of the last model requests,
 *   so a wrong judgement can be seen as the model saw it.
 * - screen.jpg: the phone screen when the pause happened (the expanded ball may cover part of it).
 */
internal class CompareSnapshots(private val root:File, private val enabled:Boolean,
                                private val clock:()->Long={ System.currentTimeMillis() }) {
    private class Sent(val stage:String, val request:String, val at:Long, val crops:List<String>)
    private val recent=ArrayDeque<Sent>()
    private var task=""
    private var dumps=0

    @Synchronized fun sent(task:String, stage:String, request:String, crops:JSONArray?) {
        if (!enabled) return
        reset(task)
        val images=(0 until (crops?.length() ?: 0)).mapNotNull { i ->
            crops?.optString(i)?.takeIf { it.isNotEmpty() && it.length<=MAX_CROP_CHARS }
        }.take(MAX_IMAGES)
        if (images.isEmpty()) return
        recent.addLast(Sent(stage.safeName(),request.takeIf { it.matches(Regex("[0-9A-Za-z_-]{1,64}")) }.orEmpty(),clock(),images))
        while (recent.size>MAX_REQUESTS) recent.removeFirst()
    }

    /** Returns the folder relative to compare-runs, or null when nothing was written. */
    @Synchronized fun dump(task:String, reason:String, note:String, screen:ByteArray?):String? {
        if (!enabled) return null
        reset(task)
        if (dumps>=MAX_DUMPS || recent.isEmpty() && screen==null) return null
        val name="%02d-%s".format(++dumps,reason.safeName().ifEmpty { "pause" })
        val dir=File(File(root,task),name)
        if (!dir.mkdirs()) return null
        val index=JSONArray()
        recent.forEachIndexed { k,sent ->
            val files=JSONArray()
            sent.crops.forEachIndexed { i,crop ->
                val bytes=runCatching { Base64.getMimeDecoder().decode(crop) }.getOrNull() ?: return@forEachIndexed
                val file="m${k+1}-${sent.stage}-${i+1}.jpg"
                File(dir,file).writeBytes(bytes)
                files.put(file)
            }
            index.put(JSONObject().put("stage",sent.stage).put("request",sent.request).put("at",sent.at).put("files",files))
        }
        if (screen!=null) File(dir,"screen.jpg").writeBytes(screen)
        File(dir,"index.json").writeText(JSONObject().put("reason",reason).put("note",note.take(120))
            .put("at",clock()).put("model",index).put("screen",screen!=null).toString())
        return task+"/"+name
    }

    /** Keep the folders of the newest runs only. */
    fun prune(keep:Int=MAX_RUNS) {
        if (!enabled) return
        root.listFiles { f -> f.isDirectory && f.name.matches(Regex("[0-9a-f]{32}")) }.orEmpty()
            .sortedByDescending { it.lastModified() }.drop(keep).forEach { it.deleteRecursively() }
    }

    private fun reset(id:String) {
        if (id==task) return
        task=id
        recent.clear()
        dumps=0
    }

    companion object {
        const val MAX_REQUESTS=4
        const val MAX_IMAGES=6
        const val MAX_DUMPS=12
        const val MAX_RUNS=10
        const val MAX_CROP_CHARS=1_600_000
        private fun String.safeName()=lowercase().replace(Regex("[^a-z0-9_]+"),"_").trim('_').take(32)
    }
}
