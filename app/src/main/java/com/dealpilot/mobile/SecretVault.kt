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

class SecretVault(context: Context, private val provider: ModelProvider = ModelProvider.DOUBAO) {
    // Keep the deployed Doubao store/alias so updating preserves its key.
    // The old Qwen search store/alias is retained for compatibility but no longer routed.
    private val preferences = context.getSharedPreferences(if (provider == ModelProvider.DOUBAO) "qwen" else "qwen_search", Context.MODE_PRIVATE)
    private val alias = if (provider == ModelProvider.DOUBAO) "dealpilot.mobile.qwen.v1" else "dealpilot.mobile.qwen.search.v1"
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
        val endpoint = preferences.getString("endpoint", null)
        val legacy = provider == ModelProvider.DOUBAO && endpoint != null && !endpoint.startsWith("https://ark.cn-beijing.volces.com/")
        return ModelConfig(if (legacy) provider.defaultEndpoint else endpoint ?: provider.defaultEndpoint,
            if (legacy) provider.defaultModel else preferences.getString("model", null) ?: provider.defaultModel,
            if (legacy) "" else secret, provider)
    }
    fun save(config: ModelConfig, allowEmptyKey: Boolean = false) {
        require(config.provider == provider) { "模型配置不能跨服务保存" }
        config.validate(requireKey = !allowEmptyKey)
        val edit = preferences.edit().putString("endpoint", config.endpoint.trim().trimEnd('/')).putString("model", config.model.trim())
        if (config.apiKey.isBlank()) edit.remove("secret") else {
            val cipher = Cipher.getInstance("AES/GCM/NoPadding").apply { init(Cipher.ENCRYPT_MODE, key()) }
            val secret = Base64.encodeToString(cipher.iv + cipher.doFinal(config.apiKey.trim().toByteArray()), Base64.NO_WRAP)
            edit.putString("secret", secret)
        }
        check(edit.commit())
        cachedInfo = null
    }
    fun publicInfo(): JSONObject {
        val info = cachedInfo ?: load().let { config ->
            JSONObject().put("model", config.model).put("endpoint", config.endpoint).put("provider", provider.id)
                .put("configured", runCatching { config.validate() }.isSuccess)
        }.also { cachedInfo = it }
        return JSONObject(info.toString())
    }
}
