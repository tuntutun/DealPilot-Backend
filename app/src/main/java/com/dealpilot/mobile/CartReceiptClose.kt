package com.dealpilot.mobile

import org.json.JSONArray

/** A success sheet's close glyph is navigation; its checkout-labelled CTA is never used. */
internal object CartReceiptClose {
    fun find(rows: JSONArray, width: Int, height: Int): VisualSkuAdd? {
        val entries=(0 until rows.length()).map { rows.getJSONObject(it) }
        if (entries.any { Regex("验证码|安全验证|提交订单|确认订单|收银台|支付密码").containsMatchIn(it.optString("text")) }) return null
        val receipt=entries.filter { SelectedSkuCart.receipt.matches(it.optString("text").trim()) &&
            it.optJSONArray("bounds")?.let { b -> b.length()==4 && b.optInt(1)>height*.15 && b.optInt(1)<height*.65 }==true }.singleOrNull() ?: return null
        val receiptTop=receipt.getJSONArray("bounds").getInt(1)
        return entries.filter { it.optString("text").trim() in setOf("X","x","×","✕","关闭") }.mapNotNull {
            val b=it.optJSONArray("bounds") ?: return@mapNotNull null
            if(b.length()!=4)return@mapNotNull null
            val l=b.optInt(0);val t=b.optInt(1);val r=b.optInt(2);val d=b.optInt(3)
            if(l<=width*.75 || r>width || t<=height*.12 || t>=receiptTop || r<=l || r-l>width*.12 || d<=t || d-t>height*.07)
                null else VisualSkuAdd("关闭提示",l,t,r,d,"close")
        }.singleOrNull()
    }
}
