package com.dealpilot.mobile

import org.junit.Assert.*
import org.junit.Test

class OverlayMessageDraftTest {
    @Test fun aLostAcknowledgementRetriesTheSameIdAfterReopeningAndDoesNotRequireAnotherPause() {
        val draft=OverlayMessageDraft("只要 32GB")
        assertNull(draft.begin(false){"first"})
        assertEquals("first",draft.begin(true){"first"})
        assertNull(draft.begin(true){"second"})
        assertTrue(draft.fail("first"))
        val reopened=OverlayMessageDraft.restore(draft.json())
        assertTrue(reopened.canSubmit(false))
        assertEquals("first",reopened.begin(false){"second"})
        assertEquals("只要 32GB",reopened.submittedText)
    }
    @Test fun changedTextIsANewRequestAndRequiresConfirmedPause() {
        val draft=OverlayMessageDraft("只要 32GB")
        draft.begin(true){"first"};draft.fail("first");draft.text="只要 16GB"
        assertFalse(draft.canSubmit(false))
        assertEquals("second",draft.begin(true){"second"})
        assertFalse(draft.accept("first"))
        assertEquals("只要 16GB",draft.text)
        assertTrue(draft.accept("second"));assertEquals("",draft.text)
    }
    @Test fun oldFailureCannotUnlockNewSubmissionOrEraseTypedChanges() {
        val draft=OverlayMessageDraft("继续")
        draft.begin(true){"first"};draft.fail("first");draft.text="换个品牌"
        draft.begin(true){"second"}
        assertFalse(draft.fail("first"));assertTrue(draft.sending)
        draft.text="继续加一个条件"
        assertTrue(draft.accept("second"));assertEquals("继续加一个条件",draft.text)
        assertNull(draft.requestId)
    }
    @Test fun taskDraftSerializationPreservesUncertainRequestButNotALockedSendingFlag() {
        val draft=OverlayMessageDraft("不要终止")
        draft.begin(true){"original"}
        val restored=OverlayMessageDraft.restore(draft.json())
        assertFalse(restored.sending)
        assertEquals("original",restored.requestId)
        assertEquals("不要终止",restored.text)
        assertEquals("original",restored.begin(false){"wrong"})
    }
}
