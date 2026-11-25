package com.dealpilot.mobile

import org.json.JSONArray
import org.json.JSONObject

/** The model locates the action; native execution still owns frame identity and pixels. */
internal object ModelSkuAction {
    private val forbidden = Regex("支付|付款|结算|下单|订单|购买|领券|领取|开通|会员|订阅|换购|以旧换新|取消|移除|删除|清空|checkout|payment|buy\\s*now", RegexOption.IGNORE_CASE)
    private val protected = Regex("验证码|密码登录|手机号登录|安全验证|滑动验证|拖动滑块|访问受限|账号异常|提交订单|确认订单|核对订单|收银台|支付密码")

    fun bind(candidate: JSONObject, ref: String, width: Int, height: Int, rows: JSONArray, purchasing: Boolean): VisualSkuAdd? {
        if (candidate.optString("frame_ref") != ref || candidate.opt("safe_to_tap") != true || width<=0 || height<=0) return null
        val action=candidate.optJSONObject("action") ?: return null
        val operation=when (candidate.optString("screen_kind") to action.optString("purpose")) {
            "SKU_SELECTION" to "ADD_TO_CART" -> "add"
            "SKU_SELECTION" to "CONFIRM_SELECTED_SKU" -> "confirm"
            "PRODUCT_DETAIL" to "ADD_TO_CART" -> "entry"
            else -> return null
        }
        val label=action.optString("label").trim()
        val box=action.optJSONArray("bounds") ?: return null
        if (action.optString("coordinate_space")!="native_pixels" || action.optString("operation")!=operation ||
            label.length !in 1..40 || forbidden.containsMatchIn(label) || box.length()!=4 ||
            (0..3).any { box.opt(it) !is Int }) return null
        val l=box.getInt(0);val t=box.getInt(1);val r=box.getInt(2);val b=box.getInt(3)
        if (l<0 || r>width || r<=l || t<height*.719 || b>height*.986 || b<=t || b-t>height*.181 ||
            r-l<width*(if(operation=="confirm") .039 else .099)) return null
        val button=VisualSkuAdd(label,l,t,r,b,operation,modelLocated=true)
        return button.takeIf { stillSafe(it,rows,purchasing,height) }
    }

    fun stillSafe(button: VisualSkuAdd, rows: JSONArray, purchasing: Boolean, height: Int): Boolean {
        if (purchasing) return false
        return (0 until rows.length()).none { index ->
            val row=rows.getJSONObject(index)
            val label=row.optString("text")
            val b=row.optJSONArray("bounds")
            val overlaps=b!=null && b.length()==4 && b.optInt(0)<button.right && b.optInt(2)>button.left &&
                b.optInt(1)<button.bottom && b.optInt(3)>button.top
            protected.containsMatchIn(label) || forbidden.containsMatchIn(label) &&
                (overlaps || button.operation=="confirm" && b!=null && b.optInt(1)>height*.85)
        }
    }
}
