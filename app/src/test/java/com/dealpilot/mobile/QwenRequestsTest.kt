package com.dealpilot.mobile

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class QwenRequestsTest {
    private fun input() = JSONObject().put("instructions", "核对当前商品与本次选择的关系")
        .put("input", JSONObject().put("goal", "查看详情"))
        .put("schema", JSONObject("""{"type":"object","properties":{"footer_bounds":{"type":"array","items":{"type":"integer"}}},"required":["footer_bounds"],"additionalProperties":false}"""))

    @Test fun contractIsOnlyInStrictApiParameter() {
        val input = input()
        val body = QwenRequests.body("qwen3.8-flash", input, JSONArray().put(QwenRequests.text(input)))
        val format = body.getJSONObject("response_format")
        assertEquals("json_schema", format.getString("type"))
        assertTrue(format.getJSONObject("json_schema").getBoolean("strict"))
        assertEquals(input.getJSONObject("schema").toString(), format.getJSONObject("json_schema").getJSONObject("schema").toString())
        val messages = body.getJSONArray("messages").toString()
        for (term in listOf("footer_bounds", "output_schema", "required", "additionalProperties", "json_schema")) {
            assertFalse(term, messages.contains(term))
        }
    }

    @Test fun imageCollectionNeverPretendsToEnforceASchema() {
        val input = input().put("response_mode", "collect").put("images", JSONArray().put("private-image.png"))
        val body = QwenRequests.body("qwen3.8-flash", input, JSONArray().put(QwenRequests.text(input))
            .put(JSONObject().put("type", "image_url").put("image_url", JSONObject().put("url", "data:image/png;base64,fixture"))))
        assertFalse(body.has("response_format"))
        assertFalse(body.getJSONArray("messages").toString().contains("footer_bounds"))
        assertTrue(body.getJSONArray("messages").toString().contains("image_url"))
    }

    @Test fun searchCollectsProviderSourcesWithoutASecondFieldContract() {
        val input = input().put("response_mode", "collect").put("web_search", true)
        val body = QwenRequests.body("qwen3.8-flash", input, JSONArray().put(QwenRequests.text(input)))
        val params = body.getJSONObject("parameters")
        assertTrue(params.getBoolean("enable_search"))
        assertTrue(params.getJSONObject("search_options").getBoolean("enable_source"))
        assertFalse(params.has("response_format"))
        assertFalse(body.getJSONObject("input").toString().contains("footer_bounds"))
    }

    @Test fun strictOutputRejectsImagesAndSearchRatherThanSilentlyDowngrading() {
        for (input in listOf(input().put("images", JSONArray().put("image.png")), input().put("web_search", true))) {
            try {
                QwenRequests.body("qwen3.8-flash", input, JSONArray().put(QwenRequests.text(input)))
                fail("Unsupported strict input accepted")
            } catch (_: IllegalArgumentException) { }
        }
        try {
            QwenRequests.body("qwen3.8-flash", input(), JSONArray().put(JSONObject().put("type", "image_url")))
            fail("Image content bypassed the strict input gate")
        } catch (_: IllegalArgumentException) { }
    }
}
