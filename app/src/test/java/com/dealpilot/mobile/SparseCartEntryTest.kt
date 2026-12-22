package com.dealpilot.mobile

import kotlinx.coroutines.runBlocking
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class SparseCartEntryTest {
    private class Phone(val frames:MutableList<ComparePage>):ComparePort {
        var captures=0
        override fun page(store:Store)=frames.removeAt(0)
        override suspend fun cartSheetVisible(site:Store,page:ComparePage):Boolean {
            captures++
            return true
        }
        override suspend fun waitPage(store:Store,ready:(ComparePage)->Boolean):ComparePage=error("no wait")
        override suspend fun act(site:Store,old:ComparePage,op:ReadAction,n:JSONObject?,q:String):Boolean=error("no tap")
        override suspend fun launch(store:Store)=error("no launch")
        override suspend fun back(site:Store)=error("no back")
        override suspend fun product(site:Store,p:ComparePage):ProductRead=error("no upload")
        override suspend fun cards(site:Store,p:ComparePage,cards:List<Listing>):List<Candidate> =error("no search")
        override suspend fun readCart(site:Store,p:ComparePage,target:CartTarget):Observation=error("no price")
    }

    @Test fun threeNodeCartRecoveryCanExplainASheetWithoutWaitingOrClicking()=runBlocking {
        val site=Store.TB
        fun sparse(frame:Long)=screen(site,frame,node("",10,50),node("",10,130),node("",10,270))
        val phone=Phone(mutableListOf(sparse(2),sparse(3)))
        try { phone.checkSparseEntry(site,sparse(1)) {}; fail("sheet must stop") }
        catch (e:CompareHold) { assertEquals("cart_sheet_visible",e.observation) }
        assertEquals(1,phone.captures)
        val cart=sampleCart(site,4)
        val returned=Phone(mutableListOf(sparse(2),cart))
        assertSame(cart,returned.checkSparseEntry(site,sparse(1)) {})
        assertEquals(1,returned.captures)
        val resolved=Phone(mutableListOf(cart))
        assertSame(cart,resolved.checkSparseEntry(site,sparse(1)) {})
        assertEquals(0,resolved.captures)
        val verify=screen(site,5,node("安全验证",10,100))
        assertSame(verify,resolved.checkSparseEntry(site,verify) {})
        assertEquals(0,resolved.captures)
    }
}
