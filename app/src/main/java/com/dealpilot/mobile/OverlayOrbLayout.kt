package com.dealpilot.mobile

/** Window rectangles, including labels: the transparent space outside them is never touchable. */
internal object OverlayOrbLayout {
    data class Box(val x: Int, val y: Int, val width: Int, val height: Int) {
        fun overlaps(other: Box) = x < other.x + other.width && x + width > other.x &&
            y < other.y + other.height && y + height > other.y
    }
    fun clamp(x: Int, y: Int, width: Int, height: Int, screenWidth: Int, screenHeight: Int, inset: Int): Box {
        val w = width.coerceAtMost(screenWidth); val h = height.coerceAtMost(screenHeight)
        val safe = inset.coerceAtMost(((screenWidth - w).coerceAtMost(screenHeight - h) / 2).coerceAtLeast(0))
        return Box(x.coerceIn(safe, (screenWidth - w - safe).coerceAtLeast(safe)),
            y.coerceIn(safe, (screenHeight - h - safe).coerceAtLeast(safe)), w, h)
    }
    fun commands(orb: Box, screenWidth: Int, screenHeight: Int, density: Float, count: Int = 4): List<Box> {
        require(count in 3..4)
        fun dp(value: Int) = (value * density).toInt()
        val width = dp(70); val height = dp(76); val gap = dp(12); val inset = dp(8)
        val cx = orb.x + orb.width / 2; val cy = orb.y + orb.height / 2
        val right = cx > screenWidth / 2
        val sign = if (right) 1 else -1
        val middle = if (count == 3) listOf(-38 to -105, -118 to 0, -38 to 105)
                     else listOf(-38 to -145, -118 to -72, -118 to 18, -38 to 108)
        val down = if (count == 3) listOf(-85 to 0, -120 to 90, -38 to 180)
                   else listOf(-85 to 0, -137 to 88, -85 to 176, -7 to 254)
        val up = down.map { it.first to -it.second - 18 }
        val candidates = if (cy < dp(210)) listOf(down, middle, up) else if (cy > screenHeight - dp(230)) listOf(up, middle, down) else listOf(middle, down, up)
        for (offsets in candidates) {
            val boxes = offsets.map { (dx, dy) -> Box(cx + dp(dx) * sign - width / 2, cy + dp(dy) - height / 2, width, height) }
            if (boxes.all { it.x >= inset && it.y >= inset && it.x + width <= screenWidth - inset && it.y + height <= screenHeight - inset && !it.overlaps(orb) } &&
                boxes.indices.all { i -> (i + 1 until boxes.size).none { j -> boxes[i].overlaps(boxes[j]) } } &&
                // A vertically spread fan can fit while leaving no room for the user's next action.
                // Reserve the largest compact handoff before choosing it; otherwise use the 2×2 fan.
                OverlayHandoffLayout.find(dp(252).coerceAtMost(screenWidth-dp(24)),dp(152),
                    screenWidth,screenHeight,orb,boxes,density)!=null) return boxes
        }
        // A compact 2×2 fan also leaves an uninterrupted area for the handoff on narrower screens.
        val gridWidth = width * 2 + gap; val gridHeight = height * 2 + gap
        val startX = (if (right) orb.x - gridWidth - gap else orb.x + orb.width + gap)
            .coerceIn(inset, (screenWidth - gridWidth - inset).coerceAtLeast(inset))
        val startY = (cy - gridHeight / 2).coerceIn(inset, (screenHeight - gridHeight - inset).coerceAtLeast(inset))
        val grid = if (count == 3) listOf(1 to 0, 0 to 0, 0 to 1) else listOf(1 to 0, 0 to 0, 0 to 1, 1 to 1)
        return grid.map { (col, row) ->
            Box(startX + col * (width + gap), startY + row * (height + gap), width, height)
        }
    }
}
