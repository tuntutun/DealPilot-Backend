package com.dealpilot.mobile

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test
import java.io.File
import java.nio.file.Files
import java.util.Base64

class CompareSnapshotsTest {
    private val task="251e38337f8f40459259da3b135d3295"
    private fun crop(vararg b:Int)=Base64.getEncoder().encodeToString(ByteArray(b.size) { b[it].toByte() })
    private fun root()=Files.createTempDirectory("runs").toFile()

    @Test fun aPauseKeepsTheFramesTheModelSawAndTheScreen() {
        val root=root()
        val shots=CompareSnapshots(root,true) { 7L }
        for (n in 1..5) shots.sent(task,"platform","r$n",JSONArray(listOf(crop(n))))
        shots.sent(task,"rank","R-1",JSONArray(listOf(crop(1,2),crop(3),crop(4))))
        val dir=requireNotNull(shots.dump(task,"jd_verification","京东要求安全验证",byteArrayOf(9)))
        assertEquals("$task/01-jd_verification",dir)
        val folder=File(root,dir)
        // Only the newest requests are kept; the rank frames are byte-for-byte what was sent.
        val names=folder.list()!!.sorted()
        assertEquals(listOf("index.json","m1-platform-1.jpg","m2-platform-1.jpg","m3-platform-1.jpg",
            "m4-rank-1.jpg","m4-rank-2.jpg","m4-rank-3.jpg","screen.jpg"),names)
        assertArrayEquals(byteArrayOf(1,2),File(folder,"m4-rank-1.jpg").readBytes())
        val index=JSONObject(File(folder,"index.json").readText())
        assertEquals("R-1",index.getJSONArray("model").getJSONObject(3).getString("request"))
        assertTrue(index.getBoolean("screen"))
    }

    @Test fun reasonsAreSafeFileNamesAndEachRunIsCapped() {
        val root=root()
        val shots=CompareSnapshots(root,true)
        shots.sent(task,"rank","x",JSONArray(listOf(crop(1))))
        assertEquals("$task/01-error_illegalstate",shots.dump(task,"error_IllegalState","",null))
        assertEquals("$task/02-a_b",shots.dump(task,"../a b",  "",null))
        repeat(20) { shots.dump(task,"pause","",null) }
        assertEquals(CompareSnapshots.MAX_DUMPS,File(root,task).list()!!.size)
        // A new run starts with no frames of the old one.
        val other="0".repeat(32)
        assertNull(shots.dump(other,"pause","",null))
        assertNotNull(shots.dump(other,"pause","",byteArrayOf(1)))
        assertFalse(File(File(root,other),"01-pause").list()!!.any { it.startsWith("m") })
    }

    @Test fun releaseBuildsWriteNothingAndOldRunsArePruned() {
        val root=root()
        val off=CompareSnapshots(root,false)
        off.sent(task,"rank","x",JSONArray(listOf(crop(1))))
        assertNull(off.dump(task,"pause","",byteArrayOf(1)))
        assertEquals(0,root.list()!!.size)
        val shots=CompareSnapshots(root,true)
        val ids=(0 until 12).map { "%032x".format(it) }
        ids.forEachIndexed { i,id ->
            shots.dump(id,"pause","",byteArrayOf(1))
            File(root,id).setLastModified(1_000_000L+i*1000)
        }
        File(root,task+".jsonl").writeText("{}")
        shots.prune(10)
        assertEquals(ids.drop(2).toSet(),root.listFiles()!!.filter { it.isDirectory }.map { it.name }.toSet())
        assertTrue(File(root,task+".jsonl").exists())
    }

    @Test fun replayRecordingKeepsTreeTextAndAnswerPerTurn() {
        val root=root()
        val shots=CompareSnapshots(root,true) { 9L }
        val state=JSONObject().put("packageName","com.jingdong.app.mall").put("windowId",1048)
        val seen=ReplaySeen(31,state,listOf(Cell("【可沸水清洁】无线饮水机MAX2",Box(80,680,700,740),selected=true)))
        assertTrue(shots.record(task,"sku_view",JSONObject().put("atBottom",false),JSONObject().put("action","READY"),seen))
        val file=File(File(root,task),"trace").listFiles()!!.single()
        assertEquals("001-sku_view.json.gz",file.name)
        val data=JSONObject(java.util.zip.GZIPInputStream(file.inputStream()).bufferedReader().readText())
        assertEquals("READY",data.getJSONObject("answer").getString("action"))
        assertEquals(1048,data.getJSONObject("state").getInt("windowId"))
        val cell=data.getJSONArray("cells").getJSONObject(0)
        assertTrue(cell.getBoolean("selected"))
        assertEquals(listOf(80,680,700,740),(0 until 4).map { cell.getJSONArray("bounds").getInt(it) })
        repeat(CompareSnapshots.MAX_TRACE+5) { shots.record(task,"panel",null,null,null) }
        assertEquals(CompareSnapshots.MAX_TRACE,File(File(root,task),"trace").list()!!.size)
        assertFalse(CompareSnapshots(root(),false).record(task,"panel",null,null,seen))
    }
}
