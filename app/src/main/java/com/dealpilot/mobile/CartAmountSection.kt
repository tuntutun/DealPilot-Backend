package com.dealpilot.mobile

import org.json.JSONArray
import org.json.JSONObject

/** A left-hand expandable discount row, independently proved in a saved cart sheet. */
internal object CartAmountSection {
    data class Proof(val button:VisualSkuAdd,val heading:List<Int>,val amount:List<Int>)
    private data class Row(val text:String,val box:List<Int>)
    fun find(records:JSONArray,width:Int,height:Int,viewer:List<Int>):Proof? {
        if(viewer.size!=4 || width<=0 || height<=0 || viewer[0]<0 || viewer[1]<height*.08 ||
            viewer[2]>width || viewer[3]>height*.95 || viewer[2]-viewer[0]<width*.7 || viewer[3]-viewer[1]<height*.4)return null
        fun inside(a:List<Int>,b:List<Int>)=a[0]>=b[0]&&a[1]>=b[1]&&a[2]<=b[2]&&a[3]<=b[3]
        val rows=(0 until records.length()).mapNotNull { i ->
            val row=records.optJSONObject(i)?:return@mapNotNull null
            val raw=row.optJSONArray("bounds")?:return@mapNotNull null
            if(raw.length()!=4||(0..3).any { raw.opt(it) !is Int })return@mapNotNull null
            val box=(0..3).map(raw::getInt)
            if(box[0]<0||box[1]<0||box[0]>=box[2]||box[1]>=box[3]||box[2]>width||box[3]>height)return@mapNotNull null
            Row(row.optString("text").replace(Regex("\\s+"),"").replace('鋪','铺'),box)
        }
        if(rows.any { Regex("验证码|安全验证|密码登录|提交订单|确认订单|收银台|支付密码").containsMatchIn(it.text) })return null
        val local=rows.filter { inside(it.box,viewer) }
        val heading=local.singleOrNull { it.text in setOf("金额明细","金颧明细") &&
            it.box[1]<viewer[1]+(viewer[3]-viewer[1])*.15 &&
            (it.box[0]+it.box[2])/2.0 in width*.3..width*.7 }?:return null
        val close=local.any { it.text in setOf("X","x","×","✕","✖") && it.box[0]>width*.8 &&
            it.box[1]<viewer[1]+(viewer[3]-viewer[1])*.15 }
        if(!close || !local.any { it.text.startsWith("商品总价") } ||
            !local.any { Regex("合计[:：]?[¥￥]?\\d").containsMatchIn(it.text) })return null
        val label=local.singleOrNull { it.text=="店铺优惠" && it.box[0]<width*.4 && it.box[2]<width*.65 &&
            it.box[1]>heading.box[3] && it.box[3]<height*.85 }?:return null
        val amount=local.singleOrNull { row ->
            val match=Regex("[-−－][¥￥](\\d+(?:\\.\\d{1,2})?)[vV∨⌄﹀]$").matchEntire(row.text)
            match!=null && (match.groupValues[1].toBigDecimalOrNull()?.signum()?:0)>0 &&
                row.box[0]>label.box[2] && row.box[0]>width*.55 &&
                minOf(row.box[3],label.box[3])>maxOf(row.box[1],label.box[1])
        }?:return null
        val b=label.box
        return Proof(VisualSkuAdd("店铺优惠",b[0],b[1],b[2],b[3],"offer_details"),heading.box,amount.box)
    }
    fun matches(proof:Proof,args:JSONObject):Boolean {
        val b=proof.button
        return args.optBoolean("visual_cart_discount_section") && args.optString("native_intent")=="OPEN_OFFER_SECTION" &&
            args.optString("target_text")=="店铺优惠" && args.optInt("x",-1)==b.x && args.optInt("y",-1)==b.y &&
            args.optJSONArray("visual_offer_control")?.toString()==JSONArray(listOf(b.left,b.top,b.right,b.bottom)).toString() &&
            args.optJSONArray("cart_discount_heading_bounds")?.toString()==JSONArray(proof.heading).toString() &&
            args.optJSONArray("cart_discount_amount_bounds")?.toString()==JSONArray(proof.amount).toString()
    }
}
