package com.dealpilot.mobile

import org.json.JSONArray
import org.json.JSONObject

/** A pending add may only be reconciled by a fresh, locally bound cart row.
 * The model can request one list scroll per observation. No click is offered. */
internal suspend fun readAddedRow(r:CompareRun, ui:ComparePort, site:Store, wanted:CartTarget,
        operation:String, request:suspend (String,JSONObject)->JSONObject, log:(String)->Unit):Inventory {
    fun stop():Nothing=throw pendingAddHold(site)
    val replay=r.replay ?: stop()
    val revision=r.revision
    var window:Int?=null
    fun guard() {
        if (!r.postAddVision || r.target!=site || r.current!=site || r.step!=CompareStep.RECONCILE ||
            r.replay!==replay || !r.written || !replay.locked || replay.kind!="add" ||
            operation.isBlank() || replay.pending!=operation || replay.outcome.isNotEmpty() ||
            r.revision!=revision || r.interrupted || r.pause.isNotBlank()) stop()
    }
    suspend fun observe():CartScene {
        repeat(2) {
            guard()
            val layouts=replay.cartArrival.layouts
            val scene=ui.targetScene(site) ?: stop()
            guard()
            if (scene.site!=site || scene.window<0 || window!=null && scene.window!=window ||
                scene.photo.isEmpty() || scene.area.height !in 1..scene.h*66/100) stop()
            window=scene.window
            if (layouts==replay.cartArrival.layouts) {
                replay.cartArrival.settled()
                return scene
            }
            log("cart_row discard_shifted window="+scene.window)
        }
        stop()
    }
    suspend fun scrollPage(scene:CartScene):ComparePage? {
        val p=ui.cartEntry(site)
        guard()
        if (p.pkg!=site.pkg || p.window!=scene.window || p.width!=scene.w || p.height!=scene.h ||
            !p.isCartSurface() || p.sheet || p.detail || p.protected || p.blocked || ComparePopup.modal(p) ||
            !p.state.optBoolean("screenReady") || p.state.optBoolean("truncated")) stop()
        val node=p.scrollNode(true) ?: return null
        return p.takeIf { node.optBoolean("enabled") && !node.optBoolean("editable") && node.isNull("checked") &&
            node.box().y in scene.area.top until scene.area.bottom && CartScene.inventoryEnd(p.cells,p.height)==p.height }
    }
    fun CartScene.rows()=parts.map { Triple(it.cell.text,it.cell.checked,it.cell.rect) }
    val advanced=mutableSetOf<List<Triple<String,Boolean?,Box>>>()
    while (true) {
        guard()
        val limit=r.stageLimit("cart_row")
        if (replay.rowReads>=3 || r.calls>=limit) stop()
        val scene=observe()
        val page=if (scene.inventoryCanScroll && replay.rowReads<2 && r.calls+1<limit &&
            scene.rows() !in advanced && !wanted.matches(scene.parts.map { it.cell.text })) scrollPage(scene) else null
        val context=scene.context(++replay.rowReads).put("operation",operation).put("canScroll",page!=null)
        val before=r.calls
        val reply=request("compare_vision",r.token().put("cartVision",1).put("stage","cart_row")
            .put("context",context).put("crops",JSONArray(listOf(ui.encode(scene.photo)))))
        guard()
        if (reply.optInt("calls")!=before+1 || r.calls>before+1) stop()
        r.calls=before+1
        val result=reply.optJSONObject("result") ?: stop()
        val action=result.optString("action")
        val ids=listOf("shop","title","spec","mark").map { result.opt(it) as? Int ?: stop() }
        if (result.length()!=5 || action!="FOUND" && ids.any { it!=0 }) stop()
        log("model cart_row attempt="+replay.rowReads+" action=$action canScroll="+(page!=null)+" calls="+r.calls)
        when (action) {
            "FOUND" -> {
                if (ids.distinct().size!=4) stop()
                val focus=scene.targetChoice(result,wanted) ?: stop()
                val read=ui.bindTarget(site,wanted,focus) ?: stop()
                guard()
                val mark=read.mark ?: stop()
                if (read.absent || mark.focus!=focus || !wanted.owns(mark.row) ||
                    !wanted.matches(listOf(mark.row.title,mark.row.sku))) stop()
                log("inventory resolved evidence=cart_row")
                return read
            }
            "REOBSERVE" -> continue
            "NEXT" -> {
                if (page==null) stop()
                // Re-read the visible rows and rebind the same live scroll container.
                // A changed page or newly visible recommendation ends this permission.
                val fresh=observe()
                if (!fresh.inventoryCanScroll || fresh.rows()!=scene.rows()) stop()
                val now=scrollPage(fresh) ?: stop()
                val old=page.scrollNode(true) ?: stop()
                val node=now.rebind(page,old,ReadAction.FORWARD,"") ?: stop()
                if (!ui.act(site,now,ReadAction.FORWARD,node)) stop()
                advanced+=scene.rows()
            }
            else -> stop()
        }
    }
}
