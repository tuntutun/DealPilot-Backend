package com.dealpilot.mobile

import kotlin.math.abs

/** A reason for an unsent proposal. Never a post-tap selection verdict. */
internal enum class PickerRefusal { ABOVE, BELOW, OUTSIDE, BLOCKED, INVALID, CHANGED, UNSENT }

/** Only a variant or a disclosure. A model proposal never authorizes the footer. */
internal data class PickerTouch(val target:String,val box:Box,val expand:Boolean=false) {
    // Coordinates refer to the LAST image, after the picker crop, not to the screen.
    private fun bounds(p:ComparePage):Box? {
        if (!Box(0,0,1000,1000).contains(box) || box.width !in 10..960 || box.height !in 6..280 ||
            !validTarget(target)) return null
        val crop=VisualPicker.area(p)
        fun x(n:Int)=crop.left+crop.width*n/1000
        fun y(n:Int)=crop.top+crop.height*n/1000
        return Box(x(box.left),y(box.top),x(box.right),y(box.bottom))
    }

    fun refusal(frame:PickerFrame):PickerRefusal? {
        val r=bounds(frame.page) ?: return PickerRefusal.INVALID
        val stamp=frame.stamp ?: return PickerRefusal.CHANGED
        return stamp.refusal(r)
    }

    fun point(before:PickerFrame,live:PickerFrame):Box? {
        if (!before.sameVisionSheet(live)) return null
        val r=bounds(before.page) ?: return null
        val first=before.stamp ?: return null
        val last=live.stamp ?: return null
        if (!first.allows(r) || !last.allows(r) || !first.sameOrigin(last) || !first.samePatch(last,r)) return null
        return Box(r.x,r.y,r.x+1,r.y+1)
    }

    /** A final native read may veto the touch. No native option or matching text is required. */
    fun safeNow(frame:PickerFrame,page:ComparePage):Boolean {
        if (frame.page.identity!=page.identity || !readable(page)) return false
        val r=bounds(page) ?: return false
        return frame.stamp?.allows(r)==true && region(page,frame.viewport.area).contains(r) &&
            barriers(page,emptyList()).none { it.overlaps(r) }
    }

