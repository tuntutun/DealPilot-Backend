package com.dealpilot.mobile

/** Preserve traversal order, but never read another child after the existing output cap. */
internal object NodeChildTraversal {
    inline fun forEach(count: Int, atLimit: () -> Boolean, onLimit: () -> Unit, read: (Int) -> Unit) {
        for (index in 0 until count) {
            if (atLimit()) { onLimit(); break }
            read(index)
        }
    }
}
