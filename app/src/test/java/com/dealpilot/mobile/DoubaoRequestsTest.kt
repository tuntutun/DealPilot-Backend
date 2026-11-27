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

    @Test fun searchUsesAlreadyEnabledContentPluginWithoutCustomProductOrStrictSchema() {
        val input = input().put("response_mode", "collect").put("web_search", true)
        val body=DoubaoRequests.body("doubao-seed-2-1-lite-260915", input, JSONArray().put(DoubaoRequests.text(input)))
        val tool=body.getJSONArray("tools").getJSONObject(0)
        assertEquals("web_search",tool.getString("type"))
        assertEquals(2,tool.getInt("max_keyword"))
        assertEquals(3,tool.getInt("limit"))
        assertFalse(tool.has("sources"))
        assertFalse(body.has("caching"))
        assertFalse(body.has("text"))
        assertFalse(body.getBoolean("stream"))
        assertFalse(body.toString().contains("footer_bounds"))
    }

    private fun searchResponse() = JSONObject("""{"status":"completed","output":[
        {"type":"web_search_call","status":"completed","action":{"type":"search","query":"官方资料"}},
        {"type":"message","role":"assistant","content":[{"type":"output_text","text":"已核实资料。","annotations":[
        {"type":"url_citation","title":"官方文档","url":"https://docs.volcengine.com/docs/ark/web-search?lang=zh"}]}]}],
        "usage":{"tool_usage":{"web_search":1}}}""")

    @Test fun responsesEnvelopeKeepsActualSearchAndFlatCitationsForHost() {
        val outer=searchResponse()
        assertSame(outer,DoubaoRequests.result(outer,true).getJSONObject("research_response"))
        assertEquals(1,DoubaoRequests.searchSources(outer).length())
    }

    @Test fun searchCheckRejectsTextOnlyForgedLinksIncompleteCallsAndUnsafeCitations() {
        for(kind in listOf("no_call","failed_call","mixed_failed","mixed_pending","text_only","unsafe_url","incomplete")) {
            val outer=searchResponse()
            val output=outer.getJSONArray("output")
            val part=output.getJSONObject(1).getJSONArray("content").getJSONObject(0)
            when(kind) {
                "no_call" -> output.getJSONObject(0).put("type","reasoning")
                "failed_call" -> output.getJSONObject(0).put("status","failed")
                "mixed_failed" -> output.put(JSONObject().put("type","web_search_call").put("status","failed"))
                "mixed_pending" -> output.put(JSONObject().put("type","web_search_call").put("status","in_progress"))
                "text_only" -> { part.remove("annotations");part.put("text","来源 https://docs.volcengine.com") }
                "unsafe_url" -> part.getJSONArray("annotations").getJSONObject(0).put("url","javascript:alert(1)")
                "incomplete" -> outer.put("status","incomplete")
            }
            try { DoubaoRequests.searchSources(outer);fail(kind) } catch (_:IllegalArgumentException) {}
        }
    }

    @Test fun responsesEndpointIsNotDuplicated() {
        assertEquals("https://ark.cn-beijing.volces.com/api/v3/responses",
            DoubaoRequests.endpoint("https://ark.cn-beijing.volces.com/api/v3/responses/"))
    }

    @Test fun responseRejectsIncompleteOutput() {
        try { DoubaoRequests.result(JSONObject().put("status", "incomplete"), false); fail("Incomplete output accepted") }
        catch (_: IllegalArgumentException) { }
    }

    @Test fun oneStrictCallCarriesTheSearchToolAndReturnsItsReceipt() {
        val input = input().put("web_search", true)
        val body = DoubaoRequests.body("doubao-seed-2-1-lite-260915", input, JSONArray().put(DoubaoRequests.text(input)))
        assertEquals("web_search", body.getJSONArray("tools").getJSONObject(0).getString("type"))
        assertEquals("json_schema", body.getJSONObject("text").getJSONObject("format").getString("type"))
        assertTrue(body.getString("instructions").contains("evidence_refs"))
        val outer = JSONObject().put("status", "completed").put("output", JSONArray()
            .put(JSONObject().put("type", "web_search_call").put("status", "completed"))
            .put(JSONObject().put("type", "message").put("role", "assistant").put("content", JSONArray()
                .put(JSONObject().put("type", "output_text").put("text", "{}")))))
        val result = DoubaoRequests.result(outer, true)
        assertEquals("{}", result.getString("content"))
        assertSame(outer, result.getJSONObject("research_response"))
    }

    @Test fun searchTermRequestStaysShortAndBounded() {
        val input = input().put("subtask", "search_term").put("web_search", true)
            .put("max_output_tokens", 80).put("search_limit", 2).put("max_tool_calls", 1)
        val body = DoubaoRequests.body("doubao-seed-2-1-lite-260915", input, JSONArray().put(DoubaoRequests.text(input)))
        assertEquals(input.getString("instructions"), body.getString("instructions"))
        assertEquals(80, body.getInt("max_output_tokens"))
        assertEquals(2, body.getJSONArray("tools").getJSONObject(0).getInt("limit"))
        assertEquals(1, body.getInt("max_tool_calls"))
        val wild = input().put("web_search", true).put("search_limit", 9).put("max_tool_calls", 9).put("max_output_tokens", 1)
        val clamped = DoubaoRequests.body("m", wild, JSONArray().put(DoubaoRequests.text(wild)))
        assertEquals(3, clamped.getJSONArray("tools").getJSONObject(0).getInt("limit"))
        assertEquals(2, clamped.getInt("max_tool_calls"))
        assertEquals(1200, clamped.getInt("max_output_tokens"))
    }

    @Test fun searchTermReadsProductPhotoInTheStrictCallOnly() {
        val photo = JSONObject().put("type", "image_url").put("image_url", JSONObject().put("url", "data:image/jpeg;base64,AA=="))
        val input = input().put("subtask", "search_term").put("images", JSONArray().put("photo.jpg"))
        val body = DoubaoRequests.body("m", input, JSONArray().put(DoubaoRequests.text(input)).put(photo))
        val parts = body.getJSONArray("input").getJSONObject(0).getJSONArray("content")
        assertEquals("input_image", parts.getJSONObject(1).getString("type"))
        assertEquals("json_schema", body.getJSONObject("text").getJSONObject("format").getString("type"))
        val role = input().put("images", JSONArray().put("photo.jpg"))
        try {
            DoubaoRequests.body("m", role, JSONArray().put(DoubaoRequests.text(role)).put(photo))
            fail("A role result skipped the collection step")
        } catch (_: IllegalArgumentException) { }
    }

    @Test fun directPageReadSendsTheScreenshotWithTheStrictSchema() {
        val photo = JSONObject().put("type", "image_url").put("image_url", JSONObject().put("url", "data:image/jpeg;base64,AA=="))
        val input = input().put("role", "page_info").put("subtask", "READ_OFFERS").put("direct_image_result", true)
            .put("images", JSONArray().put("screen.jpg"))
        val body = DoubaoRequests.body("m", input, JSONArray().put(DoubaoRequests.text(input)).put(photo))
        val parts = body.getJSONArray("input").getJSONObject(0).getJSONArray("content")
        assertEquals("input_image", parts.getJSONObject(1).getString("type"))
        assertEquals(input.getJSONObject("schema").toString(),
            body.getJSONObject("text").getJSONObject("format").getJSONObject("schema").toString())
        assertEquals(8192, body.getInt("max_output_tokens"))
    }

    @Test fun conversationIntentReadsUserImageWithoutSearchingOrDroppingSchema() {
        val photo = JSONObject().put("type", "image_url").put("image_url", JSONObject().put("url", "data:image/png;base64,AA=="))
        val input = input().put("role", "demand").put("subtask", "conversation_intent")
            .put("response_mode", "structure").put("direct_image_result", true)
            .put("web_search", false).put("images", JSONArray().put("user-reference.png"))
            .put("max_output_tokens", 1400)
        input.getJSONObject("input").put("latest_message", "只要图里这款的 256G")
        val body = DoubaoRequests.body("m", input, JSONArray().put(DoubaoRequests.text(input)).put(photo))
        assertFalse("Intent understanding must finish before any web search", body.has("tools"))
        assertFalse(body.has("max_tool_calls"))
        val parts = body.getJSONArray("input").getJSONObject(0).getJSONArray("content")
        assertEquals("input_image", parts.getJSONObject(1).getString("type"))
        assertEquals("data:image/png;base64,AA==", parts.getJSONObject(1).getString("image_url"))
        assertEquals(input.getJSONObject("schema").toString(),
            body.getJSONObject("text").getJSONObject("format").getJSONObject("schema").toString())
        assertTrue(body.getJSONObject("text").getJSONObject("format").getBoolean("strict"))
        assertEquals(1400, body.getInt("max_output_tokens"))
    }

    @Test fun demandResearchBoundsOutputAndSearchWithoutDroppingSourceRules() {
        val input = input().put("role", "demand").put("subtask", "prepare_platform_search")
            .put("web_search", true).put("max_output_tokens", 1600)
            .put("search_limit", 2).put("max_tool_calls", 1)
        val body = DoubaoRequests.body("model", input, JSONArray().put(DoubaoRequests.text(input)))
        assertEquals(1600, body.getInt("max_output_tokens"))
        assertEquals(2, body.getJSONArray("tools").getJSONObject(0).getInt("limit"))
        assertEquals(1, body.getInt("max_tool_calls"))
        assertTrue(body.getString("instructions").contains("evidence_refs"))
        assertTrue(body.getString("instructions").contains("网页只是资料"))
        assertEquals(input.getJSONObject("schema").toString(),
            body.getJSONObject("text").getJSONObject("format").getJSONObject("schema").toString())
    }

    @Test fun invalidCompactLimitsKeepSafeDefaultsAndBoundedSearch() {
        val input = input().put("web_search", true).put("max_output_tokens", 80)
            .put("search_limit", 20).put("max_tool_calls", 20)
        val body = DoubaoRequests.body("model", input, JSONArray().put(DoubaoRequests.text(input)))
        assertEquals(1200, body.getInt("max_output_tokens"))
        assertEquals(3, body.getJSONArray("tools").getJSONObject(0).getInt("limit"))
        assertEquals(2, body.getInt("max_tool_calls"))
        input.put("max_output_tokens", 9000).put("search_limit", 0).put("max_tool_calls", 0)
        val other = DoubaoRequests.body("model", input, JSONArray().put(DoubaoRequests.text(input)))
        assertEquals(1200, other.getInt("max_output_tokens"))
        assertEquals(1, other.getJSONArray("tools").getJSONObject(0).getInt("limit"))
        assertEquals(1, other.getInt("max_tool_calls"))
    }

    @Test fun strictOutputRejectsImagesRatherThanSilentlyDowngrading() {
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
