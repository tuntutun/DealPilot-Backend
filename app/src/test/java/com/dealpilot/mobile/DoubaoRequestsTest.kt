package com.dealpilot.mobile

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class DoubaoRequestsTest {
    @Test fun guidedRulesStayInJsonInputAndNeverEnterTheSystemPrompt() {
        val request = input()
        request.getJSONObject("input").put("runtime_contract", JSONObject().put("retry",JSONObject().put("max_attempts",3)))
        for (mode in listOf("collect", "structure")) {
            request.put("response_mode", mode)
            val body = DoubaoRequests.body("model",request,JSONArray().put(DoubaoRequests.text(request)))
            assertEquals(request.getString("instructions"), body.getString("instructions"))
            assertTrue(body.getJSONArray("input").toString().contains("max_attempts"))
            assertFalse(body.getString("instructions").contains("max_attempts"))
        }
    }
    private fun input() = JSONObject().put("instructions", "核对当前商品与本次选择的关系")
        .put("input", JSONObject().put("goal", "查看详情"))
        .put("schema", JSONObject("""{"type":"object","properties":{"footer_bounds":{"type":"array","items":{"type":"integer"}}},"required":["footer_bounds"],"additionalProperties":false}"""))

    @Test fun contractIsOnlyInStrictApiParameter() {
        val input = input()
        val body = DoubaoRequests.body("doubao-seed-2-1-lite-260915", input, JSONArray().put(DoubaoRequests.text(input)))
        val format = body.getJSONObject("text").getJSONObject("format")
        assertEquals("json_schema", format.getString("type"))
        assertTrue(format.getBoolean("strict"))
        assertEquals(input.getJSONObject("schema").toString(), format.getJSONObject("schema").toString())
        val messages = (body.getString("instructions") + body.getJSONArray("input").toString())
        for (term in listOf("footer_bounds", "output_schema", "required", "additionalProperties", "json_schema")) {
            assertFalse(term, messages.contains(term))
        }
    }

    @Test fun imageCollectionNeverPretendsToEnforceASchema() {
        val input = input().put("response_mode", "collect").put("images", JSONArray().put("private-image.png"))
        val body = DoubaoRequests.body("doubao-seed-2-1-lite-260915", input, JSONArray().put(DoubaoRequests.text(input))
            .put(JSONObject().put("type", "image_url").put("image_url", JSONObject().put("url", "data:image/png;base64,fixture"))))
        assertFalse(body.has("text"))
        assertFalse((body.getString("instructions") + body.getJSONArray("input").toString()).contains("footer_bounds"))
        assertTrue((body.getString("instructions") + body.getJSONArray("input").toString()).contains("input_image"))
    }

    @Test fun searchNeverReachesDoubaoEvenInCollectionMode() {
        val input = input().put("response_mode", "collect").put("web_search", true)
        try {
            DoubaoRequests.body("doubao-seed-2-1-lite-260915", input, JSONArray().put(DoubaoRequests.text(input)))
            fail("Search was accepted by the business provider")
        } catch (error: IllegalArgumentException) { assertTrue(error.message.orEmpty().contains("千问")) }
    }

    @Test fun responsesEndpointIsNotDuplicated() {
        assertEquals("https://ark.cn-beijing.volces.com/api/v3/responses",
            DoubaoRequests.endpoint("https://ark.cn-beijing.volces.com/api/v3/responses/"))
    }

    @Test fun responseRejectsIncompleteOutput() {
        try { DoubaoRequests.result(JSONObject().put("status", "incomplete"), false); fail("Incomplete output accepted") }
        catch (_: IllegalArgumentException) { }
    }

    @Test fun strictOutputRejectsImagesAndSearchRatherThanSilentlyDowngrading() {
        for (input in listOf(input().put("images", JSONArray().put("image.png")), input().put("web_search", true))) {
            try {
                DoubaoRequests.body("doubao-seed-2-1-lite-260915", input, JSONArray().put(DoubaoRequests.text(input)))
                fail("Unsupported strict input accepted")
            } catch (_: IllegalArgumentException) { }
        }
        try {
            DoubaoRequests.body("doubao-seed-2-1-lite-260915", input(), JSONArray().put(JSONObject().put("type", "image_url")))
            fail("Image content bypassed the strict input gate")
        } catch (_: IllegalArgumentException) { }
    }
}
