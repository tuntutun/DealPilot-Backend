package com.dealpilot.mobile

import android.accessibilityservice.AccessibilityService
import android.content.Context
import android.content.Intent
import android.content.SharedPreferences
import android.graphics.Rect
import android.os.SystemClock
import android.view.Gravity
import android.view.InputDevice
import android.view.MotionEvent
import android.view.View
import android.view.ViewGroup
import android.view.WindowManager
import android.view.accessibility.AccessibilityEvent
import android.widget.Button
import android.widget.FrameLayout
import android.widget.TextView
import androidx.test.core.app.ActivityScenario
import androidx.test.platform.app.InstrumentationRegistry
import org.json.JSONArray
import org.json.JSONObject
import org.junit.After
import org.junit.Assert.*
import org.junit.Before
import org.junit.Test
import java.util.UUID
import java.util.concurrent.atomic.AtomicReference

/**
 * Uses the production overlay and its bound listeners, attached to an inert debug Activity.
 * Every action enters a floating-window root as DOWN/UP events. Calling performClick here
 * would bypass the 0.5.81 ACTION_UP regression and is deliberately not used.
 * No accessibility service is registered and no task/model/shopping callback is executed.
 */
class OverlayControlsDeviceTest {
    private val instrumentation = InstrumentationRegistry.getInstrumentation()
    private lateinit var scenario: ActivityScenario<OverlayTouchFixtureActivity>
    private lateinit var fixture: Fixture

    @Before fun createFixture() {
        scenario = ActivityScenario.launch(Intent(instrumentation.targetContext, OverlayTouchFixtureActivity::class.java))
        scenario.onActivity { fixture = Fixture(it) }
        instrumentation.waitForIdleSync()
    }

    @After fun closeFixture() {
        if (::fixture.isInitialized) main { fixture.overlay?.close(); fixture.manager.clear() }
        if (::scenario.isInitialized) scenario.close()
    }

    @Test fun pauseCommandRespondsToBothItsIconAndItsLabel() {
        for (zone in listOf("icon", "label")) {
            reset("RUNNING", "search")
            expand()
            tap(commandZone("state", zone))
            assertEvents(Event("control", fixture.taskId, "pause"))
        }
    }

    @Test fun pausedCommandRespondsWithResumeForIconAndLabel() {
        for (zone in listOf("icon", "label")) {
            reset("PAUSED", "pick")
            expand()
            tap(commandZone("state", zone))
            assertEvents(Event("control", fixture.taskId, "resume"))
        }
    }

    @Test fun homeCommandRespondsToBothItsIconAndItsLabel() {
        for (zone in listOf("icon", "label")) {
            reset("RUNNING", "search")
            expand()
            tap(commandZone("home", zone))
            assertEvents(Event("open", fixture.taskId))
        }
    }

    @Test fun editCommandOpensInputAndRequestsPauseForIconAndLabel() {
        for (zone in listOf("icon", "label")) {
            reset("RUNNING", "search")
            expand()
            tap(commandZone("edit", zone))
            assertEvents(Event("control", fixture.taskId, "pause"))
            assertTrue(main { fixture.overlay!!.inputActive })
        }
    }

    @Test fun errorRetryCommandRespondsToBothItsIconAndItsLabel() {
        for (zone in listOf("icon", "label")) {
            reset("ERROR", "blocked")
            expand()
            tap(commandZone("retry", zone))
            assertEvents(Event("control", fixture.taskId, "resume"))
        }
    }

    @Test fun pickPrimaryActionKeepsTheCurrentTaskAndInvitationWithMenuClosedOrOpen() {
        for (expanded in listOf(false, true)) {
            reset("HUMAN_WAIT", "pick", listOf("detail" to "查看优惠", "read_offers" to "读取已打开的优惠"))
            if (expanded) expand()
            tap(tagged("handoff-primary"))
            assertEvents(Event("choice", fixture.taskId, "detail", fixture.invitation))
        }
    }

