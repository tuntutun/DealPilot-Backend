package com.dealpilot.mobile

import okhttp3.mockwebserver.MockResponse
import okhttp3.mockwebserver.MockWebServer
import okhttp3.mockwebserver.SocketPolicy
import org.junit.Assert.*
import org.junit.Test
import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.io.IOException
import java.io.OutputStream
import java.net.InetAddress
import java.util.concurrent.TimeUnit

class LocalExportTransferTest {
    private class Destination(private val onWrite: (() -> Unit)? = null,
                              private val failPublish: Boolean = false) : ExportDestination, PendingExport {
        val bytes=ByteArrayOutputStream();var created=false;var published=false;var discarded=false
        override fun begin(name: String, mime: String): PendingExport { created=true;return this }
        override fun open(): OutputStream = object : OutputStream() {
            override fun write(b: Int) { bytes.write(b);onWrite?.invoke() }
            override fun write(b: ByteArray, off: Int, len: Int) { bytes.write(b,off,len);onWrite?.invoke() }
        }
        override fun publish() { if(failPublish)throw IOException("storage failure");published=true }
        override fun discard() { discarded=true;bytes.reset() }
    }
    private fun server(block: (MockWebServer, String) -> Unit) {
        val server=MockWebServer()
        server.start(InetAddress.getByName("127.0.0.1"),0)
        try { block(server,"http://127.0.0.1:${server.port}") } finally { server.shutdown() }
    }
    private fun rejects(block: () -> Unit): IOException {
        try { block();fail("Expected export rejection") } catch(error: IOException) { return error }
        throw AssertionError("unreachable")
    }
    @Test fun onlyKnownSameOriginExportRoutesAreAccepted() {
        val origin="http://127.0.0.1:8765/"
        assertEquals("task-example_1.json",LocalExportRequest.parse("${origin}api/tasks/example_1/export",origin)?.name)
        assertEquals("application/zip",LocalExportRequest.parse("${origin}api/exports/experiences",origin)?.mime)
        for(path in listOf("api/tasks/x/export/more","api/tasks/x/export?x=1","api/tasks/x/export#f",
            "api/tasks/x%2fexport/export","api/tasks/../export","artifacts/a.png","index.html"))
            assertNull(path,LocalExportRequest.parse(origin+path,origin))
        for(url in listOf("https://evil.test/api/tasks/x/export","http://localhost:8765/api/tasks/x/export",
            "http://127.0.0.1:8766/api/tasks/x/export","http://user@127.0.0.1:8765/api/tasks/x/export"))
            assertNull(url,LocalExportRequest.parse(url,origin))
    }
    @Test fun streamsExactBytesAndPublishesOnlyAfterCompletion() = server { server,origin ->
        val body="{\"记录\":\"优惠\"}"
        server.enqueue(MockResponse().setHeader("Content-Type","application/json; charset=utf-8").setBody(body))
        val target=Destination()
        assertEquals("task-a.json",LocalExportTransfer().download(LocalExportRequest.parse("$origin/api/tasks/a/export",origin)!!,"session-for-test",target))
        val sent=server.takeRequest(1,TimeUnit.SECONDS)!!
        assertEquals("/api/tasks/a/export",sent.path)
        assertEquals("dp_mobile_session=session-for-test",sent.getHeader("Cookie"));assertArrayEquals(body.toByteArray(),target.bytes.toByteArray())
        assertTrue(target.published);assertFalse(target.discarded)
    }
    @Test fun redirectsNeverCarryTheSessionToAnotherRequestEvenOnTheSameOrigin() = server { server,origin ->
        server.enqueue(MockResponse().setResponseCode(302).setHeader("Location","$origin/redirected"))
        server.enqueue(MockResponse().setHeader("Content-Type","application/json").setBody("{}"))
        val target=Destination()
        rejects { LocalExportTransfer().download(LocalExportRequest.parse("$origin/api/tasks/a/export",origin)!!,"test",target) }
        assertEquals(1,server.requestCount);assertFalse(target.created)
    }
    @Test fun cancellationAndStorageFailureDiscardThePendingFile() = server { server,origin ->
        repeat(2) { server.enqueue(MockResponse().setHeader("Content-Type","application/json").setBody("A".repeat(100000))) }
        val request=LocalExportRequest.parse("$origin/api/tasks/a/export",origin)!!
        val transfer=LocalExportTransfer();val cancelled=Destination(onWrite={transfer.cancel()})
        assertTrue(rejects { transfer.download(request,"test",cancelled) } is ExportCancelled)
        assertTrue(cancelled.created);assertTrue(cancelled.discarded);assertFalse(cancelled.published);assertEquals(0,cancelled.bytes.size())
        val broken=Destination(failPublish=true)
        rejects { LocalExportTransfer().download(request,"test",broken) }
        assertTrue(broken.discarded);assertFalse(broken.published)
    }
    @Test fun errorsUnexpectedTypesAndOversizeHeadersDoNotCreateDownloads() = server { server,origin ->
        val responses=listOf(
            "failure" to MockResponse().setResponseCode(503).setHeader("Content-Type","application/json").setBody("{}"),
            "html" to MockResponse().setHeader("Content-Type","text/html").setBody("{}"),
            "large" to MockResponse().setHeader("Content-Type","application/json")
                .setHeader("Content-Length",LocalExportTransfer.MAX_BYTES+1).setSocketPolicy(SocketPolicy.DISCONNECT_AT_END))
        for((name,response) in responses) {
            server.enqueue(response)
            val target=Destination()
            rejects { LocalExportTransfer().download(LocalExportRequest.parse("$origin/api/tasks/$name/export",origin)!!,"test",target) }
            assertFalse(target.created)
        }
    }
    @Test fun partialBodiesNeverPublishAndBoundedCopyRejectsUnknownLengthOverflow() = server { server,origin ->
        server.enqueue(MockResponse().setHeader("Content-Type","application/json").setBody("A".repeat(100))
            .setSocketPolicy(SocketPolicy.DISCONNECT_DURING_RESPONSE_BODY))
        val target=Destination()
        rejects { LocalExportTransfer().download(LocalExportRequest.parse("$origin/api/tasks/a/export",origin)!!,"test",target) }
        assertTrue(target.discarded);assertFalse(target.published)
        rejects { LocalExportTransfer.copyBounded(ByteArrayInputStream(ByteArray(9)),ByteArrayOutputStream(),-1,{},8) }
        rejects { LocalExportTransfer.copyBounded(ByteArrayInputStream(ByteArray(2)),ByteArrayOutputStream(),3,{}) }
    }
    @Test fun aChunkedResponseOverTheByteLimitDeletesThePendingDownload() = server { server,origin ->
        server.enqueue(MockResponse().setHeader("Content-Type","application/json").setChunkedBody("A".repeat(9),3))
        val target=Destination()
        rejects { LocalExportTransfer(sizeLimit=8).download(LocalExportRequest.parse("$origin/api/tasks/a/export",origin)!!,"test",target) }
        assertTrue(target.created);assertTrue(target.discarded);assertFalse(target.published);assertEquals(0,target.bytes.size())
    }
}
