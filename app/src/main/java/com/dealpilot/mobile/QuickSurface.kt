package com.dealpilot.mobile

import android.accessibilityservice.AccessibilityService
import android.accessibilityservice.GestureDescription
import android.graphics.Bitmap
import android.graphics.Path
import android.graphics.Rect
import android.os.Bundle
import android.util.Base64
import android.view.accessibility.AccessibilityNodeInfo
import android.view.accessibility.AccessibilityWindowInfo
import kotlinx.coroutines.*
import org.json.JSONObject
import java.io.ByteArrayOutputStream
import java.io.File
import kotlin.coroutines.resume
import kotlin.math.abs

internal class QuickProblem(val code:String):Exception(QuickRules.hint(code))

/** Stored only in app-private storage. No tokens, text entry contents or full HTTP responses. */
internal class QuickTrace(private val service:AccessibilityService) {
    private var id="idle"
    private var seq=0
    fun start(task:String) { id=task; seq=0 }
    fun note(event:String,site:String="",detail:String="",jpeg:ByteArray?=null) {
        if (id=="idle") return
        val folder=File(service.filesDir,"quick-traces/$id")
        val record=JSONObject().put("ts",System.currentTimeMillis()).put("site",site)
            .put("event",event).put("detail",detail.take(240))
        val n=++seq
        runCatching {
            folder.mkdirs()
            if (jpeg!=null) {
                val file=File(folder,"frame-$n.jpg")
                file.writeBytes(jpeg)
                record.put("file",file.name)
            }
            File(folder,"steps.jsonl").appendText("$record\n")
        }
    }
}

internal interface ShoppingScreen {
    val revision:Int
    fun note(event:String, site:String, detail:String="")
    fun site():String?
    suspend fun settle(ms:Long) { delay(ms) }
    suspend fun frame(site:String,purpose:String,native:Boolean=true):QuickFrame
    suspend fun think(frame:QuickFrame,request:JSONObject,reference:ByteArray?=null):JSONObject
    suspend fun tap(frame:QuickFrame,c:QuickChoice,op:String,plan:JSONObject=JSONObject(),
                    added:Boolean=false,armed:Boolean=false,preflight:()->Boolean={true}):Boolean
    fun editing(site:String):Boolean
    suspend fun type(site:String,query:String):Boolean
    suspend fun scroll(frame:QuickFrame):Boolean
    fun back(site:String):Boolean
}

