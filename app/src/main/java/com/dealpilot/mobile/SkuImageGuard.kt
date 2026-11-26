package com.dealpilot.mobile

/** OCR order is not a page change. Selected borders and quantity glyphs are pixels. */
internal object SkuImageGuard {
    data class Result(val stable: Boolean, val samples: Int, val changed: Int, val accentChanged: Int, val maxTileChanges: Int)
    fun sameButton(a: VisualSkuAdd, b: VisualSkuAdd?, width: Int, height: Int): Boolean = b != null &&
        a.label == b.label && a.operation == b.operation && a.x in b.left..b.right && a.y in b.top..b.bottom &&
        listOf(a.left-b.left,a.right-b.right).all { kotlin.math.abs(it)<=maxOf(3,width/100) } &&
        listOf(a.top-b.top,a.bottom-b.bottom).all { kotlin.math.abs(it)<=maxOf(3,height/200) }

    /**
     * The same OCR box read again from a fresh picture of unchanged pixels. OCR edges
     * jitter by a pixel or two (0.5.71: checkout [962,2598,1114,2647] -> [963,…,1115,…]),
     * so this uses sameButton's tolerance rather than exact equality.
     */
    fun sameBox(a: List<Int>, b: List<Int>?, width: Int, height: Int): Boolean = b != null && a.size == 4 && b.size == 4 &&
        listOf(a[0]-b[0],a[2]-b[2]).all { kotlin.math.abs(it)<=maxOf(3,width/100) } &&
        listOf(a[1]-b[1],a[3]-b[3]).all { kotlin.math.abs(it)<=maxOf(3,height/200) }

    fun compare(width: Int, height: Int, top: Int, bottom: Int, before: (Int,Int)->Int, after: (Int,Int)->Int): Result {
        if(width<=0 || height<=0 || top<0 || bottom>height || bottom<=top) return Result(false,0,0,0,0)
        var total=0;var changed=0;var accents=0
        val tiles=mutableMapOf<Pair<Int,Int>,Int>()
        fun accent(pixel:Int):Boolean {
            val r=pixel shr 16 and 255;val g=pixel shr 8 and 255;val b=pixel and 255
            return r>170 && g<180 && b<180 && r-g>40
        }
        val step=maxOf(1,width/320)
        for(y in top until bottom step step) for(x in 0 until width step step) {
            val a=before(x,y);val b=after(x,y);total++
            if(listOf(0,8,16).any { s -> kotlin.math.abs((a shr s and 255)-(b shr s and 255))>24 }) {
                changed++
                val tile=x/64 to y/64;tiles[tile]=(tiles[tile] ?: 0)+1
                if(accent(a)!=accent(b)) accents++
            }
        }
        val maxTile=tiles.values.maxOrNull() ?: 0
        return Result(total>0 && changed<=maxOf(4,total/1000) && maxTile<=2 && accents<=2,total,changed,accents,maxTile)
    }
}