    @Test fun cartPrimaryActionKeepsTheCurrentTaskAndInvitationWithMenuClosedOrOpen() {
        for (expanded in listOf(false, true)) {
            reset("HUMAN_WAIT", "cart_select", listOf("confirm_cart" to "已勾选，开始核价"))
            if (expanded) expand()
            tap(tagged("handoff-primary"))
            assertEvents(Event("choice", fixture.taskId, "confirm_cart", fixture.invitation))
        }
    }

    @Test fun hintDetailsAndSecondarySheetActionRespondToRealTouches() {
        reset("HUMAN_WAIT", "pick", listOf("detail" to "查看优惠", "read_offers" to "读取已打开的优惠"))
        tap(tagged("handoff-details"))
        tap(button("读取已打开的优惠"))
        assertEvents(Event("choice", fixture.taskId, "read_offers", fixture.invitation))
    }

    @Test fun queuedClickFromAnOldTaskOrInvitationCannotActOnItsReplacement() {
        for (newTask in listOf(false, true)) {
            reset("HUMAN_WAIT", "pick", listOf("detail" to "查看优惠"))
            val oldInvitation = fixture.invitation
            // Android posts the bound click after UP. Update the task in the same
            // UI turn, before that posted click is delivered, to expose stale callbacks.
            tap(tagged("handoff-primary"), afterUp = { fixture.rebind(newTask) })
            assertNotEquals(oldInvitation, fixture.invitation)
            assertEvents()
            tap(tagged("handoff-primary"))
            assertEvents(Event("choice", fixture.taskId, "detail", fixture.invitation))
        }
    }

    @Test fun sheetCloseAndStopConfirmationButtonsRespondWithoutStoppingEarly() {
        reset("HUMAN_WAIT", "pick", listOf("detail" to "查看优惠"))
        tap(tagged("handoff-details"))
        tap(button("×"))
        assertNull(main { fixture.manager.views.flatMap(::descendants).filterIsInstance<Button>().firstOrNull { it.text.toString() == "终止任务" } })
        tap(tagged("handoff-details"))
        tap(button("终止任务"))
        assertEvents()
        tap(button("暂不终止"))
        assertEvents()
        tap(button("终止任务"))
        tap(button("确认终止"))
        assertEvents(Event("control", fixture.taskId, "cancel"))
    }

    @Test fun disabledRetryAndCancelledGestureCannotDispatchAnAction() {
        reset("RUNNING", "search")
        expand()
        tap(commandZone("retry", "icon"), mustHandle = false)
        tap(commandZone("retry", "label"), mustHandle = false)
        assertEvents()
        tap(commandZone("state", "label"), cancel = true)
        assertEvents()
    }

    @Test fun touchHarnessExposesTheOldPressedStateBugInsteadOfBypassingIt() {
        val probe = main {
            fixture.overlay?.close()
            var clicks = 0
            val root = FrameLayout(fixture.activity)
            val target = Button(fixture.activity).apply {
                text = "触控回归探针"
                setOnClickListener { clicks++ }
                // The old shared tactile callback cleared pressed before View saw ACTION_UP.
                setOnTouchListener { view, event ->
                    if (event.actionMasked == MotionEvent.ACTION_DOWN) view.isPressed = true
                    if (event.actionMasked in listOf(MotionEvent.ACTION_UP, MotionEvent.ACTION_CANCEL)) view.isPressed = false
                    false
                }
            }
            root.addView(target, FrameLayout.LayoutParams(240, 100))
            fixture.manager.addView(root, WindowManager.LayoutParams(300, 160).apply { x = 40; y = 160 })
            Triple(target, { clicks }, { target.setOnTouchListener(null) })
        }
        awaitReady(probe.first)
        tap(probe.first)
        assertEquals("The old ACTION_UP handler must suppress the framework click", 0, main { probe.second() })
        main { probe.third() }
        tap(probe.first)
        assertEquals("The same attached root and DOWN/UP path must deliver a normal click", 1, main { probe.second() })
    }

