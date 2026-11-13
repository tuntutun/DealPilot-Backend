package com.dealpilot.mobile

import android.content.Context
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import org.json.JSONObject
import java.net.URI
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import javax.crypto.SecretKey
import javax.crypto.spec.GCMParameterSpec

data class ModelConfig(val endpoint: String, val model: String, val apiKey: String) {
    fun validate() {
        val uri = URI(endpoint)
        require(uri.scheme == "https" && !uri.host.isNullOrBlank() && uri.userInfo == null && uri.query == null && uri.fragment == null) { "API 地址需为完整 HTTPS 地址" }
        require(uri.host == "dashscope.aliyuncs.com" || uri.host == "dashscope-intl.aliyuncs.com" || uri.host.endsWith(".maas.aliyuncs.com")) { "请填写阿里云百炼的千问 API 地址" }
        require(model.matches(Regex("[A-Za-z0-9._:/+-]{1,120}"))) { "请填写模型名称" }
        require(apiKey.trim().length >= 8) { "请填写千问 API Key" }
    }
}

class SecretVault(context: Context) {
    private val preferences = context.getSharedPreferences("qwen", Context.MODE_PRIVATE)
    private val alias = "dealpilot.mobile.qwen.v1"
    // Status polling asks for public info every second; avoid a Keystore
    // decryption each time. Cleared whenever the configuration is saved.
    @Volatile private var cachedInfo: JSONObject? = null
    @Synchronized private fun key(): SecretKey {
        val store = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        return store.getKey(alias, null) as? SecretKey ?: KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore").run {
            init(KeyGenParameterSpec.Builder(alias, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM).setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).build())
            generateKey()
        }
    }
    fun load(): ModelConfig {
        val secret = preferences.getString("secret", null)?.let { encoded -> runCatching {
            val bytes = Base64.decode(encoded, Base64.NO_WRAP)
            Cipher.getInstance("AES/GCM/NoPadding").run {
                init(Cipher.DECRYPT_MODE, key(), GCMParameterSpec(128, bytes.copyOfRange(0, 12)))
                String(doFinal(bytes.copyOfRange(12, bytes.size)), Charsets.UTF_8)
            }
        }.getOrDefault("") }.orEmpty()
        return ModelConfig(preferences.getString("endpoint", null) ?: "https://dashscope.aliyuncs.com/compatible-mode/v1",
            preferences.getString("model", null) ?: "qwen3.8-flash", secret)
    }
    fun save(config: ModelConfig) {
        config.validate()
        val cipher = Cipher.getInstance("AES/GCM/NoPadding").apply { init(Cipher.ENCRYPT_MODE, key()) }
        val secret = Base64.encodeToString(cipher.iv + cipher.doFinal(config.apiKey.trim().toByteArray()), Base64.NO_WRAP)
        check(preferences.edit().putString("endpoint", config.endpoint.trim().trimEnd('/')).putString("model", config.model.trim()).putString("secret", secret).commit())
        cachedInfo = null
    }
    fun publicInfo(): JSONObject {
        val info = cachedInfo ?: load().let { config ->
            JSONObject().put("model", config.model).put("endpoint", config.endpoint)
                .put("configured", runCatching { config.validate() }.isSuccess)
        }.also { cachedInfo = it }
        return JSONObject(info.toString())
    }
}
