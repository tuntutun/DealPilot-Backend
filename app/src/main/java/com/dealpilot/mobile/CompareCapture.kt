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
