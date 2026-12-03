package com.dealpilot.mobile

import android.accessibilityservice.AccessibilityService
import android.animation.ValueAnimator
import android.view.animation.DecelerateInterpolator
import android.content.Context
import android.content.res.ColorStateList
import android.graphics.PixelFormat
import android.graphics.Typeface
import android.graphics.drawable.GradientDrawable
import android.graphics.drawable.RippleDrawable
import android.text.Editable
import android.text.TextWatcher
import android.view.Gravity
import android.view.View
import android.view.WindowInsets
import android.view.WindowManager
import android.view.inputmethod.InputMethodManager
import android.widget.Button
import android.widget.EditText
import android.widget.LinearLayout
import android.widget.ScrollView
import android.widget.TextView
import org.json.JSONArray
import org.json.JSONObject
import kotlin.math.min

/** Fixed-size task controls. All actions remain bound to the current server task and handoff. */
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
    private val windows = linkedMapOf<String, FloatingWindow>()
    private var progress: OverlayProgress? = null
    private var taskStatus = ""
    private val drafts = linkedMapOf<String, String>()
    private var viewportSize = 0 to 0
    private var mainBox = OverlayOrbLayout.Box(0, 0, 0, 0)
    private var positionReady = false
    private var menuOpen = false
    private var folded = false
    private var entryMotion: String? = null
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
    private val detachingViews = linkedSetOf<View>()
    val inputActive: Boolean get() = editorOpen
    val controlsDetached: Boolean get() = windows.values.none { it.attached || it.view.isAttachedToWindow } && detachingViews.none { it.isAttachedToWindow }
    val removedWindowIds: Set<Int> get() = removedIds.toSet()
    var removedWindowId: Int? = null
        private set

    fun diagnostics() = JSONObject().put("attached", windows.values.any { it.attached })
        .put("suppressed", visibility.suppressed).put("removedWindowId", removedWindowId)
        .put("removedWindowIds", JSONArray(removedIds.toList()))
        .put("viewAttached", windows.values.any { it.view.isAttachedToWindow })
        .put("windowCount", windows.values.count { it.attached }).put("inputActive", inputActive)
        .put("menuOpen", menuOpen).put("inputPending", messageRequest != null)
        .put("folded", folded)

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
            finishEditor(clearDraft = false); closeMenu(); sheet = null; positionReady = false; manual = false; folded = false; entryMotion = null
        }
        if (checkpoint) {
            // A takeover's pause acknowledgement is a status change, not a new step.
            if (manual && taskStatus == "PAUSED" && status.optJSONObject("task")?.optString("status") != "PAUSED") manual = false
            pending = null; pendingControl = null; feedback = ""
            if (!editorOpen) { closeMenu(); sheet = null }
        }
        progress = next; taskStatus=status.optJSONObject("task")?.optString("status").orEmpty(); viewportSize = size
        visibility.update(next?.taskId, foregroundAllowed)
        if (next == null) { finishEditor(clearDraft = false); sheet = null; menuOpen = false; removeAll(); return }
        if (resized || !positionReady) positionPanel(resized)
        if (changed) render()
        sync()
    }

    fun hide() { visibility.hide(); preferences.edit().putString("hidden_task_id", visibility.hiddenTaskId).apply(); closeMenu(); sync() }
    fun show() { visibility.show(); preferences.edit().remove("hidden_task_id").apply(); sync() }
    fun acceptsRetryReply(taskId: String, token: String) = progress?.taskId == taskId && pendingControl == "retry:$token"
    fun retryFailed(taskId: String, token: String) { if (acceptsRetryReply(taskId, token)) choiceFailed(taskId) }
    fun suppress() { visibility.suppress(); sync() }
    fun restore(foregroundAllowed: Boolean) { if (!foregroundAllowed && editorOpen) finishEditor(false); visibility.update(progress?.taskId, foregroundAllowed); visibility.restore(); sync() }
    fun close() { visibility.update(null, false); finishEditor(clearDraft = false); menuOpen = false; sheet = null; removeAll(); windows.clear(); drafts.clear(); progress = null }
    fun choiceFailed(taskId: String? = null) {
        if (taskId != null && taskId != progress?.taskId) return
        pending = null; pendingControl = null
        if (!editingStopped()) manual = false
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

    private fun positionPanel(resized: Boolean) {
        val insets = manager.currentWindowMetrics.windowInsets.getInsetsIgnoringVisibility(
            WindowInsets.Type.systemBars() or WindowInsets.Type.displayCutout())
        val width = (viewportSize.first - insets.left - insets.right - dp(24)).coerceAtLeast(dp(120))
        mainBox = OverlayOrbLayout.Box(insets.left + dp(12), insets.top + dp(8), width, dp(148))
        positionReady = true
        if (resized) { closeMenu(); remove("panel"); remove("bookmark"); remove("sheet"); remove("editor") }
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
        if (value.guidance == null || !visibility.visible) return
        if (folded && !editorOpen) {
            remove("panel"); closeMenu(); remove("sheet"); renderBookmark()
            return
        }
        remove("bookmark")
        renderPanel()
        if (menuOpen) renderMenu() else remove("menu")
        if (sheet == null) remove("sheet")
        if (editorOpen) { remove("sheet"); ensureEditor(); updateEditor() }
        else if (sheet != null) renderSheet()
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
        window.view.animate().cancel();window.view.alpha=1f;window.view.translationX=0f
        if (window.attached) {
            window.view.createAccessibilityNodeInfo()?.windowId?.takeIf { it >= 0 }?.let { removedIds.add(it); removedWindowId = it }
            runCatching { manager.removeViewImmediate(window.view) }; window.attached = false
            // A failed/asynchronous detach must not be treated as proof that a screenshot is clear.
            detachingViews.removeAll { !it.isAttachedToWindow }
            if(window.view.isAttachedToWindow)detachingViews.add(window.view)
        }
        if (key == "editor") { editor = null; editorNotice = null; sendButton = null }
    }
    private fun removeAll() {
        if (windows.values.any { it.attached }) removedIds.clear()
        detachingViews.toList().forEach { view -> if(view.isAttachedToWindow)runCatching{manager.removeViewImmediate(view)} }
        detachingViews.removeAll { !it.isAttachedToWindow }
        windows.keys.toList().forEach(::remove)
        // Nested screenshot leases preserve the editor state and draft, but no overlay window remains.
    }
    private fun move(window: FloatingWindow, x: Int, y: Int) {
        window.params.x = x; window.params.y = y
        if (window.attached) runCatching { manager.updateViewLayout(window.view, window.params) }
    }
    private fun renderPanel() {
        val value = progress ?: return
        val g = value.guidance ?: return
        val ui = OverlayUiState.from(value, taskStatus)
        val waiting = pending != null || pendingControl != null
        val first = value.primaryChoice(false).takeUnless { manual || taskStatus == "PAUSED" || ui.busy || ui.canRetry }
        val signature = listOf(value,taskStatus,manual,pending,pendingControl,feedback,editorOpen,mainBox).joinToString("|")
        if (windows["panel"]?.signature == signature) return
        remove("panel")
        val panel = LinearLayout(service).apply {
            tag="task-panel"; orientation=LinearLayout.VERTICAL; setPadding(dp(1),dp(1),dp(1),dp(1))
            background=surface(0xFFFFFFFF.toInt(),16); clipToOutline=true; elevation=dp(4).toFloat()
        }
        val header = LinearLayout(service).apply {
            tag="panel-header"; gravity=Gravity.CENTER_VERTICAL;setPadding(dp(14),0,dp(14),0)
            contentDescription="DP · 当前步骤详情";isClickable=true;isFocusable=true
            background=RippleDrawable(ColorStateList.valueOf(0x14785546),null,GradientDrawable().apply{setColor(0xFFFFFFFF.toInt())})
            setOnClickListener { if(progress?.taskId==value.taskId&&!editorOpen){sheet="guidance";closeMenu();render();sync()} }
        }
        header.addView(OverlayBrandIconView(service, if(manual) "hand" else ui.icon, INK).apply{tag="panel-brand"},LinearLayout.LayoutParams(dp(27),dp(27)).apply{rightMargin=dp(9)})
        header.addView(text(when { pendingControl=="pause" -> "正在暂停"; manual -> "由你操作"; else -> g.title },15f,INK).apply {
            tag="panel-title";maxLines=1;ellipsize=android.text.TextUtils.TruncateAt.END
            typeface=Typeface.create("sans-serif-medium",Typeface.NORMAL)
        },LinearLayout.LayoutParams(0,-2,1f))
        val foldButton=android.widget.FrameLayout(service).apply {
            tag="panel-fold";isClickable=true;isFocusable=true;isEnabled=!editorOpen
            contentDescription="向左收起指引，任务保持当前状态"
            background=RippleDrawable(ColorStateList.valueOf(0x14785546),null,GradientDrawable().apply{setColor(0xFFFFFFFF.toInt())})
            addView(OverlayPanelIconView(service,"fold",MUTED),android.widget.FrameLayout.LayoutParams(dp(19),dp(19),Gravity.CENTER))
            setOnClickListener{setFolded(true,value.taskId)}
        }
        header.addView(foldButton,LinearLayout.LayoutParams(dp(44),dp(44)).apply{leftMargin=dp(2)})
        panel.addView(header,LinearLayout.LayoutParams(-1,dp(44)))
        val body=LinearLayout(service).apply {tag="panel-body";gravity=Gravity.CENTER_VERTICAL;setPadding(dp(14),0,dp(14),0)}
        val description=when {
            feedback.isNotBlank()->feedback
            pendingControl=="pause"->"暂停后由你操作，当前步骤会保留。"
            manual->g.manualPanelInstruction
            ui.canRetry->g.compactFailure.ifBlank {"这一步未完成，可重试或人工接管。"}
            else->g.panelInstruction
        }
        body.addView(text(description,13f,MUTED).apply {
            tag="panel-instruction";maxLines=2;ellipsize=android.text.TextUtils.TruncateAt.END
            contentDescription=if(manual)g.manualInstruction else g.instruction
            setOnClickListener{if(progress?.taskId==value.taskId&&!editorOpen){sheet="guidance";closeMenu();render();sync()}}
        },LinearLayout.LayoutParams(0,-2,1f))
        if(first!=null)body.addView(button(primaryLabel(first),primary=true) {
            sendChoice(value.taskId,value.invitation,first.first,value.retryToken)
        }.apply{tag="handoff-primary";isEnabled=!waiting&&!editorOpen;textSize=12f;maxLines=2;setPadding(dp(6),0,dp(6),0)},
            LinearLayout.LayoutParams(dp(88),dp(44)).apply{leftMargin=dp(10)})
        panel.addView(body,LinearLayout.LayoutParams(-1,dp(54)))
        panel.addView(View(service).apply{setBackgroundColor(LINE)},LinearLayout.LayoutParams(-1,dp(1)))
        val actions=LinearLayout(service).apply{tag="panel-controls";gravity=Gravity.CENTER_VERTICAL}
        when {
            manual -> {
                val canHandBack=taskStatus in setOf("PAUSED","ERROR") || ui.canRetry
                actions.addView(command("state", "play", if(waiting)"请稍候" else "交回 DP", !waiting&&!editorOpen&&canHandBack) {
                    if(progress?.taskId!=value.taskId)return@command
                    if(ui.canRetry)retry(value.taskId,value.retryToken) else if(taskStatus=="PAUSED")control("resume",value.taskId) else openDP(value.taskId)
                },LinearLayout.LayoutParams(0,-1,1f))
                actions.addView(command("edit","edit","修改要求",!waiting&&!editorOpen){openEditor(value.taskId)},LinearLayout.LayoutParams(0,-1,1f))
            }
            ui.canRetry -> {
                actions.addView(command("retry","retry",if(waiting)"重试中" else "重试这步",!waiting&&!editorOpen){retry(value.taskId,value.retryToken)},LinearLayout.LayoutParams(0,-1,1f))
                actions.addView(command("takeover","hand","人工接管",!waiting&&!editorOpen){takeOver(value.taskId)},LinearLayout.LayoutParams(0,-1,1f))
            }
            else -> {
                actions.addView(command("state",when(ui.pauseAction){"resume"->"play";"pause"->"pause";else->"home"},if(waiting)"请稍候" else if(ui.pauseAction==null)"返回 DP" else ui.pauseLabel,!waiting&&!editorOpen){
                    if(ui.pauseAction!=null)control(ui.pauseAction,value.taskId) else openDP(value.taskId)
                },LinearLayout.LayoutParams(0,-1,1f))
                actions.addView(command("takeover","hand","人工接管",!waiting&&!editorOpen){takeOver(value.taskId)},LinearLayout.LayoutParams(0,-1,1f))
            }
        }
        actions.addView(command("more","more","更多",!editorOpen){if(progress?.taskId==value.taskId){if(menuOpen)closeMenu()else openMenu()}},LinearLayout.LayoutParams(0,-1,1f))
        panel.addView(actions,LinearLayout.LayoutParams(-1,0,1f))
        makeWindow("panel",panel,mainBox).signature=signature
        animateEntry("panel",panel)
    }
    private fun primaryLabel(choice:Pair<String,String>)=when(choice.first){
        "detail"->"查优惠";"confirm_cart"->"开始核价";else->choice.second
    }
    private fun command(name:String,icon:String,label:String,enabled:Boolean,action:()->Unit)=LinearLayout(service).apply {
        tag="command:$name";gravity=Gravity.CENTER;isClickable=true;isFocusable=true;isEnabled=enabled
        contentDescription=label;minimumHeight=dp(44)
        background=RippleDrawable(ColorStateList.valueOf(0x14785546),null,GradientDrawable().apply{setColor(0xFFFFFFFF.toInt())})
        addView(OverlayPanelIconView(service,icon,if(enabled)MUTED else DISABLED).apply{tag="icon"},LinearLayout.LayoutParams(dp(17),dp(17)))
        addView(text(label,12.5f,if(enabled)MUTED else DISABLED).apply{tag="label";maxLines=1;importantForAccessibility=View.IMPORTANT_FOR_ACCESSIBILITY_NO},LinearLayout.LayoutParams(-2,-2).apply{leftMargin=dp(7)})
        setOnClickListener{action()}
    }
    /** Folding changes only presentation. No pause, resume or workflow callback is sent. */
    private fun setFolded(value:Boolean, expectedTask:String) {
        if(progress?.taskId!=expectedTask || editorOpen || folded==value)return
        folded=value;entryMotion=if(value)"bookmark" else "panel"
        closeMenu();sheet=null;render();sync()
    }
    private fun renderBookmark() {
        val value=progress?:return
        val ui=OverlayUiState.from(value,taskStatus)
        val label=ui.bookmarkLabel(manual,pendingControl=="pause",feedback.isNotBlank())
        val signature=listOf(value.taskId,ui.icon,label,mainBox).joinToString("|")
        if(windows["bookmark"]?.signature==signature)return
        remove("bookmark")
        val mark=LinearLayout(service).apply {
            tag="task-bookmark";gravity=Gravity.CENTER_VERTICAL;isClickable=true;isFocusable=true
            setPadding(dp(8),0,dp(13),0);elevation=dp(3).toFloat()
            contentDescription="DP · 展开任务指引：$label"
            background=RippleDrawable(ColorStateList.valueOf(0x14785546),GradientDrawable().apply{
                setColor(0xFFFFFFFF.toInt());setStroke(dp(1),LINE)
                cornerRadii=floatArrayOf(0f,0f,dp(13).toFloat(),dp(13).toFloat(),dp(13).toFloat(),dp(13).toFloat(),0f,0f)
            },null)
            addView(OverlayBrandIconView(service,if(manual)"hand" else ui.icon,INK).apply{tag="bookmark-brand"},LinearLayout.LayoutParams(dp(26),dp(26)))
            addView(text(label,12f,INK).apply {
                tag="bookmark-label";maxLines=1;ellipsize=android.text.TextUtils.TruncateAt.END
                typeface=Typeface.create("sans-serif-medium",Typeface.NORMAL)
                importantForAccessibility=View.IMPORTANT_FOR_ACCESSIBILITY_NO
            },LinearLayout.LayoutParams(-2,-2).apply{leftMargin=dp(5)})
            setOnClickListener{setFolded(false,value.taskId)}
        }
        mark.measure(View.MeasureSpec.makeMeasureSpec(mainBox.width,View.MeasureSpec.AT_MOST),
            View.MeasureSpec.makeMeasureSpec(dp(48),View.MeasureSpec.EXACTLY))
        val box=OverlayOrbLayout.Box((mainBox.x-dp(12)).coerceAtLeast(0),mainBox.y,
            mark.measuredWidth.coerceIn(dp(48),mainBox.width),dp(48))
        makeWindow("bookmark",mark,box).signature=signature
        animateEntry("bookmark",mark)
    }
    private fun animateEntry(key:String, view:View) {
        if(entryMotion!=key)return
        entryMotion=null
        if(!ValueAnimator.areAnimatorsEnabled() || service.getSystemService(android.view.accessibility.AccessibilityManager::class.java)?.isTouchExplorationEnabled==true)return
        // No exit window survives the fold: screenshots can always detach every actual surface.
        view.alpha=.55f;view.translationX=-dp(if(key=="bookmark")28 else 18).toFloat()
        view.addOnAttachStateChangeListener(object:View.OnAttachStateChangeListener {
            override fun onViewAttachedToWindow(v:View) {
                v.removeOnAttachStateChangeListener(this)
                if(visibility.visible)v.animate().alpha(1f).translationX(0f).setDuration(180).setInterpolator(DecelerateInterpolator()).start()
                else {v.alpha=1f;v.translationX=0f}
            }
            override fun onViewDetachedFromWindow(v:View) = Unit
        })
    }
    private fun takeOver(expectedTask:String) {
        val value=progress?:return
        if(value.taskId!=expectedTask||pending!=null||pendingControl!=null)return
        manual=true;sheet=null;closeMenu()
        if(taskStatus !in setOf("PAUSED","ERROR"))control("pause",expectedTask)
        else {render();sync()}
    }
    private fun openMenu() {if(progress==null||editorOpen)return;sheet=null;remove("sheet");menuOpen=true;render();sync()}
    private fun closeMenu() {menuOpen=false;remove("menu")}
    private fun renderMenu() {
        val value=progress?:return
        val signature=listOf(value.taskId,manual,pendingControl,mainBox).joinToString("|")
        if(windows["menu"]?.signature==signature)return
        remove("menu")
        val body=LinearLayout(service).apply{orientation=LinearLayout.VERTICAL;setPadding(dp(6),dp(6),dp(6),dp(6));background=surface(0xFFFFFFFF.toInt(),14);elevation=dp(3).toFloat()}
        body.addView(command("home","home","返回 DP",true){openDP(value.taskId)},LinearLayout.LayoutParams(-1,dp(44)))
        if(!manual)body.addView(command("edit","edit","修改要求",messageRequest==null){openEditor(value.taskId)},LinearLayout.LayoutParams(-1,dp(44)))
        body.addView(command("details","document","当前步骤详情",true){if(progress?.taskId==value.taskId){closeMenu();sheet="guidance";render();sync()}},LinearLayout.LayoutParams(-1,dp(44)))
        body.addView(command("stop","stop","结束任务",pendingControl!="cancel"){if(progress?.taskId==value.taskId){closeMenu();sheet="stop";render();sync()}},LinearLayout.LayoutParams(-1,dp(44)))
        val width=dp(172);val height=measureHeight(body,width,dp(220))
        val below=mainBox.y+mainBox.height+dp(6)
        val y=if(below+height<viewportSize.second-dp(24))below else (mainBox.y-height-dp(6)).coerceAtLeast(dp(24))
        makeWindow("menu",body,OverlayOrbLayout.Box(viewportSize.first-width-dp(12),y,width,height)).signature=signature
    }
    private fun retry(expectedTask: String, expectedToken: String) {
        val value=progress?:return
        if(value.taskId!=expectedTask||value.retryToken!=expectedToken||pendingControl!=null||pending!=null||
            !OverlayUiState.from(value,taskStatus).canRetry)return
        pendingControl="retry:$expectedToken";feedback="";sheet=null;manual=false;closeMenu()
        render();sync();onRetry(value.taskId,expectedToken)
    }
    private fun control(action: String, expectedTask: String) {
        val value=progress?:return;if(value.taskId!=expectedTask||pendingControl!=null)return
        if(action=="resume"&&taskStatus!="PAUSED" || action=="pause"&&!value.canPause)return
        pendingControl=action;feedback="";closeMenu();if(action=="cancel")sheet=null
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
        pending=value.invitation;feedback="";sheet=null;manual=false;closeMenu();render();sync();onChoice(value.taskId,value.invitation,choice)
    }
    private fun openDP(expectedTask:String){val id=progress?.taskId?:return;if(id!=expectedTask)return;closeMenu();sheet=null;if(editorOpen&&messageRequest==null)finishEditor(false);onOpen(id)}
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
            if(!manual)body.addView(button("人工接管"){takeOver(value.taskId)})
            body.addView(button("回 DP 查看"){openDP(value.taskId)})
            if(g.canStop)body.addView(button("终止任务"){sheet="stop";render();sync()}.apply{isEnabled=pendingControl!="cancel"})
            body.addView(button("隐藏本次悬浮窗"){sheet=null;hide()})
        }
        val scroll=ScrollView(service).apply {addView(body);isFillViewport=false}
        val width=min(dp(366),viewportSize.first-dp(24))
        val height=measureHeight(scroll,width,(viewportSize.second*.7f).toInt())
        makeWindow("sheet",scroll,OverlayOrbLayout.Box((viewportSize.first-width)/2,viewportSize.second-height-dp(24),width,height)).signature=signature
        scroll.post { scroll.scrollTo(0,previousScroll) }
    }
    private fun openEditor(expectedTask:String) {
        val value=progress?:return;if(value.taskId!=expectedTask||editorOpen)return
        closeMenu();sheet=null;remove("sheet")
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
    private fun text(value:String,size:Float,color:Int)=TextView(service).apply{text=value;textSize=size;setTextColor(color);setLineSpacing(dp(3).toFloat(),1f);typeface=Typeface.create("sans-serif",Typeface.NORMAL)}
    private fun button(label:String,primary:Boolean=false,action:()->Unit)=Button(service).apply{
        text=label;textSize=13f;isAllCaps=false;minimumHeight=dp(44);minHeight=dp(44);minimumWidth=0;minWidth=0;setPadding(dp(12),dp(7),dp(12),dp(7))
        setTextColor(ColorStateList(arrayOf(intArrayOf(-android.R.attr.state_enabled),intArrayOf()),intArrayOf(if(primary)0xFFDDDDDD.toInt()else DISABLED,if(primary)0xFFFFFFFF.toInt()else INK)))
        background=RippleDrawable(ColorStateList.valueOf(if(primary)0x30FFFFFF else 0x18000000),surface(if(primary)ACCENT else 0xFFFFFFFF.toInt(),10),null)
        setOnClickListener{action()}
    }
    private fun surface(color:Int,radius:Int)=GradientDrawable().apply{setColor(color);cornerRadius=dp(radius).toFloat();setStroke(dp(1),LINE)}
    private fun density()=service.resources.displayMetrics.density
    private fun dp(value:Int)=(value*density()).toInt()
    companion object{private const val INK=0xFF2C2825.toInt();private const val MUTED=0xFF716B65.toInt();private const val DISABLED=0xFFA49D96.toInt();private const val ACCENT=0xFF785546.toInt();private const val LINE=0xFFDDDAD6.toInt()}
}
