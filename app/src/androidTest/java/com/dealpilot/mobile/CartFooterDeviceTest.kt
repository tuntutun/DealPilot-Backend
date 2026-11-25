package com.dealpilot.mobile

import android.graphics.BitmapFactory
import androidx.test.platform.app.InstrumentationRegistry
import com.chaquo.python.Python
import com.chaquo.python.android.AndroidPlatform
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.assertTrue
import org.junit.Test
import java.io.File
import java.security.MessageDigest

/** Offline real-image replay. No screen capture, input dispatch, or model request. */
class CartFooterDeviceTest {
    @Test fun recoversBothActualCartFootersUsingNativeMlKitAndProductionParser() {
        val instrumentation=InstrumentationRegistry.getInstrumentation()
        val context=instrumentation.targetContext
        val assets=instrumentation.context.assets
        val fixtures=JSONObject(assets.open("cart-footer-058/manifest.json").bufferedReader().use { it.readText() })
        val report=JSONObject().put("ok",false).put("engine","android_mlkit_chinese")
            .put("version",BuildConfig.VERSION_NAME).put("backend_commit",BuildConfig.BACKEND_COMMIT)
            .put("offline_replay",true).put("scale",fixtures.getInt("scale"))
            .put("resample",fixtures.getString("resample")).put("cases",JSONArray())
        val destination=File(context.filesDir,"cart-footer-mlkit-058.json")
        fun persist() { destination.writeText(report.toString()) }
        persist()
        // Install only the pinned Python files; do not start the task runtime,
        // server or any retained shopping task to perform an offline OCR test.
        val kernel=KernelInstaller.install(context)
        if(!Python.isStarted())Python.start(AndroidPlatform(context))
        val python=Python.getInstance()
        val path=python.getModule("sys").get("path")!!
        for(name in listOf("DealPilot-Backend","DealPilot-Algorithm"))
            path.callAttr("insert",0,File(kernel,name).absolutePath)
        python.getModule("os").get("environ")!!.callAttr("__setitem__","DEALPILOT_ALGORITHM_DIR",File(kernel,"DealPilot-Algorithm").absolutePath)
        val builtins=python.getModule("builtins")
        val namespace=builtins.callAttr("dict")
        builtins.callAttr("exec",assets.open("cart-footer-058/replay.py").bufferedReader().use { it.readText() },namespace)
        val evaluate=namespace.callAttr("__getitem__","evaluate")
        val bridge=NativeBridge(context,SecretVault(context))
        val cases=fixtures.getJSONArray("cases")
        val failures=mutableListOf<String>()
        for(i in 0 until cases.length()) {
            val fixture=cases.getJSONObject(i)
            val actual=JSONObject()
            val item=JSONObject().put("name",fixture.getString("name")).put("frame_ref",fixture.getString("frame_ref"))
                .put("source_sha256",fixture.getString("source_sha256")).put("ocr",actual).put("ok",false)
            report.getJSONArray("cases").put(item)
            fun read(kind:String) {
                val meta=fixture.getJSONObject("crops").getJSONObject(kind)
                val bytes=assets.open(meta.getString("asset")).use { it.readBytes() }
                val sha=MessageDigest.getInstance("SHA-256").digest(bytes).joinToString("") { "%02x".format(it) }
                check(sha==meta.getString("sha256")) { "Fixture image changed: $kind" }
                val bitmap=BitmapFactory.decodeByteArray(bytes,0,bytes.size) ?: error("Unreadable fixture: $kind")
                try {
                    check(bitmap.width==meta.getInt("width") && bitmap.height==meta.getInt("height")) { "Fixture dimensions changed" }
                    actual.put(kind,JSONObject().put("bounds",meta.getJSONArray("bounds")).put("asset_sha256",sha)
                        .put("width",bitmap.width).put("height",bitmap.height).put("records",bridge.imageText(bitmap)))
                    persist()
                } finally { bitmap.recycle() }
            }
            try {
                read("footer")
                var result=JSONObject(evaluate.call(fixture.toString(),actual.toString()).toString())
                if(result.optBoolean("needs_caption")) {
                    read("caption")
                    result=JSONObject(evaluate.call(fixture.toString(),actual.toString()).toString())
                }
                item.put("result",result)
                val facts=result.getJSONObject("facts")
                val enlarged=result.getJSONObject("enlarged_footer_facts")
                val passed=!facts.isNull("selected_count") && facts.getInt("selected_count")==1 &&
                    !facts.isNull("cart_total_minor") && facts.getInt("cart_total_minor")==1564905 &&
                    !enlarged.isNull("cart_total_minor") && enlarged.getInt("cart_total_minor")==1564905
                item.put("ok",passed)
                if(!passed)failures += fixture.getString("name")+": "+result.toString()
            } catch(error:Exception) {
                item.put("error",error.javaClass.simpleName+": "+error.message)
                failures += fixture.getString("name")+": "+error.javaClass.simpleName+": "+error.message
            } finally { persist() }
        }
        report.put("ok",failures.isEmpty()).put("completed_at_ms",System.currentTimeMillis())
        persist()
        assertTrue("Actual ML Kit replay failed; see files/cart-footer-mlkit-058.json\n"+failures.joinToString("\n"),failures.isEmpty())
    }
}
