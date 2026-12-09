package com.dealpilot.mobile

import android.content.Context
import android.content.ContextWrapper
import android.content.SharedPreferences
import android.security.keystore.KeyGenParameterSpec
import android.security.keystore.KeyProperties
import android.util.Base64
import java.security.KeyStore
import javax.crypto.Cipher
import javax.crypto.KeyGenerator
import androidx.test.platform.app.InstrumentationRegistry
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Assume.assumeTrue
import org.junit.Test
import java.io.File
import java.util.UUID

class HybridModelDeviceTest {
    private fun withIsolatedVault(block: (Context, VaultKeyAliases) -> Unit) {
        val base = InstrumentationRegistry.getInstrumentation().targetContext
        val prefix = "vault-test-${UUID.randomUUID()}-"
        val names = mutableSetOf<String>()
        val isolated = object : ContextWrapper(base) {
            override fun getSharedPreferences(name: String, mode: Int): SharedPreferences {
                names += prefix + name
                return base.getSharedPreferences(prefix + name, mode)
            }
        }
        val aliases = VaultKeyAliases(prefix + "doubao", prefix + "legacy")
        try { block(isolated, aliases) }
        finally {
            names.forEach { base.deleteSharedPreferences(it) }
            KeyStore.getInstance("AndroidKeyStore").apply { load(null) }.let { store ->
                listOf(aliases.current, aliases.legacy).forEach { store.deleteEntry(it) }
            }
        }
    }

