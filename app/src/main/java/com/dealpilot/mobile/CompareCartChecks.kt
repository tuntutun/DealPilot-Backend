package com.dealpilot.mobile

/** Some web carts draw their selectors. Only nominate a round ring or a filled disc with a white tick.
 * The local reader must still associate the control with a product, never a store header or the footer. */
internal object CompareCartChecks {
    /** Prefer the pixel-sized control when both sources point to it. A native store
     * checkbox must never hide a separate product checkbox, or vice versa. */
    fun reconcile(width:Int, height:Int, pixels:List<Cell>, native:List<Cell>):List<Cell> {
        val controls=pixels.toMutableList()
        for (c in native) {
            if (c.checked==null || c.x !in 1..width*16/100 || c.y !in height*9/100..height*85/100) continue
            val nearby=controls.filter { other ->
                c.rect.overlaps(other.rect) && kotlin.math.abs(other.y-c.y)<=width/40 &&
                    kotlin.math.abs(other.x-c.x)<=width/32
            }
            if (nearby.isEmpty()) controls+=c
            else {
                val match=nearby.singleOrNull()
                if (match==null || match.checked!=c.checked)
                    throw CompareHold("勾选状态还在变化，请等购物车稳定后继续","check_conflict")
                if (c.text.contains("全选") || c.text.contains("店铺") || c.text.contains("全店"))
                    controls[controls.indexOf(match)]=match.copy(text=c.text)
            }
        }
        return controls
    }

    fun detect(width:Int, height:Int, pixels:IntArray, stride:Int, top:Int):List<Cell> {
        if (stride<=0 || pixels.size%stride!=0) return emptyList()
        val rows=pixels.size/stride
        val minSize=maxOf(10,width/46)
        val maxSize=width*8/100
        val field=ByteArray(pixels.size)
        for (i in pixels.indices) {
            val p=pixels[i]
            val r=p shr 16 and 255
            val g=p shr 8 and 255
            val b=p and 255
            val hi=maxOf(r,g,b)
            val lo=minOf(r,g,b)
            field[i]=when {
                hi>=180 && hi-lo>=120 -> 2
                hi-lo<25 && (r+g+b)/3 in 76..229 -> 1
                else -> 0
            }
        }
        val queue=IntArray(pixels.size)
        val result=mutableListOf<Cell>()
        for (start in field.indices) {
            val color=field[start]
            if (color.toInt()==0)continue
            var l=stride;var r=0;var t=rows;var b=0
            var head=0;var end=0
            fun add(i:Int) {
                if (i in field.indices && field[i]==color) {
                    field[i]=0
                    queue[end++]=i
                }
            }
            add(start)
            while (head<end) {
                val p=queue[head++]
                val x=p%stride
                val y=p/stride
                l=minOf(l,x);r=maxOf(r,x);t=minOf(t,y);b=maxOf(b,y)
                if(x>0)add(p-1)
                if(x+1<stride)add(p+1)
                add(p-stride);add(p+stride)
            }
            val w=r-l+1
            val h=b-t+1
            if (w !in minSize..maxSize || h !in minSize..maxSize || w*1.17<h || h*1.17<w ||
                l<=0 || t<=0 || b+1>=rows || r+1>=stride || t+top<height/9 || b+top>height*83/100)continue
            val checked=color.toInt()==2
            val fill=end.toDouble()/(w*h)
            if (checked && fill !in .48.. .83 || !checked && fill !in .06.. .41)continue
            var border=0
            var outside=0
            val sectors=BooleanArray(4)
            for(i in 0 until end) {
                val x=(queue[i]%stride-l+.5)*2/w-1
                val y=(queue[i]/stride-t+.5)*2/h-1
                val d=x*x+y*y
                if(d>1.18)outside++
                if(d>.53) {
                    border++
                    sectors[(if(x>0)1 else 0)+(if(y>0)2 else 0)]=true
                }
            }
            if(outside> end/24 || sectors.any { !it } || !checked && border<end*.9)continue
            // A translucent banner can dim the whole cart. For a filled control
            // check the neutral stroke against its own coloured rim, not pure white.
            val rim=pixels[(t+h/4)*stride+l+w/2]
            val brightness=maxOf(rim shr 16 and 255,rim shr 8 and 255,rim and 255)
            fun white(x:Int,y:Int):Boolean {
                val p=pixels[(t+y*h/32)*stride+l+x*w/32]
                val red=p shr 16 and 255
                val green=p shr 8 and 255
                val blue=p and 255
                val min=minOf(red,green,blue)
                if (!checked) return min>222
                return min>=maxOf(170,brightness*4/5) && maxOf(red,green,blue)-min<38
            }
            if(checked) {
                var hits=0
                for (x in 8..24) {
                    val y=if(x<=14) x+6 else 34-x
                    if ((y-2..y+2).any { white(x,it) }) hits++
                }
                if (hits<13 || white(16,7) || white(16,25))continue
            } else if ((11..21).any { x -> (11..21).any { y -> !white(x,y) } })continue
            result.add(Cell(if(checked)"已选复选框" else "未选复选框",Box(l,t+top,r+1,b+1+top),checked=checked))
        }
        return result
    }
}
