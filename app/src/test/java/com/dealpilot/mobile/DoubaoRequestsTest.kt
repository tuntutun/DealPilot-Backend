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

    @Test fun searchIsArksBuiltInToolInsideTheStrictCall() {
        val input = input().put("web_search", true)
        val body = DoubaoRequests.body("doubao-seed-2-1-lite-260915", input, JSONArray().put(DoubaoRequests.text(input)))
        val tool = body.getJSONArray("tools").getJSONObject(0)
        assertEquals("web_search", tool.getString("type"))
        assertEquals(2, tool.getInt("max_keyword"))
        assertEquals("json_schema", body.getJSONObject("text").getJSONObject("format").getString("type"))
        assertFalse(DoubaoRequests.body("m", input(), JSONArray().put(DoubaoRequests.text(input()))).has("tools"))
        try {
            val collect = input().put("response_mode", "collect").put("web_search", true)
            DoubaoRequests.body("m", collect, JSONArray().put(DoubaoRequests.text(collect)))
            fail("A separate search collection was accepted")
        } catch (_: IllegalArgumentException) { }
    }

    @Test fun sourcesComeOnlyFromArkCitations() {
        // Shape of the real 2026-11-25 Ark answer: a web_search_call then a cited message.
        val outer = JSONObject().put("status", "completed").put("output", JSONArray()
            .put(JSONObject().put("type", "web_search_call").put("status", "completed"))
            .put(JSONObject().put("type", "message").put("role", "assistant").put("content", JSONArray().put(
                JSONObject().put("type", "output_text").put("text", "{\"search_query\":\"小米18 Pro\"}")
                    .put("annotations", JSONArray()
                        .put(JSONObject().put("type", "url_citation").put("url", "http://www.ce.cn/a.shtml").put("title", "发布"))
                        .put(JSONObject().put("type", "url_citation").put("url", "http://www.ce.cn/a.shtml").put("title", "重复"))
                        .put(JSONObject().put("type", "other").put("url", "https://x.example")))))))
        val result = DoubaoRequests.result(outer)
        assertEquals("{\"search_query\":\"小米18 Pro\"}", result.getString("content"))
        val sources = result.getJSONArray("search_sources")
        assertEquals(1, sources.length())
        assertEquals("http://www.ce.cn/a.shtml", sources.getJSONObject(0).getString("url"))
        assertEquals(1, sources.getJSONObject(0).getInt("index"))
    }

    @Test fun responsesEndpointIsNotDuplicated() {
        assertEquals("https://ark.cn-beijing.volces.com/api/v3/responses",
            DoubaoRequests.endpoint("https://ark.cn-beijing.volces.com/api/v3/responses/"))
    }

    @Test fun responseRejectsIncompleteOutput() {
        try { DoubaoRequests.result(JSONObject().put("status", "incomplete")); fail("Incomplete output accepted") }
        catch (_: IllegalArgumentException) { }
    }

    @Test fun strictOutputRejectsImagesAndSearchRatherThanSilentlyDowngrading() {
        for (input in listOf(input().put("images", JSONArray().put("image.png")))) {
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
