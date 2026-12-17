package com.dealpilot.mobile

/** The service tick runs on Main every 300 ms. A late tick is local evidence,
 * while elapsed time since a heartbeat alone cannot establish a network fault. */
internal class CompareInterruption(val causeCode: String, val hint: String, val elapsed: Long) : Exception(hint)

internal class CompareLiveness {
    private var tickAt: Long? = null

    fun tick(uptime: Long) { tickAt = uptime }

    fun check(uptime: Long, contactAge: Long): CompareInterruption? {
        val gap = tickAt?.let { uptime - it } ?: 0
        if (gap >= 14_000 || gap >= 5_000 && contactAge >= 14_000)
            return CompareInterruption("main_delayed","比价界面长时间未响应，已暂停，请核对页面后继续",gap)
        if (contactAge >= 14_000)
            return CompareInterruption("heartbeat_timeout","比价服务响应超时，已暂停，请核对后继续",contactAge)
        return null
    }
}
