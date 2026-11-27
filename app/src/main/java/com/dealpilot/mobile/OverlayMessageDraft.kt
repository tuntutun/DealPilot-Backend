package com.dealpilot.mobile

import org.json.JSONObject
import java.util.UUID

/** An uncertain acknowledgement must retry the same submission, including after closing the editor. */
internal class OverlayMessageDraft(
    var text: String = "",
    var requestId: String? = null,
    var submittedText: String = "",
    var sending: Boolean = false
) {
    val retriesSameSubmission: Boolean get() = requestId != null && text.trim() == submittedText
    fun canSubmit(paused: Boolean) = !sending && text.isNotBlank() && (paused || retriesSameSubmission)
    fun begin(paused: Boolean, newId: () -> String = { UUID.randomUUID().toString() }): String? {
        if (!canSubmit(paused)) return null
        if (!retriesSameSubmission) { requestId = newId(); submittedText = text.trim() }
        sending = true
        return requestId
    }
    fun fail(id: String): Boolean {
        if (id != requestId) return false
        sending = false
        return true
    }
    fun accept(id: String): Boolean {
        if (id != requestId) return false
        if (text.trim() == submittedText) text = ""
        requestId = null; submittedText = ""; sending = false
        return true
    }
    fun json() = JSONObject().put("text", text).put("request_id", requestId ?: "").put("submitted_text", submittedText).toString()
    companion object {
        fun restore(raw: String?): OverlayMessageDraft = runCatching {
            val json = JSONObject(raw.orEmpty())
            OverlayMessageDraft(json.optString("text"), json.optString("request_id").takeIf { it.isNotBlank() }, json.optString("submitted_text"))
        }.getOrDefault(OverlayMessageDraft())
    }
}
