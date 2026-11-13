package com.dealpilot.mobile

import android.content.Context
import org.json.JSONObject
import java.io.File
import java.security.MessageDigest

object KernelInstaller {
    fun install(context: Context): File {
        val raw = context.assets.open("manifest.json").use { it.readBytes() }
        val manifest = JSONObject(String(raw, Charsets.UTF_8))
        val id = manifest.getString("kernel_id")
        require(id.matches(Regex("[a-f0-9]{64}")))
        val root = File(context.filesDir, "kernels/$id").apply { mkdirs() }
        val files = manifest.getJSONObject("files")
        for (relative in files.keys()) {
            require(!relative.startsWith('/') && relative.split('/').none { it == ".." })
            val target = File(root, relative)
            val expected = files.getString(relative)
            if (!target.isFile || sha(target.readBytes()) != expected) {
                val bytes = context.assets.open(relative).use { it.readBytes() }
                check(sha(bytes) == expected) { "PC 版本文件校验失败：$relative" }
                target.parentFile!!.mkdirs()
                target.writeBytes(bytes)
            }
        }
        File(root, "manifest.json").writeBytes(raw)
        // Earlier app versions installed their own kernel directories; only this one is used.
        root.parentFile?.listFiles()?.filter { it.isDirectory && it.name != id && it.name.matches(Regex("[a-f0-9]{64}")) }
            ?.forEach { runCatching { it.deleteRecursively() } }
        return root
    }
    private fun sha(bytes: ByteArray) = MessageDigest.getInstance("SHA-256").digest(bytes).joinToString("") { "%02x".format(it) }
}