    companion object {
        fun readable(p:ComparePage):Boolean {
            val site=Store.entries.firstOrNull { it.pkg==p.pkg } ?: return false
            if (p.window<0 || p.width<=0 || p.height<=0 || !VisualPicker.readable(p)) return false
            // comparePage already verifies this in production. Revalidate supplied window
            // metadata as well, so a replay cannot bind to a different foreground root.
            if (p.state.has("windows")) try {
                CompareForeground.snapshot(site,p.window,p.state)
            } catch (_:CompareHold) { return false }
            return true
        }

        // A native sheet list can extend below the fallback even without an OCR footer.
        // An underlying full-page feed cannot expand the allowed picking area.
        fun region(p:ComparePage,body:Box):Box {
            val limit=body.copy(bottom=p.height*92/100)
            val list=PanelView.scrollBounds(p,limit) ?: return body.copy(bottom=minOf(body.bottom,limit.bottom))
            val bottom=if (body.bottom==VisualPicker.body(p).bottom) limit.bottom else minOf(body.bottom,limit.bottom)
            return Box(list.left,maxOf(list.top,body.top),list.right,minOf(list.bottom,bottom))
        }

        private val action=Regex("购物车|购物袋|加购|下单|购买|结算|支付|付款|提交|确认|确定|关注|收藏|分享|授权|订阅|同意|开通|领取|领券|抢购|换购|到货通知|通知我|无货订购|客服|删除|移除|取消|关闭|返回|尺码表|配送|送至|地址|运费|服务|延保|保障|保险|以旧换新|安装费|赠品|优惠券|数量|^[-+＋－−×✕✖]$")
        // Navigation normalization strips leading punctuation. Here the punctuation
        // can itself be a quantity button, including native descriptions like "＋，按钮".
        private fun controlText(text:String)=text.filterNot(Char::isWhitespace).removeSuffix("按钮").trimEnd(',','，','、')
        fun validTarget(text:String)=text.isNotBlank() && !prohibited(text) &&
            !ComparePage.gate.containsMatchIn(text) && !ComparePage.limits.containsMatchIn(text)
        private fun prohibited(text:String):Boolean {
            val s=controlText(text)
            return quantity.containsMatchIn(s) || action.containsMatchIn(s) || ComparePage.unsafeVariant.containsMatchIn(s) || ComparePage.personal.containsMatchIn(s) ||
                CommerceControlPolicy.blockedControls(listOf(s))
        }
        private val quantity=Regex("^(?:购买|商品)?数量|^(?:[-+＋－−﹣﹢–—➕➖]|增加|减少|[加减][一1]件?)$")
        private val auxiliary=Regex("^(?:增值保障|附加服务|特色服务|保障服务|优选服务|增值服务|可选服务|延保服务|安装服务|售后保障|换新服务|保洁服务)")
        private val widget=Regex("EditText|NumberPicker|SeekBar|Switch|CheckBox")
        private val controlId=Regex("(?:^|[/_])(?:quantity|amount|address|service|settle|checkout|follow|subscribe|add_cart|buy_now|plus|minus)(?:_|$)",RegexOption.IGNORE_CASE)

        // Negative safety information only. Never infer stock, identity, matching,
        // or selection from OCR, node text, or colours.
        fun barriers(p:ComparePage,lines:List<Cell>):List<Box> = buildList {
            for (n in p.nodes) {
                if (!n.optBoolean("enabled",true) || n.optBoolean("editable") || n.optBoolean("password") ||
                    widget.containsMatchIn(n.optString("className")) || controlId.containsMatchIn(n.optString("resourceId")))
                    add(n.box())
            }
            for (c in p.cells+lines) {
                val s=controlText(c.text)
                val r=c.rect
                when {
                    // CompareImages.crop removes the entire row, including ten pixels of padding.
                    ComparePage.personal.containsMatchIn(c.text) -> add(Box(0,r.top-10,p.width,r.bottom+10))
                    // A noninteractive root may concatenate labels of the whole sheet.
                    r.height>p.height/4 && c.ref.isNotEmpty() && p.node(c.ref)?.optBoolean("clickable")==false -> continue
                    auxiliary.containsMatchIn(s) -> add(Box(0,r.top,p.width,p.height))
                    quantity.containsMatchIn(s) -> add(Box(0,r.top,p.width,r.bottom))
                    prohibited(s) -> add(r)
                }
            }
        }
    }
}

/** Local only. Never retain the bitmap or sample a row removed from the model crop.
 * A staggered grid avoids missing a thin outline between two parallel sample rows. */
internal class PickerStamp(p:ComparePage,body:Box,lines:List<Cell>,pixel:(Int,Int)->Int) {
    private val region=PickerTouch.region(p,body)
    private val blocked=PickerTouch.barriers(p,lines)
    private val crop=VisualPicker.area(p)
    private val step=maxOf(3,p.width/170)
    private val columns=crop.width/step
    private val rows=crop.height/step
    private val samples=ShortArray(columns*rows)
    private val thumbnail=Box(0,p.height*16/100,p.width/3,minOf(region.top,p.height*31/100))
    private fun x(i:Int,j:Int)=crop.left+i*step+(j*11+i*3)%step
    private fun y(i:Int,j:Int)=crop.top+j*step+(i*13+j*7)%step

    init {
        val hidden=(p.cells+lines).filter { ComparePage.personal.containsMatchIn(it.text) }
            .map { (it.rect.top-10) until (it.rect.bottom+10) }
        for (j in 0 until rows) for (i in 0 until columns) {
            val sy=y(i,j)
            val idx=j*columns+i
            if (hidden.any { sy in it }) {
                samples[idx]=-1
                continue
            }
            val rgb=pixel(x(i,j),sy)
            samples[idx]=(((rgb shr 9) and 0x7c00) or ((rgb shr 6) and 0x03e0) or ((rgb shr 3) and 31)).toShort()
        }
    }

