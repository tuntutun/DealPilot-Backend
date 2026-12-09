package com.dealpilot.mobile

import org.junit.Assert.*
import org.junit.Test
import org.json.JSONArray

class ProductLinkClipboardTest {
    @Test fun sharedWebAndNativeVectorsReturnTheExactSameUrlAndPlatform() {
        val stream=javaClass.classLoader!!.getResourceAsStream("product-links.json")
            ?: error("The pinned frontend shared link vectors are required")
        val cases=stream.bufferedReader().use { JSONArray(it.readText()) }
        assertTrue(cases.length()>0)
        for(index in 0 until cases.length()) {
            val case=cases.getJSONObject(index);val result=ProductLinkClipboard.extract(case.getString("input"))
            if(case.isNull("expected"))assertNull(case.getString("id"),result)
            else {
                val expected=case.getJSONObject("expected")
                assertEquals(case.getString("id"),ProductLinkCandidate(expected.getString("url"),expected.getString("platform")),result)
            }
        }
    }
    @Test fun acceptsOnlyKnownProductAndShortLinkFormsWithoutDroppingSkuOrShareParameters() {
        for ((url, platform) in listOf(
            "https://item.jd.com/100123.html" to "JD",
            "http://item.m.jd.com/product/100123.html?sku=100123&from=share" to "JD",
            "https://item.m.jd.com/ware/view.action?wareId=100123&foo=bar" to "JD",
            "https://item.taobao.com/item.htm?id=123&skuId=456" to "TAOBAO_FAMILY",
            "https://h5.m.taobao.com/awp/core/detail.htm?id=123&skuId=456" to "TAOBAO_FAMILY",
            "https://detail.tmall.com/item.htm?id=123&skuId=456" to "TAOBAO_FAMILY",
            "https://detail.m.tmall.com/item.htm?id=123" to "TAOBAO_FAMILY",
            "https://u.jd.com/Abc_123?cu=true" to "JD",
            "https://3.cn/a-B123" to "JD",
            "https://m.tb.cn/h.Abc123?tk=shareToken" to "TAOBAO_FAMILY",
            "https://e.tb.cn/h.Abc123" to "TAOBAO_FAMILY"
        )) {
            assertEquals(url, ProductLinkCandidate(url, platform), ProductLinkClipboard.parse(url))
            assertEquals(url, ProductLinkCandidate(url, platform), ProductLinkClipboard.parse("$url#details"))
        }
    }

    @Test fun extractsALinkFromShareTextWithoutReturningTheSurroundingCopy() {
        assertEquals(ProductLinkCandidate("https://e.tb.cn/h.Abc123?tk=token", "TAOBAO_FAMILY"),
            ProductLinkClipboard.extract("【淘宝】限时优惠 https://e.tb.cn/h.Abc123?tk=token HU071 点开看看"))
        assertEquals(ProductLinkCandidate("https://item.jd.com/123.html", "JD"),
            ProductLinkClipboard.extract("购买地址（https://item.jd.com/123.html）。"))
        assertEquals(ProductLinkCandidate("https://item.jd.com/123.html", "JD"),
            ProductLinkClipboard.extract("非商品 https://example.com/\n商品 https://item.jd.com/123.html"))
        for (punctuation in listOf("，", "。", "；", "）", "】")) {
            assertEquals(ProductLinkCandidate("https://item.jd.com/123.html", "JD"),
                ProductLinkClipboard.extract("复制分享 https://item.jd.com/123.html${punctuation}查看商品"))
        }
        assertNull(ProductLinkClipboard.extract("复制这段￥ABC123￥打开淘宝"))
    }

    @Test fun rejectsHomePagesOtherDomainsAndAmbiguousOrAbsentProductIds() {
        for (url in listOf(
            "https://www.jd.com/", "https://item.jd.com/", "https://item.jd.com/anything.html",
            "https://m.jd.com/", "https://www.taobao.com/", "https://www.tmall.com/",
            "https://u.jd.com/", "https://3.cn/", "https://e.tb.cn/", "https://m.tb.cn/login",
            "https://tb.cn/h.Abc123", "https://shop123.taobao.com/item.htm?id=123",
            "https://item.taobao.com/item.htm", "https://item.taobao.com/item.htm?id=123&id=456",
            "https://item.taobao.com/item.htm?id=", "https://item.taobao.com/item.htm?id=abc",
            "https://item.m.jd.com/ware/view.action?id=123", "https://detail.tmall.com/item.htm?id=-123",
            "https://item.taobao.com/%69tem.htm?id=123", "https://item.jd.com/%31%32%33.html",
            "https://item.jd.com/123.html/more"
        )) assertNull(url, ProductLinkClipboard.parse(url))
    }

    @Test fun rejectsSchemeHostCredentialAndControlCharacterConfusion() {
        for (url in listOf(
            "javascript:https://item.jd.com/123.html", "data:https://item.jd.com/123.html",
            "file://item.jd.com/123.html", "//item.jd.com/123.html", "httpsx://item.jd.com/123.html",
            "https://item.jd.com.evil.test/123.html", "https://evil.test/item.jd.com/123.html",
            "https://item.jd.com@evil.test/123.html", "https://evil.test@item.jd.com/123.html",
            "https://item.jd.com:443/123.html", "https://item.jd.com./123.html",
            "https://item.jd.com\\@evil.test/123.html", "https://item.jd.com/123.html\u0000",
            "https://item.jd.com/123.html?x=%0aevil", "https://item.jd.com/123.html?x=%5cevil",
            "https://item.jd.com/123.html\u202e", "https://%69tem.jd.com/123.html"
        )) assertNull(url, ProductLinkClipboard.parse(url))
        for (text in listOf("javascript:https://item.jd.com/123.html", "xhttps://item.jd.com/123.html",
            "next=https://item.jd.com/123.html", "https://evil.test/?next=https://item.jd.com/123.html"))
            assertNull(text, ProductLinkClipboard.extract(text))
    }

    @Test fun boundedTextAndUrlsAreNotTruncatedIntoValidCandidates() {
        assertNull(ProductLinkClipboard.extract(null))
        assertNull(ProductLinkClipboard.extract(""))
        assertNull(ProductLinkClipboard.extract("https://item.jd.com/123.html " + "x".repeat(16384)))
        assertNull(ProductLinkClipboard.parse("https://item.jd.com/123.html?x=" + "x".repeat(2048)))
    }

    @Test fun onlyTheReadyForegroundTrustedHomeDocumentCanReceiveCandidates() {
        val origin="http://127.0.0.1:8765/"
        fun deliver(page:String?=origin,base:String?=origin,resumed:Boolean=true,focused:Boolean=true,ready:Boolean=true)=
            ProductLinkClipboard.canDeliver(page,base,resumed,focused,ready)
        for (page in listOf(origin, "${origin}index.html", "${origin}index.html#live", "http://127.0.0.1:8765"))
            assertTrue(page,deliver(page))
        for (page in listOf(null,"https://example.com/","http://127.0.0.1:8766/","http://localhost:8765/",
            "http://user@127.0.0.1:8765/","${origin}artifacts/report.html","${origin}workbench.html","${origin}%69ndex.html"))
            assertFalse(page,deliver(page))
        assertFalse(deliver(resumed=false));assertFalse(deliver(focused=false));assertFalse(deliver(ready=false))
        assertFalse(deliver(base="https://example.com/"));assertFalse(deliver(base=null))
    }
}
