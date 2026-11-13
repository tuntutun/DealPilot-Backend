package com.dealpilot.mobile

import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class DashscopeSearchStreamTest {
    private fun frame(text: String, reason: String = "null", sources: String = "[]"): String =
        JSONObject("""{"output":{"choices":[{"message":{"content":[{"text":""}]},"finish_reason":"$reason"}],"search_info":{"search_results":$sources}}}""")
            .apply { getJSONObject("output").getJSONArray("choices").getJSONObject(0).getJSONObject("message")
                .getJSONArray("content").getJSONObject(0).put("text", text) }.toString()
    private fun lines(vararg frames: String) = frames.flatMap { listOf("event:result", "data:$it", "") }.asSequence()

    @Test fun keepsActualSourcesWhenLaterTokenPacketsHaveEmptySearchResults() {
        val result = DashscopeSearchStream.read(lines(
            frame("", sources = """[{"title":"Official Mate80","url":"https://consumer.huawei.com/cn/phones/mate-80/"}]"""),
            frame("{\"ok\":"), frame("true}", "stop")))
        assertEquals("{\"ok\":true}", result.getString("content"))
        assertTrue(result.getBoolean("complete"))
        assertEquals(1, result.getJSONArray("search_sources").length())
    }

    @Test fun modelCitationIsNotAProviderSearchSource() {
        val result = DashscopeSearchStream.read(lines(frame("{\"evidence_refs\":[\"https://invented.example/\"]}", "stop")))
        assertEquals(0, result.getJSONArray("search_sources").length())
    }

    @Test fun missingTerminalOrLengthCannotBecomeACompleteDemand() {
        for (reason in listOf("null", "length")) {
            try { DashscopeSearchStream.read(lines(frame("{\"ok\":true}", reason))); fail("Accepted $reason") }
            catch (_: IllegalArgumentException) { }
        }
    }

    @Test fun providerErrorCannotReturnEarlierPartialText() {
        try {
            DashscopeSearchStream.read(lines(frame("{\"ok\":"), """{"code":"InvalidParameter","message":"fixture"}"""))
            fail("Accepted error")
        } catch (error: IllegalArgumentException) { assertTrue(error.message!!.contains("InvalidParameter")) }
    }

    @Test fun boundsStreamBytesEvenWhenNoFramesFinish() {
        try { DashscopeSearchStream.read(sequenceOf(":" + "x".repeat(2_000_000))); fail("Accepted oversized stream") }
        catch (error: IllegalArgumentException) { assertTrue(error.message!!.contains("长度")) }
    }
}
