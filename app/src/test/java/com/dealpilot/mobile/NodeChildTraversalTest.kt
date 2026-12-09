package com.dealpilot.mobile

import org.junit.Assert.*
import org.junit.Test

class NodeChildTraversalTest {
    private data class Tree(val id: String, val visible: Boolean = true, val children: List<Tree> = emptyList())
    private data class Read(val emitted: List<String>, val reads: List<String>, val limitHit: Boolean)
    private fun traverse(root: Tree, cap: Int, bounded: Boolean): Read {
        val emitted=mutableListOf<String>();val reads=mutableListOf<String>();var hit=false
        fun visit(node: Tree, depth: Int) {
            if (depth > 40) return
            if (emitted.size >= cap) { hit=true;return }
            if (node.visible) emitted+=node.id
            fun child(index: Int) { val child=node.children[index];reads+=child.id;visit(child,depth+1) }
            if (bounded) NodeChildTraversal.forEach(node.children.size,{emitted.size>=cap},{hit=true},::child)
            else for (index in node.children.indices) child(index)
        }
        visit(root,0);return Read(emitted,reads,hit)
    }
    @Test fun reachingTheCapStopsRemainingSiblingsAtEveryAncestorWithoutChangingTheCollectedPrefix() {
        val tree=Tree("root",children=listOf(Tree("group",children=(1..900).map{Tree("item$it")}),Tree("tail")))
        val old=traverse(tree,600,false);val current=traverse(tree,600,true)
        assertEquals(old.emitted,current.emitted);assertEquals(600,current.emitted.size)
        assertEquals(599,current.reads.size);assertEquals(902,old.reads.size)
        assertFalse(current.reads.contains("tail"));assertTrue(current.limitHit)
    }
    @Test fun invisibleParentsAndBelowLimitTreesKeepTheirChildrenAndOrder() {
        val tree=Tree("root",children=listOf(Tree("hidden",false,listOf(Tree("visible-child"))),Tree("last")))
        val old=traverse(tree,600,false);val current=traverse(tree,600,true)
        assertEquals(old,current);assertEquals(listOf("root","visible-child","last"),current.emitted)
    }
    @Test fun anAlreadyFullParentNeverFetchesItsFirstChild() {
        val current=traverse(Tree("root",children=listOf(Tree("not-read"))),1,true)
        assertEquals(listOf("root"),current.emitted);assertTrue(current.reads.isEmpty());assertTrue(current.limitHit)
    }
}
