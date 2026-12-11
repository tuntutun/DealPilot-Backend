package com.dealpilot.mobile

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import org.json.JSONObject
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

/** The server address and this phone's device token; the token is encrypted with the Android Keystore. */
class SecretVault(context: Context) {
    private val preferences = context.getSharedPreferences("server", Context.MODE_PRIVATE)
    private val alias = "dealpilot.mobile.server.v1"
    // Status polling asks for public info every second; avoid a Keystore
    // decryption each time. Cleared whenever the configuration is saved.
    @Volatile private var cachedInfo: JSONObject? = null
    @Volatile private var cachedConfig: ServerConfig? = null

    init {
        // Model keys are only on the server now. Remove the ones earlier versions stored here.
        for (name in listOf("qwen", "qwen_search")) context.getSharedPreferences(name, Context.MODE_PRIVATE).edit().clear().commit()
        runCatching {
            val store = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
            for (old in listOf("dealpilot.mobile.qwen.v1", "dealpilot.mobile.qwen.search.v1"))
                if (store.containsAlias(old)) store.deleteEntry(old)
        }
    }

    @Synchronized private fun key(): SecretKey {
        val store = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        return store.getKey(alias, null) as? SecretKey ?: KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore").run {
            init(KeyGenParameterSpec.Builder(alias, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM).setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).build())
            generateKey()
        }
    }

    fun load(): ServerConfig = cachedConfig ?: run {
        val token = preferences.getString("token", null)?.let { encoded -> runCatching {
            val bytes = Base64.decode(encoded, Base64.NO_WRAP)
            Cipher.getInstance("AES/GCM/NoPadding").run {
                init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(128, bytes.copyOfRange(0, 12)))
                String(doFinal(bytes.copyOfRange(12, bytes.size)), Charsets.UTF_8)
            }
        }.getOrDefault("") }.orEmpty()
        ServerConfig(preferences.getString("url", null) ?: ServerConfig.DEFAULT_URL, token).also { cachedConfig = it }
    }

    @Synchronized fun save(config: ServerConfig) {
        config.validate()
        val cipher = Cipher.getInstance("AES/GCM/NoPadding").apply { init(Cipher.ENCRYPT_MODE, key()) }
        val token = Base64.encodeToString(cipher.iv + cipher.doFinal(config.token.trim().toByteArray()), Base64.NO_WRAP)
        check(preferences.edit().putString("url", config.base()).putString("token", token).commit())
        cachedConfig = null
        cachedInfo = null
    }

    fun publicInfo(): JSONObject {
        val info = cachedInfo ?: load().let { config ->
            JSONObject().put("server", config.base()).put("configured", runCatching { config.validate() }.isSuccess)
        }.also { cachedInfo = it }
        return JSONObject(info.toString())
    }
}