    private fun seedLegacy(context: Context, aliases: VaultKeyAliases, keyText: String): String {
        val key = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore").run {
            init(KeyGenParameterSpec.Builder(aliases.legacy, KeyProperties.PURPOSE_ENCRYPT or KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM).setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE).build())
            generateKey()
        }
        val cipher = Cipher.getInstance("AES/GCM/NoPadding").apply { init(Cipher.ENCRYPT_MODE, key) }
        val secret = Base64.encodeToString(cipher.iv + cipher.doFinal(keyText.toByteArray()), Base64.NO_WRAP)
        assertTrue(context.getSharedPreferences(ModelConfigMigration.LEGACY_STORE, Context.MODE_PRIVATE).edit()
            .putString("endpoint", ModelProvider.DOUBAO.defaultEndpoint).putString("model", "doubao-fixture-model")
            .putString("secret", secret).commit())
        return secret
    }

    @Test fun upgradeReencryptsTheExistingKeyUnderDoubaoAndKeepsItAfterReopening() = withIsolatedVault { context, aliases ->
        val oldCiphertext = seedLegacy(context, aliases, "fixture-business-key")
        val business = SecretVault(context, aliases)
        assertTrue(business.publicInfo().getBoolean("configured"))
        assertEquals("fixture-business-key", business.load().apiKey)
        assertEquals("doubao-fixture-model", business.load().model)
        val current = context.getSharedPreferences(ModelConfigMigration.STORE, Context.MODE_PRIVATE)
        assertNotEquals(oldCiphertext, current.getString("secret", null))
        assertFalse(current.all.toString().contains("fixture-business-key"))
        assertFalse(business.publicInfo().toString().contains("fixture-business-key"))
        val reopened = SecretVault(context, aliases)
        assertEquals("fixture-business-key", reopened.load().apiKey)
        assertEquals(oldCiphertext, context.getSharedPreferences(ModelConfigMigration.LEGACY_STORE, Context.MODE_PRIVATE).getString("secret", null))
    }

    @Test fun savedDoubaoConfigurationWinsOverLegacyAndAnExplicitlyClearedKeyStaysEmpty() = withIsolatedVault { context, aliases ->
        seedLegacy(context, aliases, "fixture-old-key")
        val business = SecretVault(context, aliases)
        val config = ModelConfig(ModelProvider.DOUBAO.defaultEndpoint, ModelProvider.DOUBAO.defaultModel, "fixture-new-key")
        business.save(config)
        assertEquals("fixture-new-key", business.load().apiKey)
        business.save(config.copy(apiKey = ""), allowEmptyKey = true)
        assertEquals("", SecretVault(context, aliases).load().apiKey)
        assertFalse(business.publicInfo().getBoolean("configured"))
    }

    @Test fun aDamagedLegacyCiphertextDoesNotSaveAnEmptyKeyAndMigrationRetries() = withIsolatedVault { context, aliases ->
        val original = seedLegacy(context, aliases, "fixture-retry-key")
        val old = context.getSharedPreferences(ModelConfigMigration.LEGACY_STORE, Context.MODE_PRIVATE)
        assertTrue(old.edit().putString("secret", "invalid").commit())
        val business = SecretVault(context, aliases)
        assertFalse(business.publicInfo().getBoolean("configured"))
        assertTrue(context.getSharedPreferences(ModelConfigMigration.STORE, Context.MODE_PRIVATE).all.isEmpty())
        assertTrue(old.edit().putString("secret", original).commit())
        assertTrue(business.publicInfo().getBoolean("configured"))
        assertEquals("fixture-retry-key", business.load().apiKey)
    }

    @Test fun actualDoubaoWebSourcesAreStructuredByTheSameSavedConfiguration() {
        assumeTrue(InstrumentationRegistry.getArguments().getString("liveHybrid") == "true")
        val context = InstrumentationRegistry.getInstrumentation().targetContext
        val bridge = NativeBridge(context, SecretVault(context))
        val input = JSONObject().put("task_id", "hybrid-read-only-check").put("request_id", UUID.randomUUID().toString())
            .put("response_mode", "collect").put("web_search", true).put("images", JSONArray()).put("request_budget_ms", 45000)
            .put("instructions", "实际调用 web_search 检索火山方舟官方联网内容插件文档，简要记录主题和真实网页引用。")
            .put("input", JSONObject().put("purpose", "hybrid_read_only_check"))
        val collected = JSONObject(bridge.request("model", input.toString()))
        assertTrue(collected.optString("message"), collected.optBoolean("ok"))
        assertEquals("doubao", collected.getString("provider"))
        val research = collected.getJSONObject("research_response")
        val sources = DoubaoRequests.searchSources(research)
        assertTrue(sources.length() > 0)
        val urls = JSONArray()
        for (i in 0 until sources.length()) urls.put(sources.getJSONObject(i).getString("url"))
        input.put("response_mode", "structure").put("web_search", false)
            .put("instructions", "根据已采集的官方资料简要归纳文档主题，引用实际来源，不补充未经核实的事实。")
            .put("schema", JSONObject().put("type", "object").put("additionalProperties", false)
                .put("required", JSONArray(listOf("summary", "evidence_refs")))
                .put("properties", JSONObject().put("summary", JSONObject().put("type", "string"))
                    .put("evidence_refs", JSONObject().put("type", "array").put("minItems", 1)
                        .put("items", JSONObject().put("type", "string").put("enum", urls)))))
        input.getJSONObject("input").put("collected_observation", DoubaoRequests.result(research).getString("content")).put("verified_search_sources", sources)
        val structured = JSONObject(bridge.request("model", input.toString()))
        assertTrue(structured.optString("message"), structured.optBoolean("ok"))
        assertEquals("doubao", structured.getString("provider"))
        val answer = JSONObject(structured.getString("content"))
        assertEquals(setOf("summary", "evidence_refs"), answer.keys().asSequence().toSet())
        val refs = answer.getJSONArray("evidence_refs")
        assertTrue(refs.length() > 0)
        val allowed = (0 until urls.length()).map { urls.getString(it) }.toSet()
        for (i in 0 until refs.length()) assertTrue(refs.getString(i) in allowed)
        File(context.filesDir, "hybrid-model-check.json").writeText(JSONObject().put("ok", true)
            .put("search_provider", collected.getString("provider")).put("search_model", collected.getString("model"))
            .put("result_provider", structured.getString("provider")).put("result_model", structured.getString("model"))
            .put("source_count", sources.length()).put("output_mode", "json_schema").put("strict", true)
            .put("collection_timings", collected.getJSONObject("timings")).put("result_timings", structured.getJSONObject("timings")).toString())
    }
}