    private fun reset(state: String, stage: String, choices: List<Pair<String, String>> = emptyList()) {
        main { fixture.reset(state, stage, choices) }
        instrumentation.waitForIdleSync()
        awaitReady(tagged("orb-icon"))
    }

    private fun expand() {
        tap(tagged("orb-icon"))
        awaitReady(tagged("command:state"))
    }

    private fun commandZone(name: String, zone: String): View = main {
        tagged("command:$name").findViewWithTag<View>(zone)
            ?: throw AssertionError("Missing $name command $zone")
    }.also(::awaitReady)

    private fun tagged(tag: String): View = main {
        fixture.manager.views.flatMap(::descendants).firstOrNull { it.tag == tag }
            ?: throw AssertionError("Missing attached production view with tag $tag")
    }

    private fun button(label: String): View = main {
        fixture.manager.views.flatMap(::descendants).filterIsInstance<Button>().firstOrNull { it.text.toString() == label }
            ?: throw AssertionError("Missing production sheet button $label")
    }.also(::awaitReady)

    private fun awaitReady(view: View) {
        val deadline = SystemClock.uptimeMillis() + 4000
        while (SystemClock.uptimeMillis() < deadline) {
            if (main {
                    val root = fixture.manager.rootFor(view)
                    view.isAttachedToWindow && view.width > 0 && view.height > 0 &&
                        root != null && root.alpha >= .99f && kotlin.math.abs(root.scaleX - 1f) < .01f
                }) return
            SystemClock.sleep(20)
        }
        throw AssertionError("Production view did not finish attaching/animating: ${view.tag}")
    }

    private fun tap(target: View, cancel: Boolean = false, mustHandle: Boolean = true, afterUp: (() -> Unit)? = null) {
        awaitReady(target)
        main { target.requestRectangleOnScreen(Rect(0, 0, target.width, target.height), true) }
        instrumentation.waitForIdleSync()
        val point = main {
            val root = fixture.manager.rootFor(target) ?: throw AssertionError("Target has no attached floating-window root")
            val rect = Rect(0, 0, target.width, target.height)
            if (root !== target) (root as ViewGroup).offsetDescendantRectToMyCoords(target, rect)
            val x = rect.exactCenterX(); val y = rect.exactCenterY()
            assertTrue("Touch must be inside the actual window width", x >= 0 && x < root.width)
            assertTrue("Touch must be inside the actual window height", y >= 0 && y < root.height)
            Triple(root, x, y)
        }
        val downTime = SystemClock.uptimeMillis()
        fun dispatch(action: Int): Boolean = main {
            val event = MotionEvent.obtain(downTime, SystemClock.uptimeMillis(), action, point.second, point.third, 0)
            event.source = InputDevice.SOURCE_TOUCHSCREEN
            try {
                point.first.dispatchTouchEvent(event).also { if (action == MotionEvent.ACTION_UP) afterUp?.invoke() }
            } finally { event.recycle() }
        }
        val down = dispatch(MotionEvent.ACTION_DOWN)
        SystemClock.sleep(32)
        val up = dispatch(if (cancel) MotionEvent.ACTION_CANCEL else MotionEvent.ACTION_UP)
        instrumentation.waitForIdleSync() // View.performClick is normally posted from onTouchEvent.
        if (mustHandle) {
            assertTrue("The production window must receive DOWN", down)
            assertTrue("The production window must receive UP/CANCEL", up)
        }
    }

    private fun assertEvents(vararg expected: Event) = assertEquals(expected.toList(), main { fixture.events.toList() })

    private fun <T> main(block: () -> T): T {
        if (android.os.Looper.myLooper() == android.os.Looper.getMainLooper()) return block()
        val value = AtomicReference<T>()
        instrumentation.runOnMainSync { value.set(block()) }
        return value.get()
    }

    private data class Event(val kind: String, val task: String, val action: String = "", val invitation: String = "")

