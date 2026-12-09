package com.dealpilot.mobile

import org.junit.Assert.*
import org.junit.Test

class ModelConfigMigrationTest {
    private val legacy = ModelConfigMigration.Snapshot(ModelProvider.DOUBAO.defaultEndpoint,
        "doubao-fixture-model", "encrypted-fixture")

    @Test fun migratesExistingDoubaoKeyAndModelWithoutChangingTheSource() {
        var saved: ModelConfig? = null
        assertTrue(ModelConfigMigration.migrate(false, { legacy }, { assertEquals("encrypted-fixture", it); "fixture-key" }, { saved = it }))
        assertEquals(ModelConfig(legacy.endpoint!!, legacy.model!!, "fixture-key"), saved)
        assertEquals("encrypted-fixture", legacy.secret)
    }

    @Test fun currentConfigurationAlwaysWinsAndMigrationIsIdempotent() {
        var current: ModelConfig? = null
        repeat(2) {
            ModelConfigMigration.migrate(current != null, { legacy }, { "fixture-key" }, {
                assertNull(current); current = it
            })
        }
        assertFalse(ModelConfigMigration.migrate(true, { error("Must not read legacy") }, { error("Must not decrypt") }, { error("Must not overwrite") }))
    }

    @Test fun otherProviderEndpointNeverDecryptsOrMigratesItsKey() {
        val foreign = legacy.copy(endpoint = "https://dashscope.aliyuncs.com/compatible-mode/v1")
        assertFalse(ModelConfigMigration.migrate(false, { foreign }, { error("Foreign credential") }, { error("Foreign config") }))
    }

    @Test fun missingLegacyStoreDoesNotCreateAConfiguration() {
        assertFalse(ModelConfigMigration.migrate(false, { ModelConfigMigration.Snapshot(null, null, null) },
            { error("No secret") }, { error("No configuration") }))
    }

    @Test fun keylessLegacyConfigurationStaysUnconfigured() {
        var saved: ModelConfig? = null
        ModelConfigMigration.migrate(false, { legacy.copy(secret = null) }, { error("No secret") }, { saved = it })
        assertEquals("", saved!!.apiKey)
        assertTrue(runCatching { saved!!.validate() }.isFailure)
    }

    @Test fun unreadableKeyDoesNotCommitAnEmptyReplacementAndCanRetry() {
        var writes = 0
        assertTrue(runCatching {
            ModelConfigMigration.migrate(false, { legacy }, { error("Keystore temporarily unavailable") }, { writes++ })
        }.isFailure)
        assertEquals(0, writes)
        assertTrue(ModelConfigMigration.migrate(false, { legacy }, { "fixture-key" }, { writes++ }))
        assertEquals(1, writes)
    }

    @Test fun failedWriteDoesNotConsumeTheLegacyCredential() {
        assertTrue(runCatching {
            ModelConfigMigration.migrate(false, { legacy }, { "fixture-key" }, { error("Storage unavailable") })
        }.isFailure)
        assertEquals("encrypted-fixture", legacy.secret)
        var saved: ModelConfig? = null
        assertTrue(ModelConfigMigration.migrate(false, { legacy }, { "fixture-key" }, { saved = it }))
        assertEquals("fixture-key", saved!!.apiKey)
    }

    @Test fun malformedLegacyConfigDoesNotReplaceCurrentDefaults() {
        assertFalse(ModelConfigMigration.migrate(false, { legacy.copy(model = "bad model") },
            { error("Invalid config") }, { error("Invalid config") }))
    }
}
