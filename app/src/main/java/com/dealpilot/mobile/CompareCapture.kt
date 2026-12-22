package com.dealpilot.mobile

import android.accessibilityservice.AccessibilityService
import kotlinx.coroutines.delay
import org.json.JSONObject

/** A stale cart frame can be read again. A package change or split screen requires user action. */
internal object CompareForeground {
    fun switching(): Nothing = throw CompareHold("购物页面正在切换，请等页面打开后继续","window_switch")

    fun verify(site: Store, expected: Int?, id: Int?, owner: String?) {
        if (!owner.isNullOrBlank() && owner!=site.pkg) throw CompareHold("请切回"+site.title+"再继续")
        if (id==null || id<0 || owner.isNullOrBlank() || expected!=null && expected!=id) switching()
    }

    fun otherApp(site: Store, owner: String?) {
        if (owner.isNullOrBlank()) switching()
        if (owner!=site.pkg) throw CompareHold("请先关闭分屏或小窗")
    }

    /** Reading nodes and collecting window metadata span different IPCs. Never combine different roots. */
    fun snapshot(site: Store, expected: Int, state: JSONObject) {
        if (!state.optBoolean("screenReady")) throw CompareHold("请解锁手机后继续")
        val apps=state.getJSONArray("windows").objects().filter {
            it.optInt("type")==ForegroundWindowPolicy.APPLICATION_WINDOW
        }
        val selected=ForegroundWindowPolicy.select(apps.map {
            ObservedWindow(it.getInt("id"),true,it.optBoolean("focused"),it.optBoolean("active"),it.optInt("layer"))
        })
        val foreground=apps.singleOrNull { it.getInt("id")==selected }
        verify(site,expected,selected,foreground?.optString("package"))
        for (app in apps) if (app!==foreground) otherApp(site,app.optString("package"))
    }
}

/** Android reports screenshot failures as codes. No content, package names, or OCR in the log. */
internal enum class CompareCaptureFault(val tag: String, val maxAttempts: Int, val hint: String) {
    THROTTLED("rate_limit",3,"系统截图过于频繁，请稍后继续"),
    INTERNAL("internal",3,"暂时没能读取画面，请稍后继续"),
    COPY("buffer",2,"没能读取这张画面，请稍后继续"),
    TIMEOUT("timeout",2,"读取画面超时，请稍后继续"),
    ACCESS("permission",1,"无法读取画面，请检查 DP 的无障碍权限"),
    SECURE("secure_window",1,"当前页面禁止截图，请回到购物车后继续"),
    DISPLAY("display",1,"请回到手机主屏后继续"),
    WINDOW("invalid_window",1,"购物页面已关闭，请回到购物车后继续"),
    UNKNOWN("unknown",1,"当前无法读取画面，请检查页面后继续");

    companion object {
        fun fromCode(code: Int) = when (code) {
            AccessibilityService.ERROR_TAKE_SCREENSHOT_INTERVAL_TIME_SHORT -> THROTTLED
            AccessibilityService.ERROR_TAKE_SCREENSHOT_INTERNAL_ERROR -> INTERNAL
            AccessibilityService.ERROR_TAKE_SCREENSHOT_NO_ACCESSIBILITY_ACCESS -> ACCESS
            AccessibilityService.ERROR_TAKE_SCREENSHOT_INVALID_DISPLAY -> DISPLAY
            AccessibilityService.ERROR_TAKE_SCREENSHOT_INVALID_WINDOW -> WINDOW
            AccessibilityService.ERROR_TAKE_SCREENSHOT_SECURE_WINDOW -> SECURE
            -1 -> COPY
            else -> UNKNOWN
        }
    }
}

internal class CompareCaptureFailure(val reason: CompareCaptureFault): Exception(reason.tag)

/** Only the failed screenshot request can be retried. Revalidate the foreground on every attempt. */
internal suspend fun <T> captureWithRetry(trace: (String) -> Unit, wait: suspend (Long) -> Unit = { delay(it) },
                                         read: suspend (Int) -> T): T {
    var attempt=1
    while (true) {
        try {
            val value=read(attempt)
            if (attempt>1) trace("screenshot recovered attempt=$attempt")
            return value
        } catch (failure: CompareCaptureFailure) {
            val fault=failure.reason
            val retry=attempt<fault.maxAttempts
            trace("screenshot error=${fault.tag} attempt=$attempt retry=$retry")
            if (!retry) throw CompareHold(fault.hint)
            wait(if (attempt==1) 420L else 700L)
            attempt++
        }
    }
}

