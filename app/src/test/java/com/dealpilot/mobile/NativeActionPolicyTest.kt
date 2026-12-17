package com.dealpilot.mobile

import org.junit.Assert.*
import org.junit.Test

class NativeActionPolicyTest {
    private val local = "http://127.0.0.1:8765/"
    private fun action(command: String = "dealpilot://settings", source: String? = local, mainFrame: Boolean = true, gesture: Boolean = true) =
        NativeActionPolicy.action(command, source, local, mainFrame, gesture)

    @Test fun historyActionsRequireAVisibleLocalMainFrameGestureAndAnExactTaskId() {
        val id="f".repeat(32)
        val url="dealpilot://compare-resume?id=$id"
        fun parse(u:String=url,page:String=local,top:Boolean=true,gesture:Boolean=true) =
            NativeActionPolicy.compareAction(u,page,local,top,gesture)
        for (op in listOf("resume","pause","stop","repeat","archive","unarchive","delete","source","target"))
            assertEquals(op to id,parse("dealpilot://compare-$op?id=$id"))
        assertNull(parse(page="https://example.com/"))
        assertNull(parse(page=local+"artifacts/index.html"))
        assertNull(parse(gesture=false))
        assertNull(parse(top=false))
        for (bad in listOf(url+"0",url+"#",url+"&id="+id,url.replace("resume","checkout"),url.dropLast(1)))
            assertNull(parse(bad))
    }

    @Test fun taskRoutesAcceptOnlyBoundedRecordIdsNeverUrlsOrScripts() {
        assertEquals("0b218065-7bfe-4d11-a182-5b729f52d51c", NativeActionPolicy.taskId("0b218065-7bfe-4d11-a182-5b729f52d51c"))
        assertEquals("task_12", NativeActionPolicy.taskId("task_12"))
        for (value in listOf(null, "", "../task", "https://example.com", "task#me", "x'\");alert(1);//", "a".repeat(129)))
            assertNull(value, NativeActionPolicy.taskId(value))
    }
    @Test fun deliberatePrimaryPageLinksHaveOnlyApprovedNativeDestinations() {
        for (name in listOf("settings", "accessibility", "runtime", "progress","compare","compare-pause","compare-jd","compare-taobao"))
            assertEquals(name, action("dealpilot://$name", "${local}index.html#me"))
        assertNull(action("dealpilot://start-shopping"))
        assertNull(action("dealpilot://compare-pause",gesture=false))
        assertNull(action("dealpilot://compare-jd?query=pay"))
        assertNull(action("dealpilot://compare-taobao",mainFrame=false))
    }
    @Test fun remotePagesArtifactsFramesAndProgrammaticNavigationsCannotOpenSettings() {
        for (source in listOf(null, "https://example.com/", "http://127.0.0.1:8766/", "http://localhost:8765/", "${local}artifacts/page.html", "${local}workbench.html"))
            assertNull(source, action(source = source))
        assertNull(action(mainFrame = false))
        assertNull(action(gesture = false))
    }
    @Test fun commandParametersAndConfusableOriginsAreRejected() {
        for (command in listOf("dealpilot://settings?key=x", "dealpilot://settings#x", "dealpilot://settings/path", "dealpilot://settings:80", "dealpilot://user@settings", "https://settings"))
            assertNull(command, action(command))
        for (source in listOf("http://user@127.0.0.1:8765/", "http://127.0.0.1.evil.test:8765/", "http://127.0.0.1:8765/%69ndex.html", "not a URL"))
            assertNull(source, action(source = source))
        assertFalse(NativeActionPolicy.isLocalUrl(local, "http://evil.test:8765/"))
    }
    @Test fun theServerOriginIsTheWorkbenchAndNothingElseOnItsHost() {
        val server = "https://115.190.223.196:8443/"
        assertTrue(NativeActionPolicy.isLocalUrl("${server}index.html#home", server))
        assertEquals("settings", NativeActionPolicy.action("dealpilot://settings", server, server, true, true))
        for (other in listOf("http://115.190.223.196:8443/", "https://115.190.223.196:443/", "https://115.190.223.196.evil.test:8443/",
                             "https://user@115.190.223.196:8443/", "https://example.com/"))
            assertFalse(other, NativeActionPolicy.isLocalUrl(other, server))
        assertFalse(NativeActionPolicy.isLocalUrl(server, "http://115.190.223.196:8443/"))
    }
}
