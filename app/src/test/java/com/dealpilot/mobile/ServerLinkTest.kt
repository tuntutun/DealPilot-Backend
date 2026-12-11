package com.dealpilot.mobile

import org.junit.Assert.*
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder

class ServerLinkTest {
    @get:Rule val folder = TemporaryFolder()

    @Test fun serverPathsLandInsideMobileData() {
        val root = folder.newFolder("mobile-data")
        val file = RemotePhoneLink.localPath(root, "tasks/t1/screen-0123.png")
        assertEquals(java.io.File(root, "tasks/t1/screen-0123.png").canonicalPath, file.path)
        for (bad in listOf("/etc/passwd", "../x.png", "tasks/../../x.png", "tasks//x.png", "", "./x.png")) {
            assertThrows(bad, IllegalArgumentException::class.java) { RemotePhoneLink.localPath(root, bad) }
        }
    }

    @Test fun serverConfigNeedsHttpsOriginAndAToken() {
        ServerConfig("https://115.190.223.196:8443", "dpd_0123456789abcdef").validate()
        ServerConfig("https://115.190.223.196:8443/", "dpd_0123456789abcdef").validate()
        ServerConfig(ServerConfig.DEFAULT_URL, "").validate(requireToken = false)
        for (url in listOf("http://115.190.223.196:8443", "https://user@host:8443", "https://host:8443/api", "https://host:8443?x=1", "not a url"))
            assertThrows(url, IllegalArgumentException::class.java) { ServerConfig(url, "dpd_0123456789abcdef").validate() }
        for (token in listOf("", "short", "dpd_0123456789abcdef;x", "dpd 0123456789abcdef"))
            assertThrows(token, IllegalArgumentException::class.java) { ServerConfig("https://h:8443", token).validate() }
        assertFalse(ServerConfig("https://h:8443", "dpd_secret_token_value").toString().contains("secret"))
    }

    @Test fun pinIsBuiltIn() {
        assertTrue(ServerConfig.PIN.matches(Regex("sha256/[A-Za-z0-9+/]{43}=")))
        assertTrue(ServerConfig.DEFAULT_URL.startsWith("https://"))
    }
}