    private class Fixture(val activity: OverlayTouchFixtureActivity) {
        val manager = AttachedWindowManager(activity.getSystemService(Context.WINDOW_SERVICE) as WindowManager, activity.surface)
        private val service = FixtureAccessibilityService(activity, manager)
        val events = mutableListOf<Event>()
        var overlay: TaskProgressOverlay? = null
        var taskId = ""
        var invitation = ""
        private var currentState = ""
        private var currentStage = ""
        private var currentChoices = emptyList<Pair<String, String>>()

        fun reset(state: String, stage: String, choices: List<Pair<String, String>>) {
            overlay?.close(); manager.clear(); events.clear()
            taskId = "touch-task-${UUID.randomUUID()}"; invitation = "touch-invitation-${UUID.randomUUID()}"
            overlay = TaskProgressOverlay(service,
                onControl = { task, action -> events.add(Event("control", task, action)) },
                onOpen = { task -> events.add(Event("open", task)) },
                onChoice = { task, handoff, choice -> events.add(Event("choice", task, choice, handoff)) },
                onMessage = { task, request, text -> events.add(Event("message", task, text, request)) })
            currentState = state; currentStage = stage; currentChoices = choices
            updateStatus()
        }

        fun rebind(newTask: Boolean) {
            if (newTask) taskId = "touch-task-${UUID.randomUUID()}"
            invitation = "touch-invitation-${UUID.randomUUID()}"
            updateStatus()
        }

        private fun updateStatus() {
            val state = currentState; val stage = currentStage; val choices = currentChoices
            val task = JSONObject().put("id", taskId).put("status", state).put("guided", true)
                .put("stage", stage).put("step", if (stage == "cart_select") 6 else 3).put("platform", "JD")
            if (choices.isNotEmpty()) task.put("manual_request", JSONObject().put("id", invitation).put("type", "guided_shop")
                .put("title", if (stage == "cart_select") "请准备本次核价商品" else "选择你要买的商品")
                .put("buttons", JSONArray(choices.map { (id, label) -> JSONObject().put("id", id).put("label", label) })))
            overlay!!.update(JSONObject().put("task", task), true)
        }
    }

    /** Instantiated only as a Context; Android never registers or starts this service. */
    private class FixtureAccessibilityService(context: Context, private val windows: WindowManager) : AccessibilityService() {
        init { attachBaseContext(context) }
        override fun getSystemService(name: String): Any? = if (name == Context.WINDOW_SERVICE) windows else super.getSystemService(name)
        override fun getSharedPreferences(name: String, mode: Int): SharedPreferences =
            super.getSharedPreferences("overlay-touch-test-$name", mode)
        override fun onAccessibilityEvent(event: AccessibilityEvent?) = Unit
        override fun onInterrupt() = Unit
    }

    /** Only window attachment is adapted. Production child views, listeners and hit testing are unchanged. */
    private class AttachedWindowManager(private val actual: WindowManager, private val surface: FrameLayout) : WindowManager by actual {
        val views = mutableListOf<View>()
        override fun addView(view: View, params: ViewGroup.LayoutParams) {
            surface.addView(view, layout(params)); views.add(view)
        }
        override fun updateViewLayout(view: View, params: ViewGroup.LayoutParams) { view.layoutParams = layout(params) }
        override fun removeView(view: View) { surface.removeView(view); views.remove(view) }
        override fun removeViewImmediate(view: View) = removeView(view)
        fun clear() { views.toList().forEach(::removeView) }
        fun rootFor(view: View): View? {
            var current: View? = view
            while (current != null) {
                if (current in views) return current
                current = current.parent as? View
            }
            return null
        }
        private fun layout(params: ViewGroup.LayoutParams) = (params as WindowManager.LayoutParams).let {
            FrameLayout.LayoutParams(it.width, it.height, Gravity.TOP or Gravity.LEFT).apply { leftMargin = it.x; topMargin = it.y }
        }
    }

    companion object {
        private fun descendants(root: View): List<View> = listOf(root) +
            if (root is ViewGroup) (0 until root.childCount).flatMap { descendants(root.getChildAt(it)) } else emptyList()
    }
}
