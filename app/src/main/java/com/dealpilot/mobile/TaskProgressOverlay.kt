package com.dealpilot.mobile

import android.accessibilityservice.AccessibilityService
import android.animation.ValueAnimator
import android.content.Context
import android.content.res.ColorStateList
import android.graphics.PixelFormat
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.RippleDrawable
import android.os.Handler
import android.os.Looper
import android.text.Editable
import android.text.TextWatcher
import android.view.Gravity
import android.view.MotionEvent
import android.view.View
import android.view.ViewConfiguration
import android.view.WindowInsets
import android.view.WindowManager
import android.view.animation.OvershootInterpolator
import android.view.inputmethod.InputMethodManager
import android.widget.Button
import android.widget.EditText
import android.widget.FrameLayout
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import org.json.JSONArray
import org.json.JSONObject
import kotlin.math.abs
import kotlin.math.min

/** Small logo-blue controls preserve the server-issued handoffs from the original card. */
internal class TaskProgressOverlay(
    private val service: AccessibilityService,
    private val onControl: (String, String) -> Unit,
    private val onOpen: (String) -> Unit,
    private val onChoice: (String, String, String) -> Unit,
    private val onMessage: (String, String, String) -> Unit,
    private val onRetry: (String, String) -> Unit
) {
    private data class FloatingWindow(val view: View, val params: WindowManager.LayoutParams, var attached: Boolean = false, var signature: String = "")
    private val manager = service.getSystemService(Context.WINDOW_SERVICE) as WindowManager
    private val preferences = service.getSharedPreferences("task-overlay", Context.MODE_PRIVATE)
    private val visibility = OverlayVisibility(preferences.getString("hidden_task_id", null))
    private val handler = Handler(Looper.getMainLooper())
    private val windows = linkedMapOf<String, FloatingWindow>()
    private val animations = mutableListOf<ValueAnimator>()
    private var generation = 0
    private var progress: OverlayProgress? = null
    private var taskStatus = ""
    private val drafts = linkedMapOf<String, String>()
    private var viewportSize = 0 to 0
    private var mainBox = OverlayOrbLayout.Box(0, 0, 0, 0)
    private var positionReady = false
    private var menuOpen = false
    private var sheet: String? = null
    private var manual = false
    private var pending: String? = null
    private var pendingControl: String? = null
    private var feedback = ""
    private var editorOpen = false
    private var editor: EditText? = null
    private var editorNotice: TextView? = null
    private var sendButton: Button? = null
    private var draftState = OverlayMessageDraft()
    private var draft: String
        get() = draftState.text
        set(value) { draftState.text = value }
    private val messageRequest: String? get() = draftState.requestId.takeIf { draftState.sending }
    private var messageError = ""
    private var editorTask: String? = null
    private var pauseFailed = false
    private val removedIds = linkedSetOf<Int>()
    val inputActive: Boolean get() = editorOpen
    val removedWindowIds: Set<Int> get() = removedIds.toSet()
    var removedWindowId: Int? = null
        private set

    fun diagnostics() = JSONObject().put("attached", windows.values.any { it.attached })
        .put("suppressed", visibility.suppressed).put("removedWindowId", removedWindowId)
        .put("removedWindowIds", JSONArray(removedIds.toList()))
        .put("viewAttached", windows.values.any { it.view.isAttachedToWindow })
        .put("windowCount", windows.values.count { it.attached }).put("inputActive", inputActive)
        .put("menuOpen", menuOpen).put("inputPending", messageRequest != null)

    fun update(status: JSONObject, foregroundAllowed: Boolean) {
        val next = OverlayProgress.from(status)
        if (editorOpen && !foregroundAllowed) finishEditor(clearDraft = false)
        val changedTask = progress?.taskId != next?.taskId
        val checkpoint = changedTask || progress?.invitation != next?.invitation || progress?.state != next?.state || progress?.retryToken != next?.retryToken
        val bounds = manager.currentWindowMetrics.bounds
        val size = bounds.width() to bounds.height()
        val resized = viewportSize != size
        val changed = next != progress || resized
        if (changedTask) {
            finishEditor(clearDraft = false); closeMenu(false); sheet = null; positionReady = false
        }
        if (checkpoint) { pending = null; pendingControl = null; feedback = ""; manual = false; if (!editorOpen) { closeMenu(false); sheet = null } }
        progress = next; taskStatus=status.optJSONObject("task")?.optString("status").orEmpty(); viewportSize = size
        visibility.update(next?.taskId, foregroundAllowed)
        if (next == null) { finishEditor(clearDraft = false); sheet = null; menuOpen = false; removeAll(); return }
        if (resized || !positionReady) positionOrb(resized)
        if (changed) render()
        sync()
    }

    fun hide() { visibility.hide(); preferences.edit().putString("hidden_task_id", visibility.hiddenTaskId).apply(); closeMenu(false); sync() }
    fun show() { visibility.show(); preferences.edit().remove("hidden_task_id").apply(); sync() }
    fun acceptsRetryReply(taskId: String, token: String) = progress?.taskId == taskId && pendingControl == "retry:$token"
    fun retryFailed(taskId: String, token: String) { if (acceptsRetryReply(taskId, token)) choiceFailed(taskId) }
    fun suppress() { visibility.suppress(); sync() }
    fun restore(foregroundAllowed: Boolean) { if (!foregroundAllowed && editorOpen) finishEditor(false); visibility.update(progress?.taskId, foregroundAllowed); visibility.restore(); sync() }
    fun close() { visibility.update(null, false); finishEditor(clearDraft = false); menuOpen = false; sheet = null; removeAll(); windows.clear(); drafts.clear(); progress = null }
    fun choiceFailed(taskId: String? = null) {
        if (taskId != null && taskId != progress?.taskId) return
        pending = null; pendingControl = null
        if (editorOpen) { pauseFailed = !editingStopped(); messageError = "暂停未完成，请重试；输入内容已保留。"; updateEditor() }
        else { feedback = "操作未完成，请重试或回 DP 查看。"; sheet = "guidance"; render(); sync() }
    }
    fun messageAccepted(taskId: String, requestId: String) {
        val active = editorOpen && editorTask == taskId && progress?.taskId == taskId
        val state = if (active) draftState else loadDraft(taskId)
        if (!state.accept(requestId)) return
        saveDraft(taskId, state)
        if (active && state.text.isBlank()) { finishEditor(clearDraft = true); render(); sync(); onOpen(taskId) }
        else if (active) {
            messageError="";updateEditor()
            if(!editingStopped()&&pendingControl==null){pendingControl="pause";onControl(taskId,"pause")}
        }
    }
    fun messageFailed(taskId: String, requestId: String, message: String) {
        val active = editorOpen && editorTask == taskId && progress?.taskId == taskId
        val state = if (active) draftState else loadDraft(taskId)
        if (!state.fail(requestId)) return
        saveDraft(taskId, state)
        if (active) { messageError = message.ifBlank { "发送未完成，内容已保留，请重试。" }; updateEditor() }
    }
    private fun editingStopped() = taskStatus in setOf("PAUSED", "ERROR")
    private fun loadDraft(taskId: String) = OverlayMessageDraft.restore(drafts[taskId])
    private fun saveDraft(taskId: String, state: OverlayMessageDraft = draftState) {
        drafts[taskId]=state.json()
        while(drafts.size>20)drafts.remove(drafts.keys.first())
    }

    private fun positionOrb(resized: Boolean) {
        val (w, h) = viewportSize
        val size = dp(60)
        val right = !positionReady || mainBox.x + mainBox.width / 2 >= w / 2
        val x = if (right) w - size - dp(8) else dp(8)
        val y = if (!positionReady) (h * .66f).toInt() else mainBox.y
        mainBox = safeOrb(x, y)
        positionReady = true
        if (resized) { closeMenu(false); remove("sheet"); remove("editor") }
    }
    private fun sync() {
        if (!visibility.visible || progress == null) { removeAll(); return }
        if (windows.isEmpty()) render()
        windows.values.toList().forEach { window ->
            if (!window.attached) runCatching { manager.addView(window.view, window.params); window.attached = true }
        }
        if (editorOpen) editor?.let { field -> if (field.isAttachedToWindow && !field.hasFocus()) field.requestFocus() }
    }
    private fun render() {
        val value = progress ?: return
        val guidance = value.guidance ?: return
        if (!visibility.visible) return
        ensureOrb()
        val orb = windows["orb"]!!.view.findViewWithTag<OverlayOrbIconView>("orb-icon")
        val ui = OverlayUiState.from(value, taskStatus)
        orb.icon = ui.icon
        orb.notice = ui.notice && !menuOpen
        orb.motionVisible = taskStatus != "ERROR" && !ui.canRetry
        orb.spinning = ui.busy
        orb.contentDescription = "${guidance.title}，点按展开任务操作，长按打开终止与隐藏选项，拖动可移动"
        if (menuOpen) renderCommands()
        if (sheet == null) remove("sheet")
        if (editorOpen) { remove("hint"); remove("sheet"); ensureEditor(); updateEditor() }
        else if (sheet != null) { remove("hint"); renderSheet() }
        else if (ui.needsHandoff) ensureHint()
        else remove("hint")
    }
    private fun makeWindow(key: String, view: View, box: OverlayOrbLayout.Box, focusable: Boolean = false): FloatingWindow {
        val flags = WindowManager.LayoutParams.FLAG_NOT_TOUCH_MODAL or
            (if (focusable) 0 else WindowManager.LayoutParams.FLAG_NOT_FOCUSABLE)
        val params = WindowManager.LayoutParams(box.width, box.height,
            WindowManager.LayoutParams.TYPE_ACCESSIBILITY_OVERLAY, flags, PixelFormat.TRANSLUCENT).apply {
            gravity = Gravity.TOP or Gravity.LEFT; x = box.x; y = box.y
            title = "DealPilot ${if (key == "editor") "需求输入" else "任务指引"}"
            if (focusable) softInputMode = WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE or WindowManager.LayoutParams.SOFT_INPUT_STATE_ALWAYS_VISIBLE
        }
        return FloatingWindow(view, params).also { windows[key] = it }
    }
    private fun remove(key: String) {
        val window = windows.remove(key) ?: return
        if (window.attached) {
            window.view.createAccessibilityNodeInfo()?.windowId?.takeIf { it >= 0 }?.let { removedIds.add(it); removedWindowId = it }
            runCatching { manager.removeViewImmediate(window.view) }; window.attached = false
        }
        if (key == "editor") { editor = null; editorNotice = null; sendButton = null }
    }
    private fun removeAll() {
        generation++; animations.forEach { it.cancel() }; animations.clear()
        if (windows.values.any { it.attached }) removedIds.clear()
        windows.keys.toList().forEach(::remove)
        // Nested screenshot leases preserve the editor state and draft, but no overlay window remains.
    }
    private fun move(window: FloatingWindow, x: Int, y: Int) {
        window.params.x = x; window.params.y = y
        if (window.attached) runCatching { manager.updateViewLayout(window.view, window.params) }
    }
    private fun ensureOrb() {
        if (windows["orb"] == null) {
            val root = FrameLayout(service)
            val icon = OverlayOrbIconView(service).apply { tag = "orb-icon"; mainOrb = true; isClickable = true; isFocusable = true }
            root.addView(icon, FrameLayout.LayoutParams(dp(70), dp(70), Gravity.CENTER))
            makeWindow("orb", root, mainBox)
            icon.setOnClickListener { if (!editorOpen) { if (menuOpen) closeMenu() else openMenu() } }
            icon.setOnLongClickListener {
                if(editorOpen || !visibility.visible) false else {
                    closeMenu(false);manual=false;sheet="guidance";render();sync();true
                }
            }
            var sx = 0; var sy = 0; var dx = 0f; var dy = 0f; var moving = false;var longPressed=false
            val longPress=Runnable { if(!moving&&icon.isPressed&&icon.isAttachedToWindow&&visibility.visible)longPressed=icon.performLongClick() }
            val slop = ViewConfiguration.get(service).scaledTouchSlop
            icon.setOnTouchListener { view, event ->
                when (event.actionMasked) {
                    MotionEvent.ACTION_DOWN -> { sx=mainBox.x;sy=mainBox.y;dx=event.rawX;dy=event.rawY;moving=false;longPressed=false;press(view,true);handler.removeCallbacks(longPress);handler.postDelayed(longPress,ViewConfiguration.getLongPressTimeout().toLong());true }
                    MotionEvent.ACTION_MOVE -> {
                        val mx=event.rawX-dx; val my=event.rawY-dy
                        if (abs(mx)>slop || abs(my)>slop) { handler.removeCallbacks(longPress);if (!moving) { closeMenu(false); sheet=null;remove("sheet");remove("hint") };moving=true;press(view,false) }
                        if (moving) {
                            mainBox=safeOrb(sx+mx.toInt(),sy+my.toInt())
                            windows["orb"]?.let { move(it,mainBox.x,mainBox.y) }
                        };true
                    }
                    MotionEvent.ACTION_UP -> { handler.removeCallbacks(longPress);press(view,false);if(moving){snapToEdge();render();sync()}else if(!longPressed)view.performClick();true }
                    MotionEvent.ACTION_CANCEL -> { handler.removeCallbacks(longPress);press(view,false);if(moving){snapToEdge();render();sync()};true }
                    else -> false
                }
            }
        }
        windows["orb"]?.let { move(it,mainBox.x,mainBox.y) }
    }
    private fun safeOrb(x: Int, y: Int): OverlayOrbLayout.Box {
        val size=dp(76)
        return OverlayOrbLayout.clamp(x,y,size,size,viewportSize.first,viewportSize.second,dp(8)).let {
            it.copy(y=it.y.coerceIn(dp(24),(viewportSize.second-size-dp(24)).coerceAtLeast(dp(24))))
        }
    }
    private fun snapToEdge() {
        val x = if(mainBox.x+mainBox.width/2<viewportSize.first/2) dp(8) else viewportSize.first-mainBox.width-dp(8)
        mainBox=safeOrb(x,mainBox.y)
        windows["orb"]?.let { move(it,mainBox.x,mainBox.y) }
    }
    private fun openMenu() {
        if (progress == null || editorOpen) return
        sheet=null;remove("sheet");menuOpen=true;generation++
        animations.forEach { it.cancel() };animations.clear()
        renderCommands();render();sync()
        windows["orb"]?.view?.findViewWithTag<OverlayOrbIconView>("orb-icon")?.let { icon ->
            icon.rotation=0f
        }
        val token=generation
        commandBoxes().forEachIndexed { index, box ->
            windows["command$index"]?.let { animateWindow(it,box,true,index,token) }
        }
    }
    private fun closeMenu(animated: Boolean = true) {
        if (!menuOpen && windows.keys.none { it.startsWith("command") }) return
        menuOpen=false;generation++;animations.forEach { it.cancel() };animations.clear()
        val token=generation
        val controls=windows.filterKeys { it.startsWith("command") }.toList()
        controls.forEach { (_, window) -> window.view.isEnabled=false;window.view.findViewWithTag<OverlayOrbIconView>("icon")?.isEnabled=false }
        if(animated && ValueAnimator.areAnimatorsEnabled() && visibility.visible) {
            controls.forEachIndexed { index,(_,win)->animateWindow(win,OverlayOrbLayout.Box(win.params.x,win.params.y,win.params.width,win.params.height),false,index,token) }
            handler.postDelayed({if(token==generation&&!menuOpen){controls.forEach { (key,_) -> remove(key) };render();sync()}},230)
        } else controls.forEach { (key,_) -> remove(key) }
        windows["orb"]?.view?.findViewWithTag<OverlayOrbIconView>("orb-icon")?.apply {
            rotation=0f
            icon=progress?.let { OverlayUiState.from(it,taskStatus).icon } ?: "spark"
        }
    }
    private fun animateWindow(window: FloatingWindow, target: OverlayOrbLayout.Box, opening: Boolean, index: Int, token: Int) {
        val ox=mainBox.x+mainBox.width/2-target.width/2;val oy=mainBox.y+mainBox.height/2-target.height/2
        if (!ValueAnimator.areAnimatorsEnabled()) { move(window,target.x,target.y);window.view.alpha=1f;return }
        val animator=ValueAnimator.ofFloat(0f,1f).apply {
            duration=if(opening)260L else 170L;startDelay=if(opening)index*28L else 0L
            interpolator=if(opening)OvershootInterpolator(.55f) else android.view.animation.AccelerateInterpolator()
            addUpdateListener { value -> if(token==generation&&window.attached) {
                val t=value.animatedValue as Float;val f=if(opening)t else 1f-t
                move(window,(ox+(target.x-ox)*f).toInt(),(oy+(target.y-oy)*f).toInt())
                window.view.alpha=f.coerceIn(0f,1f);window.view.scaleX=.45f+.55f*f;window.view.scaleY=.45f+.55f*f
            } }
        }
        if(opening){window.view.alpha=0f;move(window,ox,oy)}
        animations.add(animator);animator.start()
    }
    private fun renderCommands() {
        val value=progress?:return
        val ui=OverlayUiState.from(value,taskStatus)
        val waiting=pending!=null||pendingControl!=null
        val choices=mutableListOf(Triple(if(ui.pauseAction=="resume")"play" else "pause",ui.pauseLabel,!waiting&&ui.pauseAction!=null),
            Triple("home","返回 DP",true),Triple("edit","修改",messageRequest==null))
        if(ui.canRetry)choices.add(Triple("retry","重试",!waiting))
        else remove("command3")
        val boxes=commandBoxes()
        val names=listOf("state","home","edit","retry")
        choices.forEachIndexed { index,(iconName,label,enabled)->
            val key="command$index"
            if(windows[key]==null){
                val col=LinearLayout(service).apply {
                    tag="command:${names[index]}";orientation=LinearLayout.VERTICAL;gravity=Gravity.CENTER_HORIZONTAL
                    setPadding(0,dp(2),0,0);isClickable=true;isFocusable=true;importantForAccessibility=View.IMPORTANT_FOR_ACCESSIBILITY_YES
                }
                val icon=OverlayOrbIconView(service).apply { tag="icon";isClickable=false;isFocusable=false;importantForAccessibility=View.IMPORTANT_FOR_ACCESSIBILITY_NO }
                val bubble=LinearLayout(service).apply {
                    orientation=LinearLayout.VERTICAL;gravity=Gravity.CENTER
                    background=surface(0xFFFFFFFF.toInt(),27)
                    elevation=dp(3).toFloat()
                }
                col.addView(bubble,LinearLayout.LayoutParams(dp(54),dp(54)))
                bubble.addView(icon,LinearLayout.LayoutParams(dp(30),dp(30)))
                bubble.addView(text(label,10f,INK).apply {
                    tag="label";gravity=Gravity.CENTER;typeface=Typeface.create("sans-serif-medium",Typeface.NORMAL)
                    background=surface(0xFFFFFFFF.toInt(),8);setPadding(dp(4),0,dp(4),0);importantForAccessibility=View.IMPORTANT_FOR_ACCESSIBILITY_NO
                },LinearLayout.LayoutParams(-1,dp(17)))
                makeWindow(key,col,boxes[index]);tactile(col)
            }
            windows[key]?.view?.apply {
                isEnabled=enabled
                contentDescription=if(index==3)"重试当前失败步骤" else label
                findViewWithTag<OverlayOrbIconView>("icon").apply { icon=iconName;isEnabled=enabled }
                findViewWithTag<TextView>("label").apply { text=label;setTextColor(if(enabled)INK else DISABLED) }
                alpha=1f
                setOnClickListener {
                    if(progress?.taskId!=value.taskId)return@setOnClickListener
                    when(index){
                        0->ui.pauseAction?.let { control(it,value.taskId) }
                        1->openDP(value.taskId)
                        2->openEditor(value.taskId)
                        3->retry(value.taskId,value.retryToken)
                    }
                }
            }
        }
    }
    private fun ensureHint() {
        val value=progress?:return;val g=value.guidance?:return
        val first=value.primaryChoice(false)
        val waiting=pending!=null||pendingControl!=null
        val ui=OverlayUiState.from(value,taskStatus)
        val label=if(waiting)"正在处理…" else first?.second ?: if(ui.canRetry)"重试这一步" else "回 DP 处理"
        val width=min(dp(252),viewportSize.first-dp(24))
        val signature=listOf(value.taskId,value.invitation,value.retryToken,g.title,first,label,waiting,mainBox,menuOpen,viewportSize).joinToString("|")
        if(windows["hint"]?.signature==signature)return
        val panel=LinearLayout(service).apply {
            orientation=LinearLayout.VERTICAL;setPadding(dp(12),dp(7),dp(12),dp(10));background=surface(0xFFFFFFFF.toInt(),18)
        }
        val row=LinearLayout(service).apply { gravity=Gravity.CENTER_VERTICAL }
        row.addView(text(g.title,12f,INK).apply {maxLines=2;typeface=Typeface.create("sans-serif-medium",Typeface.NORMAL)},LinearLayout.LayoutParams(0,-2,1f))
        row.addView(button("详情") {
            if(progress?.taskId==value.taskId&&progress?.invitation==value.invitation){manual=false;sheet="guidance";closeMenu(false);render();sync()}
        }.apply {tag="handoff-details";textSize=11f;contentDescription="查看当前指引和所有任务选项";setPadding(dp(4),0,dp(4),0)},LinearLayout.LayoutParams(dp(44),dp(44)))
        panel.addView(row)
        panel.addView(button(label,primary=true){
            when {first!=null->sendChoice(value.taskId,value.invitation,first.first,value.retryToken)
                ui.canRetry->retry(value.taskId,value.retryToken)
                else->openDP(value.taskId)}
        }.apply {tag="handoff-primary";isEnabled=!waiting;contentDescription=label},LinearLayout.LayoutParams(-1,dp(44)))
        val height=measureHeight(panel,width,dp(152))
        val box=handoffBox(width,height)
        remove("hint");makeWindow("hint",panel,box).signature=signature
    }
    private fun handoffBox(width:Int,height:Int)=OverlayHandoffLayout.place(width,height,viewportSize.first,viewportSize.second,mainBox,
        if(menuOpen)commandBoxes()else emptyList(),density())
    private fun commandBoxes() = OverlayOrbLayout.commands(mainBox,viewportSize.first,viewportSize.second,density(),
        if(progress?.let { OverlayUiState.from(it,taskStatus).canRetry }==true)4 else 3)
    private fun retry(expectedTask: String, expectedToken: String) {
        val value=progress?:return
        if(value.taskId!=expectedTask||value.retryToken!=expectedToken||pendingControl!=null||pending!=null||
            !OverlayUiState.from(value,taskStatus).canRetry)return
        pendingControl="retry:$expectedToken";feedback="";sheet=null;manual=false;closeMenu(false)
        render();sync();onRetry(value.taskId,expectedToken)
    }
    private fun control(action: String, expectedTask: String) {
        val value=progress?:return;if(value.taskId!=expectedTask||pendingControl!=null)return
        pendingControl=action;feedback="";closeMenu(false);if(action=="cancel")sheet=null
        render();sync();onControl(value.taskId,action)
    }
    private fun sendChoice(expectedTask:String,expectedInvitation:String,choice:String,expectedRetryToken:String="") {
        val value=progress?:return
        if(value.taskId!=expectedTask||value.invitation!=expectedInvitation||value.invitation.isBlank()||pending!=null||pendingControl!=null||value.choices.none{it.first==choice})return
        // Every visible spelling of this failure retry uses one attempt-bound
        // command. Normal handoffs keep their original choice protocol.
        if(value.retryChoice==choice&&OverlayUiState.from(value,taskStatus).canRetry){
            retry(expectedTask,expectedRetryToken)
            return
        }
        pending=value.invitation;feedback="";sheet=null;manual=false;closeMenu(false);render();sync();onChoice(value.taskId,value.invitation,choice)
    }
    private fun openDP(expectedTask:String){val id=progress?.taskId?:return;if(id!=expectedTask)return;closeMenu(false);sheet=null;if(editorOpen&&messageRequest==null)finishEditor(false);onOpen(id)}
    private fun renderSheet() {
        val value=progress?:return;val g=value.guidance?:return
        val signature=listOf(value.taskId,sheet,manual,g.title,g.instruction,g.manualInstruction,value.invitation,value.retryToken,value.choices,pending,pendingControl,feedback,viewportSize).joinToString("|")
        if(windows["sheet"]?.signature==signature)return
        val previousScroll=(windows["sheet"]?.view as? ScrollView)?.scrollY?:0
        remove("sheet")
        val body=LinearLayout(service).apply {orientation=LinearLayout.VERTICAL;setPadding(dp(20),dp(15),dp(20),dp(18));background=surface(0xF7FFFFFF.toInt(),24)}
        val header=LinearLayout(service).apply {gravity=Gravity.CENTER_VERTICAL}
        header.addView(text(if(sheet=="stop")"终止这次任务？" else if(manual)"由你准备当前页面" else g.title,17f,INK),LinearLayout.LayoutParams(0,-2,1f))
        header.addView(button("×"){sheet=null;render();sync()}.apply {textSize=23f},LinearLayout.LayoutParams(dp(44),dp(44)))
        body.addView(header)
        body.addView(text(if(sheet=="stop")"停止后不再继续操作，已有结果与截图会保留。" else if(manual)g.manualInstruction else g.instruction,13f,MUTED).apply {setPadding(0,dp(7),0,dp(12))})
        val waiting=pending!=null||pendingControl!=null
        if(feedback.isNotBlank())body.addView(text(feedback,12f,MUTED))
        if(sheet=="stop"){
            body.addView(button(if(pendingControl=="cancel")"正在终止…" else "确认终止",primary=true){control("cancel",value.taskId)}.apply {isEnabled=pendingControl==null})
            body.addView(button("暂不终止"){sheet="guidance";render();sync()})
        } else {
            val first=value.primaryChoice(manual)
            // Keep every server-issued handoff action; unfamiliar requests always retain a DP escape route.
            if(first!=null)body.addView(button(if(waiting)"处理中…" else first.second,primary=true){sendChoice(value.taskId,value.invitation,first.first,value.retryToken)}.apply {isEnabled=!waiting})
            value.choices.filter{it.first!=first?.first}.forEach{(id,label)->body.addView(button(label){sendChoice(value.taskId,value.invitation,id,value.retryToken)}.apply{isEnabled=!waiting})}
            if(first==null&&OverlayUiState.from(value,taskStatus).canRetry)body.addView(button("重试这一步",primary=true){retry(value.taskId,value.retryToken)}.apply{isEnabled=!waiting})
            else if(first==null&&taskStatus=="PAUSED")body.addView(button("恢复任务",primary=true){control("resume",value.taskId)}.apply{isEnabled=!waiting})
            if(g.failed&&!manual)body.addView(button("我来手动处理"){manual=true;render();sync()})
            body.addView(button("回 DP 查看"){openDP(value.taskId)})
            if(g.canStop)body.addView(button("终止任务"){sheet="stop";render();sync()}.apply{isEnabled=pendingControl!="cancel"})
            body.addView(button("隐藏悬浮球"){sheet=null;hide()})
        }
        val scroll=ScrollView(service).apply {addView(body);isFillViewport=false}
        val width=min(dp(366),viewportSize.first-dp(24))
        val height=measureHeight(scroll,width,(viewportSize.second*.7f).toInt())
        makeWindow("sheet",scroll,OverlayOrbLayout.Box((viewportSize.first-width)/2,viewportSize.second-height-dp(24),width,height)).signature=signature
        scroll.post { scroll.scrollTo(0,previousScroll) }
    }
    private fun openEditor(expectedTask:String) {
        val value=progress?:return;if(value.taskId!=expectedTask||editorOpen)return
        closeMenu(false);sheet=null;remove("sheet");remove("hint")
        editorOpen=true;editorTask=value.taskId;draftState=loadDraft(value.taskId);messageError="";pauseFailed=false
        render();sync()
        if(!editingStopped()) {pendingControl="pause";onControl(value.taskId,"pause")}
        editor?.post {editor?.requestFocus();(service.getSystemService(Context.INPUT_METHOD_SERVICE) as InputMethodManager).showSoftInput(editor,InputMethodManager.SHOW_IMPLICIT)}
        updateEditor()
    }
    private fun ensureEditor() {
        val expectedTask=editorTask?:return
        if(windows["editor"]!=null)return
        val col=LinearLayout(service).apply {orientation=LinearLayout.VERTICAL;setPadding(dp(18),dp(12),dp(18),dp(14));background=surface(0xFAFFFFFF.toInt(),24)}
        val row=LinearLayout(service).apply{gravity=Gravity.CENTER_VERTICAL}
        row.addView(text("修改这次需求",17f,INK),LinearLayout.LayoutParams(0,-2,1f))
        row.addView(button("×"){if(editorTask==expectedTask&&messageRequest==null){finishEditor(false);render();sync()}}.apply{contentDescription="关闭输入，任务保持暂停";textSize=23f},LinearLayout.LayoutParams(dp(44),dp(44)))
        col.addView(row)
        editorNotice=text("正在暂停原任务…",12f,MUTED).also{col.addView(it)}
        editor=EditText(service).apply {
            hint="补充条件，或告诉我接下来怎么做…";textSize=15f;setTextColor(INK);setHintTextColor(DISABLED)
            setText(draft);minLines=2;maxLines=4;gravity=Gravity.TOP;setPadding(dp(12),dp(12),dp(12),dp(12))
            background=surface(0xFFF3F3F3.toInt(),14);inputType=android.text.InputType.TYPE_CLASS_TEXT or android.text.InputType.TYPE_TEXT_FLAG_MULTI_LINE or android.text.InputType.TYPE_TEXT_FLAG_CAP_SENTENCES
            addTextChangedListener(object:TextWatcher{override fun beforeTextChanged(s:CharSequence?,start:Int,count:Int,after:Int){};override fun onTextChanged(s:CharSequence?,start:Int,before:Int,count:Int){draft=s?.toString().orEmpty();editorTask?.let { saveDraft(it) };updateEditor()};override fun afterTextChanged(s:Editable?){}})
        }.also{col.addView(it,LinearLayout.LayoutParams(-1,dp(106)).apply{topMargin=dp(12);bottomMargin=dp(10)})}
        sendButton=button("发送",primary=true){submitMessage(expectedTask)}.also{col.addView(it,LinearLayout.LayoutParams(-1,dp(46)))}
        val width=min(dp(430),viewportSize.first-dp(24));val height=measureHeight(col,width,viewportSize.second-dp(80))
        val paramsBox=OverlayOrbLayout.Box((viewportSize.first-width)/2,viewportSize.second-height-dp(24),width,height)
        val win=makeWindow("editor",col,paramsBox,true)
        // Only this bottom sheet owns focus. The rest of the screen remains outside its touch rectangle.
        col.setOnApplyWindowInsetsListener { _,insets ->
            val ime=insets.getInsets(WindowInsets.Type.ime()).bottom
            val navigation=insets.getInsets(WindowInsets.Type.navigationBars()).bottom
            val bottom=maxOf(dp(12),if(insets.isVisible(WindowInsets.Type.ime()))ime else navigation)
            val y=(viewportSize.second-height-bottom).coerceAtLeast(dp(24))
            if(win.params.y!=y)move(win,win.params.x,y)
            insets
        }
        col.addOnAttachStateChangeListener(object:View.OnAttachStateChangeListener{
            override fun onViewAttachedToWindow(v:View){v.requestApplyInsets();editor?.requestFocus();editor?.postDelayed({if(editorOpen&&visibility.visible)(service.getSystemService(Context.INPUT_METHOD_SERVICE)as InputMethodManager).showSoftInput(editor,InputMethodManager.SHOW_IMPLICIT)},120)}
            override fun onViewDetachedFromWindow(v:View){}
        })
    }
    private fun updateEditor() {
        if(!editorOpen)return
        val paused=editingStopped()
        editorNotice?.text=when{messageRequest!=null->"正在提交，豆包将结合最近对话理解你的要求…";messageError.isNotBlank()->messageError;draftState.retriesSameSubmission->"上次提交尚待确认，可重试确认；内容不会重复提交。";paused->"原任务已暂停 · 发送后理解是继续、修改还是新需求";else->"正在暂停原任务，完成后可发送…"}
        editor?.isEnabled=messageRequest==null
        sendButton?.apply {
            text=when{messageRequest!=null->"正在提交…";pauseFailed&&!paused->"重试暂停";draftState.retriesSameSubmission->"重试确认";!paused->"等待暂停…";messageError.isNotBlank()->"重新发送";else->"发送"}
            isEnabled=messageRequest==null&&(pauseFailed&&!paused||draftState.canSubmit(paused))
        }
    }
    private fun submitMessage(expectedTask:String) {
        val value=progress?:return
        if(value.taskId!=expectedTask||editorTask!=expectedTask)return
        if(pauseFailed&&!editingStopped()&&!draftState.retriesSameSubmission){pauseFailed=false;messageError="";pendingControl="pause";updateEditor();onControl(value.taskId,"pause");return}
        if(!editorOpen||editorTask!=value.taskId)return
        val request=draftState.begin(editingStopped())?:return
        messageError="";saveDraft(value.taskId);updateEditor();onMessage(value.taskId,request,draftState.submittedText)
    }
    private fun finishEditor(clearDraft:Boolean) {
        editor?.windowToken?.let{(service.getSystemService(Context.INPUT_METHOD_SERVICE)as InputMethodManager).hideSoftInputFromWindow(it,0)}
        editorTask?.let { id -> if(clearDraft)drafts.remove(id) else saveDraft(id) }
        editorOpen=false;draftState=OverlayMessageDraft();editorTask=null;messageError="";pauseFailed=false
        remove("editor")
    }
    private fun measureHeight(view:View,width:Int,limit:Int):Int{view.measure(View.MeasureSpec.makeMeasureSpec(width,View.MeasureSpec.EXACTLY),View.MeasureSpec.makeMeasureSpec(limit,View.MeasureSpec.AT_MOST));return view.measuredHeight.coerceAtMost(limit)}
    private fun press(view:View,down:Boolean){view.animate().cancel();if(ValueAnimator.areAnimatorsEnabled())view.animate().scaleX(if(down).88f else 1f).scaleY(if(down).88f else 1f).setDuration(if(down)80L else 230L).setInterpolator(OvershootInterpolator(.8f)).start()else{view.scaleX=1f;view.scaleY=1f};view.isPressed=down}
    private fun tactile(view:View)=OverlayTouchFeedback.attach(view)
    private fun text(value:String,size:Float,color:Int)=TextView(service).apply{text=value;textSize=size;setTextColor(color);setLineSpacing(dp(3).toFloat(),1f);typeface=Typeface.create("sans-serif",Typeface.NORMAL)}
    private fun button(label:String,primary:Boolean=false,action:()->Unit)=Button(service).apply{
        text=label;textSize=13f;isAllCaps=false;minimumHeight=dp(44);minHeight=dp(44);minimumWidth=0;minWidth=0;setPadding(dp(12),dp(7),dp(12),dp(7))
        setTextColor(ColorStateList(arrayOf(intArrayOf(-android.R.attr.state_enabled),intArrayOf()),intArrayOf(if(primary)0xFFDDDDDD.toInt()else DISABLED,if(primary)0xFFFFFFFF.toInt()else INK)))
        background=RippleDrawable(ColorStateList.valueOf(if(primary)0x30FFFFFF else 0x18000000),surface(if(primary)0xFF303030.toInt()else 0xFFFFFFFF.toInt(),14),null)
        setOnClickListener{action()};tactile(this)
    }
    private fun surface(color:Int,radius:Int)=GradientDrawable().apply{setColor(color);cornerRadius=dp(radius).toFloat();setStroke(dp(1),0xBDFFFFFF.toInt())}
    private fun density()=service.resources.displayMetrics.density
    private fun dp(value:Int)=(value*density()).toInt()
    companion object{private const val INK=0xFF303030.toInt();private const val MUTED=0xFF666666.toInt();private const val DISABLED=0xFF999999.toInt()}
}