internal class QuickSurface(
    val service:AccessibilityService,
    val root:()->AccessibilityNodeInfo?,
    private val capture:suspend ()->Bitmap,
    private val conceal:(Boolean)->Unit,
    private val ready:()->Boolean,
    private val trace:QuickTrace
):ShoppingScreen {
    override fun note(event:String,site:String,detail:String) = trace.note(event,site,detail)
    private val controller get()=(service.application as MobileApplication).controller
    override var revision=0
        private set
    fun invalidate(){ revision++ }
    override fun site()=QuickPolicy.site(root()?.packageName?.toString())

    // A merchant's own SKU sheet is a second application window on some phones.
    // Permit only the focused shop and its own surfaces. Never include another visible app.
    private fun foreground(site:String,allowKeyboard:Boolean=false):Int {
        if (!ready()) throw QuickProblem("changed")
        val pkg=QuickPolicy.apps.getValue(site)
        val active=root()?.takeIf { it.packageName?.toString()==pkg } ?: throw QuickProblem("focus")
        val windows=service.windows
        if (!allowKeyboard && windows.any { it.type==AccessibilityWindowInfo.TYPE_INPUT_METHOD }) throw QuickProblem("keyboard")
        val apps=windows.filter { it.type==AccessibilityWindowInfo.TYPE_APPLICATION }
        if (apps.none { it.id==active.windowId } ||
            apps.any { it.id!=active.windowId && it.root?.packageName?.toString()!=pkg }) throw QuickProblem("window")
        return active.windowId
    }
    private fun fields(base:AccessibilityNodeInfo):List<AccessibilityNodeInfo> {
        val found=mutableListOf<AccessibilityNodeInfo>()
        base.findFocus(AccessibilityNodeInfo.FOCUS_INPUT)?.takeIf { it.isEditable && it.isVisibleToUser }?.let { found.add(it) }
        return found
    }
    private fun addControls(site:String, width:Int,height:Int, lines:MutableList<QuickChoice>) {
        val base=root() ?: return
        if (base.packageName?.toString()!=QuickPolicy.apps[site]) return
        if (fields(base).any { it.isPassword }) throw QuickProblem("window")
        val bounds=Rect()
        val items=ArrayDeque<AccessibilityNodeInfo>()
        items.add(base)
        var visited=0
        val until=android.os.SystemClock.uptimeMillis()+360
        while(items.isNotEmpty() && visited++<190 && android.os.SystemClock.uptimeMillis()<until) {
            val node=items.removeFirst()
            if (node.isPassword && node.isVisibleToUser) throw QuickProblem("window")
            if (node.isVisibleToUser && node.isEnabled && node.packageName?.toString()==base.packageName) {
                node.getBoundsInScreen(bounds)
                val check=node.isCheckable && bounds.centerX()<width/5 && bounds.width()<width/5
                val label=when {
                    check -> if(node.isChecked) "已选复选框" else "未选复选框"
                    node.isEditable -> "搜索输入框"
                    else -> (node.text ?: node.contentDescription)?.toString()?.trim().orEmpty()
                }
                if (label.length in 1..100 && bounds.width() in 1..width && bounds.height() in 1..height/4 &&
                    bounds.centerY() in 1 until height && bounds.centerX() in 1 until width) {
                    val choice=QuickChoice(label,bounds.left,bounds.top,bounds.right,bounds.bottom,node.isEditable,
                        if(check) node.isChecked else null)
                    if (lines.none { it.near(choice,width) }) {
                        if (check || node.isEditable) lines.add(0,choice) else lines.add(choice)
                    }
                }
            }
            for(i in 0 until minOf(node.childCount,65)) node.getChild(i)?.let { items.add(it) }
        }
    }

    override suspend fun frame(site:String, purpose:String, native:Boolean):QuickFrame {
        val rev=revision
        val id=foreground(site)
        conceal(true)
        val image=try {
            delay(170)
            if (rev!=revision || foreground(site)!=id) throw QuickProblem("changed")
            capture()
        } catch (e:TimeoutCancellationException) {
            currentCoroutineContext().ensureActive()
            throw QuickProblem("capture")
        } catch (e:CancellationException) { throw e }
        catch (e:QuickProblem){throw e}
        catch (_:Exception){throw QuickProblem("capture")}
        finally { conceal(false) }
        try {
            if (rev!=revision || foreground(site)!=id) throw QuickProblem("changed")
            val lines=mutableListOf<QuickChoice>()
            val jpeg=withContext(Dispatchers.Default){
                val records=runCatching { controller.bridge.imageText(image) }.getOrNull()
                for (i in 0 until (records?.length() ?: 0)) {
                    val row=records!!.getJSONObject(i)
                    val box=row.getJSONArray("bounds")
                    lines.add(QuickChoice(row.getString("text").trim().take(100),
                        box.getInt(0),box.getInt(1),box.getInt(2),box.getInt(3)))
                }
                if (purpose in setOf("shop","verify","quote") &&
                    lines.any { it.label.contains("购物车") || it.label.contains("合计") || it.label.contains("结算") }) {
                    val stride=image.width*15/100
                    val top=image.height/10
                    val rows=image.height*75/100
                    val gutter=IntArray(stride*rows)
                    image.getPixels(gutter,0,stride,0,top,stride,rows)
                    lines.addAll(0,QuickCartChecks.detect(image.width,image.height,gutter,stride,top))
                }
                ByteArrayOutputStream().use { out ->
                    check(image.compress(Bitmap.CompressFormat.JPEG,88,out))
                    out.toByteArray()
                }
            }
            if (rev!=revision || foreground(site)!=id) throw QuickProblem("changed")
            if (native) addControls(site,image.width,image.height,lines)
            val frame=QuickFrame(site,id,image.width,image.height,lines.filter { it.text.isNotBlank() }.take(180),jpeg,rev)
            if(frame.labels.any { it in QuickRules.gates }) {
                trace.note("login",site)
                return frame
            }
            trace.note(purpose,site,"controls=${frame.choices.size}",if (purpose=="verify") null else jpeg)
            return frame
        } finally { image.recycle() }
    }

    override suspend fun think(frame:QuickFrame, request:JSONObject, reference:ByteArray?):JSONObject {
        if (frame.revision!=revision || frame.labels.any { it in QuickRules.gates }) throw QuickProblem("changed")
        val kind=request.getString("kind")
        trace.note("model_start",frame.site,kind)
        val result=try {
            withContext(Dispatchers.IO){
                request.put("controls",frame.list()).put("width",frame.width).put("height",frame.height)
                    .put("jpeg",Base64.encodeToString(frame.jpeg,Base64.NO_WRAP)).put("site",frame.site)
                if (reference!=null) request.put("reference",Base64.encodeToString(reference,Base64.NO_WRAP))
                controller.server.call("quick_vision",request,timeoutMs=34_000)
            }
        } catch(e:CancellationException){throw e}
        catch(_:ServerAuthException){throw QuickProblem("permission")}
        catch(_:java.net.SocketTimeoutException){throw QuickProblem("timeout")}
        catch(_:Exception){throw QuickProblem("network")}
        trace.note("model_finish",frame.site,listOf(kind,result.optString("requestId"),
            result.optString("action"),result.optInt("choice",-1),result.optString("error"),result.optString("reason")).joinToString(" "))
        if (frame.revision!=revision || foreground(frame.site)!=frame.windowId) throw QuickProblem("changed")
        if (!result.optBoolean("ok")) throw QuickProblem(result.optString("error","model"))
        return result
    }

    private fun clearPoint(frame:QuickFrame,x:Int,y:Int):Boolean {
        if (frame.revision!=revision || foreground(frame.site)!=frame.windowId) return false
        val list=service.windows
        val active=list.firstOrNull { it.id==frame.windowId } ?: return false
        val bounds=Rect()
        return list.none {
            it.layer>active.layer && it.id!=active.id && run { it.getBoundsInScreen(bounds);bounds.contains(x,y) } &&
                !(it.type==AccessibilityWindowInfo.TYPE_APPLICATION && it.root?.packageName?.toString()==QuickPolicy.apps[frame.site])
        }
    }

    private suspend fun gesture(x:Int,y:Int,to:Int=y):Boolean {
        val path=Path().apply { moveTo(x.toFloat(),y.toFloat());if(y!=to) lineTo(x.toFloat(),to.toFloat()) }
        val stroke=GestureDescription.StrokeDescription(path,0,if(to==y) 82L else 360L)
        return withTimeoutOrNull(1800){ suspendCancellableCoroutine { cont ->
            val sent=service.dispatchGesture(GestureDescription.Builder().addStroke(stroke).build(),
                object:AccessibilityService.GestureResultCallback(){
                    override fun onCompleted(gestureDescription:GestureDescription){if(cont.isActive)cont.resume(true)}
                    override fun onCancelled(gestureDescription:GestureDescription){if(cont.isActive)cont.resume(false)}
                },null)
            if(!sent && cont.isActive)cont.resume(false)
        } } ?: false
    }

    override suspend fun tap(frame:QuickFrame,c:QuickChoice,op:String,plan:JSONObject,
                    added:Boolean,armed:Boolean,preflight:()->Boolean):Boolean {
        if (!QuickRules.allowed(op,frame,c,plan,added,armed)) return false
        if (frame.revision!=revision || foreground(frame.site)!=frame.windowId) return false
        val fresh=this.frame(frame.site,"verify")
        if (fresh.windowId!=frame.windowId || fresh.revision!=frame.revision || fresh.width!=frame.width || fresh.height!=frame.height) return false
        val live=fresh.match(c) ?: return false
        if (!QuickRules.allowed(op,fresh,live,plan,added,armed)) return false
        if (op in setOf("mark","unmark") && !frame.stableContent(fresh,c)) return false
        if (op in setOf("add","confirm_add","variant") && !frame.stableContent(fresh)) return false
        if (op=="free" && plan.has("pageMarker")) {
            val current=fresh.campaignButton(plan.getString("pageMarker"),live.label)
            if (current==null || !current.near(live,fresh.width)) return false
        }
        conceal(true)
        return try {
            delay(110)
            if (!clearPoint(fresh,live.x,live.y) || !preflight()) return false
            trace.note("dispatch",frame.site,op+" "+live.label.take(40))
            gesture(live.x,live.y).also { trace.note("gesture",frame.site,"$op $it") }
        } finally { conceal(false) }
    }

    override suspend fun scroll(frame:QuickFrame):Boolean {
        val x=frame.width/2
        conceal(true)
        return try {
            delay(100)
            if(!clearPoint(frame,x,frame.height*7/10) || !clearPoint(frame,x,frame.height*3/10))return false
            gesture(x,frame.height*7/10,frame.height*3/10)
        } finally {conceal(false)}
    }
    override fun back(site:String):Boolean {
        foreground(site,true)
        return service.performGlobalAction(AccessibilityService.GLOBAL_ACTION_BACK)
    }
    override fun editing(site:String):Boolean {
        val base=root() ?: return false
        return base.packageName?.toString()==QuickPolicy.apps[site] && fields(base).singleOrNull()?.isPassword==false
    }
    override suspend fun type(site:String,query:String):Boolean {
        val rev=revision
        val id=foreground(site,true)
        val base=root() ?: return false
        val field=fields(base).singleOrNull() ?: return false
        val r=Rect().also { field.getBoundsInScreen(it) }
        val inputType=field.inputType and android.text.InputType.TYPE_MASK_CLASS
        if (field.isPassword || !field.isEnabled || field.packageName?.toString()!=QuickPolicy.apps[site] ||
            inputType !in setOf(android.text.InputType.TYPE_NULL,android.text.InputType.TYPE_CLASS_TEXT) ||
            Regex("验证码|密码|手机号|地址|支付|身份证|收货人|聊天|留言").containsMatchIn(
                listOf(field.hintText,field.contentDescription,field.viewIdResourceName).joinToString(" ")) ||
            r.centerY()>service.resources.displayMetrics.heightPixels/3 || query.isBlank() || query.length>60) return false
        val args=Bundle().apply { putCharSequence(AccessibilityNodeInfo.ACTION_ARGUMENT_SET_TEXT_CHARSEQUENCE,query) }
        if(!field.performAction(AccessibilityNodeInfo.ACTION_SET_TEXT,args))return false
        delay(300)
        if (revision!=rev || foreground(site,true)!=id || !field.refresh() || field.text?.toString()!=query)return false
        trace.note("search_entered",site)
        val ime=AccessibilityNodeInfo.AccessibilityAction.ACTION_IME_ENTER
        if (field.actionList.contains(ime) && field.performAction(ime.id))return true
        if (service.windows.any { it.type==AccessibilityWindowInfo.TYPE_INPUT_METHOD }) back(site)
        delay(350)
        if(revision!=rev)return false
        val frame=frame(site,"search")
        val submit=frame.choices.firstOrNull { it.label in setOf("搜索","搜一搜") && it.y<frame.height/3 } ?: return false
        return tap(frame,submit,"submit")
    }
}
