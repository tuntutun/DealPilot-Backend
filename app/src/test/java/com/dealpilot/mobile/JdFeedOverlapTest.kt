package com.dealpilot.mobile

import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

/** D001 e0ed172ca0 follow-up observations, 17:14:46 and 17:17:02.
 * Only the exported control hierarchy and geometry are reproduced here. */
class JdFeedOverlapTest {
    internal fun home(first:Boolean=false, window:Int=1,
                     edit:MutableMap<String,JSONObject>.()->Unit={}):ComparePage {
        val nodes=linkedMapOf<String,JSONObject>()
        fun add(id:String,label:String,b:Box,parent:String?=null,click:Boolean=true):JSONObject {
            val n=node(label,b.left,b.top,b.width,b.height,click).put("parentRef",parent)
            nodes[id]=n
            return n
        }
        add("feed","",Box(0,0,1280,2772),click=false)
            .put("className","androidx.recyclerview.widget.RecyclerView").put("verticalScroll",true)
        add("grid","",Box(0,793,1280,2772),"feed",false)
            .put("className","androidx.recyclerview.widget.StaggeredGridLayoutManager").put("verticalScroll",true)
        add("left","",Box(27,1633,628,if (first) 2503 else 2588),"grid")
            .put("className","android.widget.FrameLayout")
        add("leftAdd","加入购物车按钮",if (first) Box(505,2382,628,2503) else Box(505,2462,628,2585),"left")
        add("right","",Box(652,1633,1253,if (first) 2705 else 2503),"grid")
            .put("className","android.widget.FrameLayout")
        add("rightAdd","加入购物车按钮",if (first) Box(1130,2584,1253,2705) else Box(1130,2382,1253,2503),"right")
        add("header","首页 首页, 已选中",Box(197,152,374,302),click=false).put("selected",true)
        add("title","搜索栏",Box(0,304,1280,427),click=false)
        add("bar","",Box(27,304,1252,427),"title")
        add("scan","扫一扫",Box(34,304,157,427),"bar")
        add("chip","",Box(164,304,if (first) 274 else 830,427),"bar")
        add("camera","拍照购",Box(904,304,1027,427),"bar")
        add("submit","搜索",Box(1034,318,1239,414),"bar")
        add("submitLabel","搜索",Box(1088,334,1184,398),"submit",false)
        add("home","首页",Box(169,2551,378,2720)).put("selected",true)
        add("cart","购物车",Box(796,2551,1005,2720))
        add("mine","我的",Box(1005,2551,1214,2720))
        nodes.edit()
        val targets=JSONArray(nodes.map { (id,n) -> n.put("ref",id) })
        return ComparePage(JSONObject().put("packageName",Store.JD.pkg).put("windowId",window)
            .put("width",1280).put("height",2772).put("screenReady",true).put("targets",targets),
            if (first) 1L else 2L,jdMainFrame=true)
    }

    @Test fun topSearchRebindsWhenTheRightIconBelowTheTabsIsReplacedByALeftIconCrossingThem() {
        val before=home(first=true)
        val after=home()
        val bar=requireNotNull(before.find(ReadAction.SEARCH))
        assertSame(before.node("bar"),bar)
        assertEquals(589 to 365,before.jdEntryPoint(bar))
        val fresh=requireNotNull(after.rebind(before,bar,ReadAction.SEARCH,"耳机"))
        assertSame(after.node("bar"),fresh)
        assertEquals(867 to 365,after.jdEntryPoint(fresh))
        for (p in listOf(before,after)) {
            assertFalse(p.detail)
            assertNull(p.find(ReadAction.HOME))
            for (id in listOf("leftAdd","rightAdd","camera","submit","chip"))
                assertNull(p.jdEntryPoint(requireNotNull(p.node(id))))
        }
    }

    @Test fun ambiguousOrFixedControlsNeverAuthorizeASearchOrRebind() {
        val before=home(first=true)
        val bar=requireNotNull(before.find(ReadAction.SEARCH))
        for ((reason,p) in listOf(
            "fixed action bar" to home {
                this["fixed"]=node("",0,2420,1280,180)
                getValue("leftAdd").put("parentRef","fixed")
                this["buy"]=node("立即购买",650,2462,570,123,true).put("parentRef","fixed")
            },
            "no scroll ancestor" to home {
                for (id in listOf("grid","feed")) getValue(id).put("verticalScroll",false)
            },
            "no selected Home tab" to home { getValue("home").put("selected",false) },
            "detail" to home {
                this["product"]=node("商品",50,50)
                this["detail"]=node("详情",300,50)
            },
            "large button" to home { getValue("leftAdd").getJSONObject("bounds").put("left",240) },
            "crosses centre" to home {
                getValue("leftAdd").getJSONObject("bounds").put("left",540).put("right",663)
                getValue("left").getJSONObject("bounds").put("left",62).put("right",663)
            },
            "not an add icon" to home { getValue("leftAdd").put("text","立即购买") }
        )) {
            assertNull(reason,p.find(ReadAction.SEARCH))
            assertNull(reason,p.rebind(before,bar,ReadAction.SEARCH,"耳机"))
        }
    }

    @Test fun identicalTopBarInAnotherWindowCannotInheritAnAction() {
        val before=home(first=true)
        val other=home(window=2)
        val bar=requireNotNull(before.find(ReadAction.SEARCH))
        assertNotNull(other.find(ReadAction.SEARCH))
        assertNull(other.rebind(before,bar,ReadAction.SEARCH,"耳机"))
    }
}
