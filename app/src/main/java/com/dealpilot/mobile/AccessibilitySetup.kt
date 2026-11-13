package com.dealpilot.mobile

import android.accessibilityservice.AccessibilityServiceInfo
import android.app.Activity
import android.app.AlertDialog
import android.content.ComponentName
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.provider.Settings
import android.view.accessibility.AccessibilityManager
import android.widget.Toast
import org.json.JSONObject

object AccessibilitySetup {
    const val serviceLabel = "DealPilot 手机端屏幕辅助"

    fun inspect(context: Context): JSONObject {
        val manager = context.getSystemService(Context.ACCESSIBILITY_SERVICE) as AccessibilityManager
        val component = ComponentName(context, PhoneAccessibilityService::class.java)
        fun matches(info: AccessibilityServiceInfo): Boolean {
            val service = info.resolveInfo.serviceInfo
            return ComponentName(service.packageName, service.name) == component
        }
        return JSONObject().put("registered", manager.installedAccessibilityServiceList.any(::matches))
            .put("enabled", manager.getEnabledAccessibilityServiceList(AccessibilityServiceInfo.FEEDBACK_ALL_MASK).any(::matches))
            .put("connected", PhoneAccessibilityService.instance != null).put("service_label", serviceLabel)
    }

    fun show(activity: Activity) {
        val info = inspect(activity)
        val state = when {
            info.optBoolean("connected") -> "已开启并连接"
            info.optBoolean("enabled") -> "已开启，等待系统连接"
            info.optBoolean("registered") -> "系统已识别，尚未开启"
            else -> "系统暂未识别，请重新安装应用后检查"
        }
        AlertDialog.Builder(activity).setTitle("开启屏幕辅助")
            .setMessage("服务：$serviceLabel\n状态：$state\n\n小米 / Redmi：辅助功能 → 通用 → 页面底部‘已下载的应用’ → $serviceLabel。\n\n其他手机：无障碍 → 已安装或已下载的应用。\n\n如提示‘受限设置’，进入本应用信息页，在右上角菜单中按系统提示允许受限设置，再返回开启服务。\n\n开启后回到 DealPilot，顶部会显示连接状态。")
            .setPositiveButton("打开无障碍设置") { _, _ -> open(activity, Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS)) }
            .setNeutralButton("本应用信息") { _, _ -> open(activity, Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS, Uri.parse("package:${activity.packageName}"))) }
            .setNegativeButton("关闭", null).show()
    }

    private fun open(activity: Activity, intent: Intent) {
        runCatching { activity.startActivity(intent) }.onFailure {
            Toast.makeText(activity, "系统未能打开设置，请在手机设置中搜索‘无障碍’或‘辅助功能’", Toast.LENGTH_LONG).show()
        }
    }
}