    // Use the same crop as PickerTouch.bounds. Round inwards, never extend
    // the sheet to include the fixed footer. Internal barriers still apply.
    fun tapBounds():List<Int> {
        if (crop.width<=0 || crop.height<=0) return emptyList()
        fun scale(value:Int,size:Int,up:Boolean)=
            ((value*1000 + if (up) size-1 else 0)/size).coerceIn(0,1000)
        val l=scale(region.left-crop.left,crop.width,true)
        val t=scale(region.top-crop.top,crop.height,true)
        val r=scale(region.right-crop.left,crop.width,false)
        val b=scale(region.bottom-crop.top,crop.height,false)
        return if (l<r && t<b) listOf(l,t,r,b) else emptyList()
    }

    fun refusal(box:Box):PickerRefusal?=when {
        box.bottom>region.bottom -> PickerRefusal.BELOW
        box.top<region.top -> PickerRefusal.ABOVE
        !region.contains(box) -> PickerRefusal.OUTSIDE
        blocked.any { it.overlaps(box) } -> PickerRefusal.BLOCKED
        else -> null
    }

    fun allows(box:Box)=refusal(box)==null

    fun samePatch(other:PickerStamp,r:Box):Boolean {
        val margin=step*3
        val patch=Box(r.left-margin,r.top-margin,r.right+margin,r.bottom+margin)
        return stable(other,patch,r)
    }

    // While a model turn is in flight, even the same activity can switch
    // products. Bind gestures to the thumbnail, not the changing price text.
    fun sameOrigin(other:PickerStamp?):Boolean {
        if (other==null) return false
        val product=thumbnail.copy(bottom=maxOf(thumbnail.bottom,other.thumbnail.bottom))
        return stable(other,product,null)
    }

    fun sameContent(other:PickerStamp?):Boolean {
        if (other==null) return false
        // An OCR footer changing by a few pixels must not move the comparison window.
        // Cover both extents so a disappearing option near either edge stays checked.
        val a=region
        val b=other.region
        val area=Box(minOf(a.left,b.left),minOf(a.top,b.top),maxOf(a.right,b.right),maxOf(a.bottom,b.bottom))
        return sameOrigin(other) && stable(other,area,area)
    }

    // Look for concentrated changes, not a percentage of the whole display.
    // A moved 42 -> 42.5 outline changes only a few dozen pixels on this grid.
    private fun stable(other:PickerStamp,area:Box,requireDetail:Box?):Boolean {
        if (crop!=other.crop || step!=other.step) return false
        val changes=IntArray((columns/12+1)*(rows/12+1))
        var high=0
        var low=93
        for (j in maxOf(0,(area.top-crop.top)/step)..minOf(rows-1,(area.bottom-crop.top)/step)) {
            for (i in maxOf(0,(area.left-crop.left)/step)..minOf(columns-1,(area.right-crop.left)/step)) {
                val sx=x(i,j)
                val sy=y(i,j)
                if (sx !in area.left until area.right || sy !in area.top until area.bottom) continue
                val a=samples[j*columns+i].toInt()
                val b=other.samples[j*columns+i].toInt()
                if (a<0 || b<0) continue
                if (requireDetail!=null && sx in requireDetail.left until requireDetail.right &&
                    sy in requireDetail.top until requireDetail.bottom) {
                    val light=(a shr 10)+((a shr 5) and 31)+(a and 31)
                    high=maxOf(high,light)
                    low=minOf(low,light)
                }
                if (a==b) continue
                val delta=maxOf(abs((a shr 10)-(b shr 10)),abs(((a shr 5) and 31)-((b shr 5) and 31)),
                    abs((a and 31)-(b and 31)))
                if (delta<2) continue
                val tile=(j/12)*(columns/12+1)+i/12
                changes[tile]+=if (delta>=5) 3 else 1
                if (changes[tile]>=12) return false
            }
        }
        return requireDetail==null || high-low>=5
    }
}
