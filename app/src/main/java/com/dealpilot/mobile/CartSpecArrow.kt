package com.dealpilot.mobile

import kotlin.math.abs

/** Find one grey > (Taobao) or v (JD) at the end of the locally read specification.
 * A price chevron, coloured label or neighbouring row must not supply a tap point. */
internal object CartSpecArrow {
    // OCR may put the ellipsis in the gap between a long summary and its arrow.
    // Widen only the search for this layout. A text glyph alone is never a target.
    private fun atEdge(w:Int,line:Box) = line.width>=w*2/5 && line.right>=w*82/100
    private val separator=Regex("""[.。…「>＞〉›⌄∨﹀▼▾\s]+""")
    fun aligned(w:Int,spec:Cell,arrow:Box,cells:List<Cell>):Boolean {
        val line=spec.rect
        val gap=arrow.x-line.right
        if (arrow.x !in w*32/100..w*95/100 || abs(arrow.y-spec.y)>line.height/2 ||
            gap < -w/38 || gap>w/10) return false
        if (gap>w/13 && (!atEdge(w,line) || arrow.x<w*90/100)) return false
        // Don't cross a price, control or another label to reach a chevron.
        val path=Box(minOf(line.right,arrow.left),arrow.top,arrow.right,arrow.bottom)
        return cells.none { it!==spec && it.rect.overlaps(path) &&
            (it.checked!=null || it.text.isNotBlank() && !separator.matches(it.text)) }
    }

    fun find(w: Int, h: Int, line: Box, pixel: (Int,Int)->Int): Box? {
        if (line.left<0 || line.top<0 || line.right>w || line.bottom>h || line.width<=0 || line.height<=0) return null
        val padding=maxOf(3,w/260)
        val left = maxOf(line.left,line.right-w/30)
        val top = maxOf(0,line.top-padding)
        val reach=if (atEdge(w,line)) w/10 else w/12
        val width = minOf(w*96/100, line.right+reach)-left
        val height = minOf(h,line.bottom+padding)-top
        if (width<=0 || height<=0 || height>h/12 || width>w/7) return null
        val field=BooleanArray(width*height) { i ->
            val argb = pixel(left+i%width,top+i/width)
            val r=argb shr 16 and 255
            val g=argb shr 8 and 255
            val b=argb and 255
            maxOf(r,g,b)-minOf(r,g,b)<=52 && (r+g+b)/3 in 77..198
        }
        val queue=IntArray(field.size)
        val found=mutableListOf<Box>()
        for (start in field.indices) {
            if (!field[start]) continue
            var end=0
            var at=0
            fun push(x:Int,y:Int) {
                if(x !in 0 until width || y !in 0 until height)return
                val i=y*width+x
                if(field[i]){field[i]=false;queue[end++]=i}
            }
            push(start%width,start/width)
            var l=width;var r=0;var t=height;var b=0
            while(at<end){
                val pos=queue[at++]
                val x=pos%width;val y=pos/width
                l=minOf(l,x);r=maxOf(r,x);t=minOf(t,y);b=maxOf(b,y)
                for (dx in -1..1) for (dy in -1..1) push(x+dx,y+dy)
            }
            val rect=Box(l+left,t+top,r+1+left,b+1+top)
            val a=rect.width;val d=rect.height
            if(l==0 || r==width-1 || t==0 || b==height-1 ||
                minOf(a,d)<maxOf(4,w/188) || maxOf(a,d) !in w/100..w/28 ||
                abs(rect.y-line.y)>line.height*.34 || end.toDouble()/(a*d) !in .12.. .63)continue
            val down=a>d*1.22 && a<d*2.65
            val right=d>a*1.22 && d<a*2.65
            if(!down && !right)continue
            val marks=BooleanArray(3)
            var fit=0
            for (i in 0 until end) {
                val u=(queue[i]%width-l+.5)/a
                val v=(queue[i]/width-t+.5)/d
                val axis=if (down) u else v
                val depth=if (down) v else u
                if(abs(depth-(1-abs(2*axis-1)))<.34)fit++
                if(axis<.23 && depth<.4)marks[0]=true
                if(axis>.77 && depth<.4)marks[1]=true
                if(abs(axis-.5)<.18 && depth>.63)marks[2]=true
            }
            if (!marks.all { it } || fit<end*.83) continue
            // The anti-aliased edges of a dark letter (e.g. "x" in a title)
            // can form an isolated grey V. A real arrow has no dark ink core.
            val ink=(rect.top until rect.bottom).any { y ->
                (rect.left until rect.right).any { x ->
                    val rgb=pixel(x,y)
                    maxOf(rgb shr 16 and 255,rgb shr 8 and 255,rgb and 255)<77
                }
            }
            if (!ink) found+=rect
        }
        return found.singleOrNull()
    }
}
