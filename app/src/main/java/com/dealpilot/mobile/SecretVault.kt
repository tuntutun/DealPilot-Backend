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

internal data class VaultKeyAliases(
    val current: String = ModelConfigMigration.KEY_ALIAS,
    val legacy: String = ModelConfigMigration.LEGACY_KEY_ALIAS
)

class SecretVault internal constructor(private val context: Context, private val aliases: VaultKeyAliases) {
    constructor(context: Context) : this(context, VaultKeyAliases())

    private val preferences = context.getSharedPreferences(ModelConfigMigration.STORE, Context.MODE_PRIVATE)
    private var migrationPending = false
    private var cachedInfo: JSONObject? = null

    companion object {
        // Multiple vault instances may be used by the native settings and bridge.
        private val storageLock = Any()
    }

    private fun key(alias: String, create: Boolean): SecretKey {
        val store = KeyStore.getInstance("AndroidKeyStore").apply { load(null) }
        val existing = store.getKey(alias, null) as? SecretKey
        if (existing != null) return existing
        check(create) { "模型配置的加密密钥暂不可用" }
        return KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore").run {
            init(KeyGenParameterSpec.Builder(alias, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM).setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).build())
            generateKey()
        }
    }

    private fun decrypt(encoded: String, alias: String): String {
        val bytes = Base64.decode(encoded, Base64.NO_WRAP)
        require(bytes.size >= 28) { "模型配置密文不完整" }
        return Cipher.getInstance("AES/GCM/NoPadding").run {
            init(Cipher.DECRYPT_MODE, key(alias, create = false), GCMParameterSpec(128, bytes.copyOfRange(0, 12)))
            String(doFinal(bytes.copyOfRange(12, bytes.size)), Charsets.UTF_8)
        }
    }

    private fun migrateLegacy(): ModelConfig? {
        var recovered: ModelConfig? = null
        migrationPending = false
        try {
            ModelConfigMigration.migrate(
                listOf("endpoint", "model", "secret").any(preferences::contains),
                {
                    val old = context.getSharedPreferences(ModelConfigMigration.LEGACY_STORE, Context.MODE_PRIVATE)
                    ModelConfigMigration.Snapshot(old.getString("endpoint", null), old.getString("model", null), old.getString("secret", null))
                },
                { decrypt(it, aliases.legacy) },
                { config -> recovered = config; save(config, allowEmptyKey = true) }
            )
        } catch (_: Exception) {
            // Keep the old encrypted store for recovery. Retry on the next load;
            // if only re-encryption/write failed, the recovered key still works in memory.
            migrationPending = true
            return recovered
        }
        return null
    }

    fun load(): ModelConfig = synchronized(storageLock) {
        migrateLegacy()?.let { return@synchronized it }
        val secret = preferences.getString("secret", null)?.let { encoded ->
            runCatching { decrypt(encoded, aliases.current) }.getOrElse { migrationPending = true; "" }
        }.orEmpty()
        ModelConfig(preferences.getString("endpoint", null) ?: ModelProvider.DOUBAO.defaultEndpoint,
            preferences.getString("model", null) ?: ModelProvider.DOUBAO.defaultModel, secret)
    }

    fun save(config: ModelConfig, allowEmptyKey: Boolean = false) = synchronized(storageLock) {
        config.validate(requireKey = !allowEmptyKey)
        val edit = preferences.edit().putString("endpoint", config.endpoint.trim().trimEnd('/')).putString("model", config.model.trim())
        if (config.apiKey.isBlank()) edit.remove("secret") else {
            val cipher = Cipher.getInstance("AES/GCM/NoPadding").apply { init(Cipher.ENCRYPT_MODE, key(aliases.current, create = true)) }
            val secret = Base64.encodeToString(cipher.iv + cipher.doFinal(config.apiKey.trim().toByteArray()), Base64.NO_WRAP)
            edit.putString("secret", secret)
        }
        check(edit.commit()) { "模型配置未能保存，请重试" }
        cachedInfo = null
        migrationPending = false
    }

    fun publicInfo(): JSONObject = synchronized(storageLock) {
        val info = cachedInfo ?: load().let { config ->
            JSONObject().put("model", config.model).put("endpoint", config.endpoint).put("provider", config.provider.id)
                .put("configured", runCatching { config.validate() }.isSuccess)
        }.also { if (!migrationPending) cachedInfo = it }
        JSONObject(info.toString())
    }
}