internal enum class ShotMode { AUTO, WINDOW, DISPLAY }

/** A window buffer uses window coordinates. Only an exact 1:1 mapping is safe.
 * A dialog can have a non-zero origin. Never stretch a buffer to make it fit. */
internal fun windowPlacement(display:Box, pane:Box, w:Int, h:Int):Box? =
    pane.takeIf { w>0 && h>0 && display.contains(it) && it.width==w && it.height==h }

/** Some full-screen cart dialogs use a surface larger than their window. Equal
 * excess alone proves nothing. Require an entirely transparent outer frame and
 * a sheet meeting both side edges and the bottom at exactly the proposed inset.
 * The sheet may leave the top of the window transparent. No stretching. */
internal fun cartWindowCrop(site:Store, display:Box, pane:Box, w:Int, h:Int,
                            pixels:(Box)->IntArray):Box? {
    val extra=w-pane.width
    if (site!=Store.TB || pane!=display || pane.left!=0 || pane.top!=0 ||
        extra!=h-pane.height || extra%2!=0 || extra !in 2..minOf(384,pane.width/4,pane.height/4)) return null
    val pad=extra/2
    val crop=Box(pad,pad,w-pad,h-pad)
    fun clear(area:Box)=pixels(area).all { it ushr 24 == 0 }
    if (!clear(Box(0,0,w,pad)) || !clear(Box(0,crop.bottom,w,h)) ||
        !clear(Box(0,pad,pad,crop.bottom)) || !clear(Box(crop.right,pad,w,crop.bottom))) return null
    val left=pixels(Box(pad,pad,pad+1,crop.bottom))
    val right=pixels(Box(crop.right-1,pad,crop.right,crop.bottom))
    val bottom=pixels(Box(pad,crop.bottom-1,crop.right,crop.bottom))
    // Reject empty, translated or partially animated sheets and isolated specks.
    if (bottom.count { it ushr 24 == 255 } < pane.width/2 ||
        left.indices.count { left[it] ushr 24 == 255 && right[it] ushr 24 == 255 } < pane.height/4) return null
    return crop
}

/** A window capture excludes independent system surfaces. Keep the IME, other
 * application windows and unidentified overlays out of the readable area. The
 * physical mask is always queried separately before a touch. */
internal fun CompareMask.forWindowRead() = copy(layers=layers.filterNot {
    it.source==CoverSource.SYSTEM || it.type==android.view.accessibility.AccessibilityWindowInfo.TYPE_ACCESSIBILITY_OVERLAY &&
        it.source==CoverSource.OTHER
})

/** Neither failed access nor a protected, lost or replaced window permits a display retry. */
internal suspend fun <T> chooseCompareShot(mode:ShotMode, api:Int, trace:(String)->Unit,
                                          read:suspend (ShotMode)->T):T {
    if (mode==ShotMode.DISPLAY || api<34) {
        if (mode==ShotMode.WINDOW) throw CompareHold("当前系统不支持单独读取窗口")
        return read(ShotMode.DISPLAY)
    }
    return try {
        read(ShotMode.WINDOW)
    } catch (failure:CompareCaptureFailure) {
        if (failure.reason==CompareCaptureFault.WINDOW) CompareForeground.switching()
        if (mode!=ShotMode.AUTO || failure.reason !in setOf(CompareCaptureFault.COPY,
                CompareCaptureFault.INTERNAL,CompareCaptureFault.TIMEOUT)) throw failure
        trace("shot fallback=display reason="+failure.reason.tag)
        read(ShotMode.DISPLAY)
    }
}

/** Per comparison drive, one incompatible pane, no image or text. Never remember
 * permissions, secure windows, copy errors, or transient service failures. */
internal class WindowBufferPolicy {
    private data class Pane(val site:Store,val id:Int,val bounds:Box,val display:Box)
    private var incompatible:Pane?=null

    val hasMismatch get()=incompatible!=null
    fun mode(site:Store, id:Int, bounds:Box, display:Box):ShotMode {
        if (Pane(site,id,bounds,display)==incompatible) return ShotMode.DISPLAY
        incompatible=null
        return ShotMode.AUTO
    }
    fun observed(site:Store,id:Int,bounds:Box,display:Box,width:Int,height:Int) {
        incompatible=if (windowPlacement(display,bounds,width,height)==null)
            Pane(site,id,bounds,display) else null
    }
}
