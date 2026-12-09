package com.dealpilot.mobile
import org.junit.Assert.*
import org.junit.Test
import java.net.URLDecoder
class ProductLinkTargetTest {
    @Test fun shortLinkKeepsExactProduct() {
        val seen = mutableListOf<String>()
        val target = ProductLinkTarget.resolve("https://3.cn/abc") {
            seen.add(it); ProductLinkTarget.Page(location="https://item.m.jd.com/product/123456.html")
        }
        assertEquals(listOf("https://3.cn/abc"),seen)
        assertTrue(URLDecoder.decode(target,"UTF-8").contains("\"skuId\":\"123456\""))
    }
    @Test fun directProductDoesNotFetchOrSearch() {
        assertTrue(ProductLinkTarget.resolve("https://item.jd.com/987654.html") { error("No fetch") }.startsWith("openapp.jdmobile://"))
    }
    @Test fun htmlLandingNeedsUniqueProduct() {
        val target=ProductLinkTarget.resolve("https://3.cn/a") { ProductLinkTarget.Page(body="https://item.jd.com/123.html") }
        assertTrue(URLDecoder.decode(target,"UTF-8").contains("123"))
    }
    @Test fun untrustedRedirectIsNotFetched() {
        var calls=0
        assertThrows(IllegalArgumentException::class.java) {
            ProductLinkTarget.resolve("https://3.cn/a") { calls++; ProductLinkTarget.Page(location="https://other.invalid/123.html") }
        }
        assertEquals(1,calls)
    }
    @Test fun redirectLoopStops() {
        assertThrows(IllegalArgumentException::class.java) {
            ProductLinkTarget.resolve("https://3.cn/a") { ProductLinkTarget.Page(location="/a") }
        }
    }
}
