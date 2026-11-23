package com.dealpilot.mobile

internal object CartIsolationGuard {
    fun checkbox(intent: String, checked: Boolean, observed: Any?, label: String): Boolean {
        val expected = when(intent) { "SELECT_CART_ROW" -> false; "DESELECT_CART_ROW" -> true; else -> return false }
        return checked == expected && observed == expected && !Regex("全选|店铺|结算|支付|删除").containsMatchIn(label)
    }
    fun scroll(width: Int, height: Int, x: Int, y1: Int, y2: Int): Boolean =
        width>0 && height>0 && x in (width*.18).toInt()..(width*.82).toInt() &&
            minOf(y1,y2)>=height*.29 && maxOf(y1,y2)<=height*.79 && kotlin.math.abs(y1-y2)>=height*.07
}
