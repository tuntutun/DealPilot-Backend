package com.dealpilot.mobile

/** Old names are read only here; all new configuration uses the Doubao namespace. */
internal object ModelConfigMigration {
    const val STORE = "doubao"
    const val KEY_ALIAS = "dealpilot.mobile.doubao.v1"
    const val LEGACY_STORE = "qwen"
    const val LEGACY_KEY_ALIAS = "dealpilot.mobile.qwen.v1"

    data class Snapshot(val endpoint: String?, val model: String?, val secret: String?)

    fun migrate(hasCurrent: Boolean, readLegacy: () -> Snapshot,
                decrypt: (String) -> String, save: (ModelConfig) -> Unit): Boolean {
        if (hasCurrent) return false
        val old = readLegacy()
        if (old.endpoint == null && old.model == null && old.secret == null) return false
        val config = ModelConfig(old.endpoint ?: ModelProvider.DOUBAO.defaultEndpoint,
            old.model ?: ModelProvider.DOUBAO.defaultModel, "")
        // A key for a retired provider must never be relabelled as a Doubao key.
        if (runCatching { config.validate(requireKey = false) }.isFailure) return false
        val migrated = config.copy(apiKey = old.secret?.let(decrypt).orEmpty())
        migrated.validate(requireKey = false)
        // Errors propagate: the caller can retry, and the original store is untouched.
        save(migrated)
        return true
    }
}
