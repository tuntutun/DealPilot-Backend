package com.dealpilot.mobile

import org.junit.Assert.*
import org.junit.Test

class SkuEntryTest {
    private fun item(site:Store, frame:Long=1, popup:Boolean=false, required:Boolean=false, chosen:Boolean=false,
                     expand:Boolean=false, label:String="加入购物车") =
        screen(site,frame,node("X201运动鞋",70,360,520),node("运动旗舰店",125,585),
            node("尺码",125,745),node(if (required) "请选择尺码" else "EU42",120,830,220,60,true).put("selected",chosen),
            node("购物车",60,1770,120,80,true),node(label,240,1750,320,95,true)
                .put("skuPopup",popup).put("skuExpand",expand),node("立即购买",580,1750,340,95,true))

    private fun gallery(extra:org.json.JSONObject=node("",0,0),site:Store=Store.JD,
                        title:String="运动鞋 AB1234-405 42.5",tab:String="图集1/5") =
        screen(site,2,node("商品",110,120),node("测评",255,120),
            node(tab,535,845,124),node("尺码",685,845,65),node("口碑",780,845,76),
            node(title,45,1240,850),node("店铺",25,1830,70),node("客服",120,1830,70),
            node("购物车2",218,1810,102,95,true),node("加入购物车",398,1810,195,95,true),
            node("券后价¥500 立即购买",661,1810,319,95,true),extra)

    @Test fun blankListingRequiresAnObservedUniqueMerchantForCartBinding() {
        assertNull(CandidateBinding.observedShop(gallery(),listOf("店铺","客服")))
        assertEquals("运动旗舰店",CandidateBinding.observedShop(item(Store.JD),listOf("运动旗舰店")))
        assertNull(CandidateBinding.observedShop(item(Store.TB),listOf("不同旗舰店")))
    }

    @Test fun lookupSkipsNavigationAndRecommendationsAndOnlyBindsTheCheckedDetail() {
        val page=gallery()
        assertNull(CandidateBinding.observedShop(page,listOf("关注店铺","专柜品质 关注店铺","查看店铺")))
        val recommended=screen(Store.JD,2,node("猜你喜欢",80,440),node("其他旗舰店",120,700))
        assertNull(CandidateBinding.observedShop(recommended,emptyList()))
        val checked=page to "运动旗舰店"
        assertEquals("运动旗舰店",CandidateBinding.observedShop(page,emptyList(),checked))
        assertNull(CandidateBinding.observedShop(gallery(),emptyList(),checked))
        assertNull(CandidateBinding.observedShop(page,listOf("其他旗舰店"),checked))
    }

    @Test fun modelShopLookupIsReadOnlyAndNeverConvertedIntoAnAdd() {
        val page=gallery(node("",0,110,1000,1500).put("verticalScroll",true).put("scrollForward",true)).forPicker(true)
        assertTrue(SkuEntry.canSeek(page))
        val options=SkuEntry.addChoices(true,false,true)
        assertTrue("FIND_SHOP" in options)
        for (action in listOf("FIND_SHOP","SKIP","REOBSERVE"))
            assertEquals(action,SkuEntry.action(action,"MATCH",options,true))
        assertFalse("FIND_SHOP" in SkuEntry.addChoices(false,false,true))
        assertFalse("FIND_SHOP" in SkuEntry.addChoices(true,true))
        assertFalse(SkuEntry.canSeek(gallery().forPicker(true)))
    }

    @Test fun jdGalleryIsNeitherAnOpenPickerNorEvidenceOfTheSelectedSize() {
        val p=gallery().forPicker(true)
        assertTrue(p.detail)
        assertFalse(p.sheet || p.inlineSpecs || SkuEntry.opened(p))
        assertFalse(p.chosen("43") || p.chosen("42.5"))
        assertNull(p.addButton())
        assertNull(SkuEntry.picker(gallery()))
        val open=requireNotNull(SkuEntry.picker(p))
        assertEquals("加入购物车",p.label(open))
        assertNotNull(gallery().rebind(p,open,ReadAction.PANEL,""))
        val cart=requireNotNull(p.find(ReadAction.CART))
        assertEquals("购物车2",p.label(cart))
        assertNotNull(gallery().rebind(p,cart,ReadAction.CART,""))
        for (changed in listOf(gallery(title="运动鞋 AB1234-501 43"),gallery(node("关闭",805,391)),
            gallery().let { ComparePage(it.state.put("windowId",2),3) })) {
            assertNull(changed.rebind(p,open,ReadAction.PANEL,""))
            assertNull(changed.rebind(p,cart,ReadAction.CART,""))
        }
    }

    @Test fun galleryBehindRealSheetsOrIncompleteToolbarsCannotAuthorizeAnEntry() {
        assertTrue(gallery(site=Store.TB).sheet)
        assertTrue(gallery(tab="页面").sheet)
        for (p in listOf(
            gallery(node("",0,250,1000,1600).put("className","SkuDialog")),
            gallery(node("数量",415,612)),gallery(node("+",520,611)),
            gallery(node("已选 42.5",80,580)),gallery(node("优选服务",50,830)),
            gallery(node("确定",392,1740)),gallery(node("颜色",45,620)),
            gallery().let { ComparePage(it.state.put("truncated",true),3) })) {
            assertTrue(p.sheet)
            assertNull(SkuEntry.picker(p.forPicker(true)))
            assertNull(p.find(ReadAction.CART))
        }
    }

    @Test fun disputedGalleryNeedsOcrAddBetweenLiveCartAndBuyControls() {
        val p=gallery(node("×",907,1710,66,42))
        val stripped=CompareMask(Box(0,0,1000,2000),emptyList())
        assertEquals("sheet",SkuEntry.probe(p).reason)
        assertNull(SkuEntry.toolbarAdd(p,p.cells))
        val add=requireNotNull(SkuEntry.toolbarAdd(p,p.cells,review=true))
        assertEquals("加入购物车",add.label)
        assertNull(CompareImages.toolbarBox(p,p.cells,stripped))
        assertNotNull(CompareImages.toolbarBox(p,p.cells,stripped,add))
        val blocked=stripped.copy(layers=listOf(CompareLayer(9,1,CoverSource.OTHER,add.rect)))
        assertNull(CompareImages.toolbarBox(p,p.cells,blocked,add))
        assertTrue(CompareImages.productBox(p,p.cells,reviewDetail=true).top<400)
        assertNull(SkuEntry.toolbarAdd(p,p.cells-add,review=true))
        assertNull(SkuEntry.toolbarAdd(p,p.cells+add,review=true))
        for (label in listOf("关闭规格","关闭","已选 42.5","数量","确认","优选服务","支付")) {
            val sheet=gallery(node(label,110,590))
            assertNull(label,SkuEntry.toolbarAdd(sheet,sheet.cells,review=true))
        }
        assertEquals("REOBSERVE",SkuEntry.reviewAction("OPEN_ADD_PICKER","MATCH","DETAIL",true))
        assertEquals("REOBSERVE",SkuEntry.reviewAction("INSPECT","UNKNOWN","DETAIL",true))
        assertEquals("REOBSERVE",SkuEntry.reviewAction("INSPECT","MATCH","DETAIL",false))
        assertEquals("REOBSERVE",SkuEntry.reviewAction("INSPECT","MATCH","PICKER",true))
        assertEquals("REOBSERVE",SkuEntry.reviewAction("INSPECT","MATCH","",true))
    }

    @Test fun addTextAloneIsNotAReadAction() {
        for (site in listOf(Store.TB,Store.JD)) {
            val page=item(site)
            assertTrue(page.inlineSpecs)
            assertNull(page.find(ReadAction.PANEL))
            assertNull(SkuEntry.picker(page))
            assertFalse("OPEN_ADD_PICKER" in SkuEntry.choices(page,false,false))
            assertNull(SkuEntry.picker(item(site,required=true,chosen=true)))
            assertNull(SkuEntry.picker(item(site,popup=true,label="立即购买")))
            assertNull(SkuEntry.picker(item(site,popup=true,label="加入购物车并领券")))
            assertNull(SkuEntry.picker(item(site,popup=true,label="确定")))
        }
    }

    @Test fun matchedAuthorizedProductUsesTheBoundButtonInsteadOfReadingAnInlineSummary() {
        for (site in listOf(Store.JD,Store.TB)) {
            val p=item(site).forPicker(true)
            assertTrue(p.inlineSpecs)
            val options=SkuEntry.choices(p,false,false)
            assertFalse("INSPECT" in options)
            assertTrue("OPEN_ADD_PICKER" in options)
            for (request in listOf("INSPECT","SKIP","FIND_SPEC","OPEN_SPEC")) {
                assertEquals("OPEN_ADD_PICKER",SkuEntry.action(request,"MATCH",options,true))
                assertEquals(request,SkuEntry.action(request,"MATCH",options,false))
                assertEquals(request,SkuEntry.action(request,"MATCH",SkuEntry.choices(p,true,false),true))
                for (verdict in listOf("UNKNOWN","DIFFERENT"))
                    assertEquals(request,SkuEntry.action(request,verdict,options,true))
            }
            assertEquals("REOBSERVE",SkuEntry.action("REOBSERVE","MATCH",options,true))
        }
    }

    @Test fun onlyStockForTheCurrentSelectionOrTheFooterTriggersARecheck() {
        for (site in listOf(Store.JD,Store.TB)) {
            val p=screen(site,1,node("1",520,420,90,55,true))
            fun frame(text:String,top:Int)=VisualPicker.frame(p,listOf(
                Cell("尺码",Box(50,600,180,660)),Cell("42-43",Box(40,810,190,890)),
                Cell(text,Box(675,top,890,top+50)),Cell("加入购物车",Box(200,1750,605,1810))
            ),byteArrayOf(1)) { x,y -> if (x<250 && y>800) 0xff0000 else 0 }
            for (label in listOf("到货通知","无货","暂时无货","已售罄","缺货","库存不足")) {
                val other=frame(label,820)
                assertEquals(listOf("42-43"),other.selected)
                assertFalse(other.unavailable)
                assertTrue(other.sameButton(other,1))
                val footer=frame(label,1790)
                assertTrue(footer.unavailable)
                assertFalse(footer.sameButton(footer,1))
            }
            assertTrue(frame("该商品在该地区无货，可切换其他地址尝试购买",460).unavailable)
        }
    }

    @Test fun ordinaryEntryIgnoresPromotionAndCountdownButNotNewItemOrTransaction() {
        for (site in listOf(Store.JD,Store.TB)) {
            fun page(tick:String="倒计时 12",title:String="X201跑鞋",label:String="下单立减")=
                screen(site,1,node(title,30,340),node("自营旗舰店",40,510),
                    node(tick,40,640),node(label,40,760),
                    node("加入购物车",240,1750,340,95,true),node("购物车",20,1750,100,90,true),
                    node("立即购买",600,1750,360,95,true))
            val original=page()
            assertNull(SkuEntry.picker(original))
            val permitted=original.forPicker(true)
            val button=requireNotNull(SkuEntry.picker(permitted))
            assertEquals("OPEN_ADD_PICKER",SkuEntry.choices(permitted,false,false,true).first())
            assertNotNull(page("倒计时 11").rebind(permitted,button,ReadAction.PANEL,""))
            assertNull(page(title="X202跑鞋").rebind(permitted,button,ReadAction.PANEL,""))
            for (label in listOf("提交订单","支付","立即下单","加购成功","已下架")) {
                assertNull(SkuEntry.picker(page(label=label).forPicker(true)))
                assertNull(page(label=label).rebind(permitted,button,ReadAction.PANEL,""))
            }
        }
    }

    @Test fun dynamicFragmentsDoNotCancelEitherStoresRealPickerBinding() {
        for (site in listOf(Store.JD,Store.TB)) {
            fun detail(value:String,shop:String="跑鞋旗舰店",name:String="耐克网球鞋 HV1488-300")=
                screen(site,1,node(name,50,1100,820),node(shop,50,860),node(value,120,1670,700),
                    node("购物车",50,1830,110,88,true),node("加入购物车",230,1830,360,90,true),
                    node("立即购买",600,1830,365,90,true)).forPicker(true)
            val old=detail("52")
            val button=requireNotNull(SkuEntry.picker(old))
            for (live in listOf(detail("51"),detail("优惠提醒 13:30:51"),detail("刚刚有两人浏览了此商品")))
                assertNotNull(live.rebind(old,button,ReadAction.PANEL,""))
            assertNull(detail("52",shop="另一家专营店").rebind(old,button,ReadAction.PANEL,""))
            assertNull(detail("52",name="耐克网球鞋 HV1488-100").rebind(old,button,ReadAction.PANEL,""))
            assertFalse(CandidateBinding.sameEntryProduct(detail("1",name="男款缓震跑鞋"),detail("1",name="女款训练鞋子")))
        }
    }

    @Test fun ordinaryEntryRespectsTaskScopeAndServerCapabilities() {
        val journal=object:ReplayJournal {
            override fun store(operation:String,site:Store,kind:String)=error("unexpected write")
            override fun clear(operation:String)=error("unexpected clear")
        }
        for (scope in listOf("off","same","near")) {
            val r=CompareRun(Store.JD,Store.TB,CompareClock { 0L },emptyList(),0,true)
            r.replay=CartReplay(scope,true,journal)
            val features=org.json.JSONObject().put("cartVision",1).put("skuVision",1).put("toolPlan",1)
            r.candidate=org.json.JSONObject().put("match","same")
            r.capabilities(features)
            assertFalse(r.allowPlainPicker)
            r.capabilities(features.put("detailPicker",1))
            assertEquals(scope!="off",r.allowPlainPicker)
            r.candidate!!.put("match","near")
            assertEquals(scope=="near",r.allowPlainPicker)
            r.replay!!.priceVerified=false
            assertFalse(r.allowPlainPicker)
        }
    }

    @Test fun expandOnlyIsNotProofThatAPhysicalTapWillOnlyOpenTheSheet() {
        for (site in Store.entries) {
            val p=item(site,expand=true)
            assertEquals("plain",SkuEntry.probe(p).reason)
            assertNull(SkuEntry.picker(p))
            assertFalse("OPEN_ADD_PICKER" in SkuEntry.choices(p,false,false))
            val allowed=p.forPicker(true)
            val button=requireNotNull(SkuEntry.picker(allowed))
            assertTrue(allowed.actionHit(ReadAction.PANEL,button)!!.gesture)
            assertNotNull(p.rebind(allowed,button,ReadAction.PANEL,""))
            assertNull(p.rebind(p,button,ReadAction.PANEL,""))
        }
    }

    @Test fun onlyLivePickerEvidencePermitsTheFirstAction() {
        for (site in listOf(Store.JD,Store.TB)) {
            for (p in listOf(item(site,popup=true),item(site,expand=true,popup=true),item(site,required=true))) {
                val button=requireNotNull(SkuEntry.picker(p))
                assertTrue("OPEN_ADD_PICKER" in SkuEntry.choices(p,false,false))
                assertFalse("OPEN_ADD_PICKER" in SkuEntry.choices(p,true,false))
                val copy=ComparePage(p.state,2)
                assertNotNull(copy.rebind(p,button,ReadAction.PANEL,""))
                assertNull(item(site,frame=2).rebind(p,button,ReadAction.PANEL,""))
                assertNull(p.addButton())
                assertFalse(SkuEntry.opened(p))
            }
        }
    }

    @Test fun bothAppsBindARealButtonThroughItsSingleLabelAndRejectStaleActions() {
        assertTrue(SkuEntry.opensOptions("展开商品规格"))
        assertFalse(SkuEntry.opensOptions("选择规格并购买"))
        assertFalse(SkuEntry.opensOptions("加入购物车"))
        for (site in listOf(Store.JD,Store.TB)) {
            fun product(frame:Long,caption:String="加入购物车",choice:Boolean=true,extra:String="")=
                screen(site,frame,node("X201跑鞋",50,330),node("购物车",45,1750,135,90,true),
                    node("",230,1750,340,95,true).put("skuChoice",choice),
                    node(caption,270,1770,230,55).put("parentRef","n2"),
                    node("立即购买",600,1750,300,95,true),
                    node(extra,255,1775,90,35).put("parentRef","n2"))
            val old=product(1)
            val button=requireNotNull(SkuEntry.picker(old))
            assertEquals("choice",SkuEntry.probe(old).reason)
            assertNotNull(product(2).rebind(old,button,ReadAction.PANEL,""))
            for (changed in listOf(product(2,"立即购买"),product(2,choice=false),
                    product(2,extra="支付"),product(2,"确认加入购物车"))) {
                assertNull(SkuEntry.picker(changed))
                assertNull(changed.rebind(old,button,ReadAction.PANEL,""))
            }
            val plain=product(2,choice=false)
            assertEquals("plain",SkuEntry.probe(plain).reason)
            assertFalse("OPEN_ADD_PICKER" in SkuEntry.choices(plain,false,false,true))
            val mask=CompareMask(Box(0,0,1000,2000),emptyList())
            assertEquals(Box(0,1750,1000,1845),CompareImages.toolbarBox(old,old.cells,mask))
            assertNull(CompareImages.toolbarBox(old,old.cells+Cell("配送至",button.box()),mask))
            val blocked=mask.copy(layers=listOf(CompareLayer(9,1,CoverSource.OTHER,button.box())))
            assertNull(CompareImages.toolbarBox(old,old.cells,blocked))
        }
    }

    @Test fun aVisualRequirementMustStillMatchTheLiveToolbarAndCurrentProduct() {
        for (site in listOf(Store.JD,Store.TB)) {
            fun page(frame:Long,explicit:String="")=screen(site,frame,node("手机",60,360),
                node("购物车",50,1750,120,95,true),node("加入购物车",220,1750,350,95,true),
                node("立即购买",600,1750,350,95,true),node(explicit,80,840,380,60))
            val evidence=listOf(Cell("加入购物车",Box(240,1760,530,1830)),Cell("请选择颜色、容量",Box(70,930,460,1000)))
            val p=page(1)
            val prompt=requireNotNull(SkuEntry.visualPrompt(p,evidence))
            val bound=p.withPrompt(prompt)
            assertEquals("plain",SkuEntry.probe(p).reason)
            assertEquals("visual",SkuEntry.probe(bound).reason)
            val button=requireNotNull(SkuEntry.picker(bound))
            assertNotNull(page(2).withPrompt(prompt).rebind(bound,button,ReadAction.PANEL,""))
            assertNull(page(2).rebind(bound,button,ReadAction.PANEL,""))
            assertNull(page(2).withPrompt(prompt.copy(text="请选择尺码")).rebind(bound,button,ReadAction.PANEL,""))
            assertNull(SkuEntry.visualPrompt(page(2,"已选：白色"),evidence))
            assertNull(SkuEntry.visualPrompt(page(2,"商品推荐"),evidence))
            assertNull(SkuEntry.visualPrompt(p,evidence.take(1)))
            assertNull(SkuEntry.visualPrompt(p,evidence.drop(1)))
            for (bad in listOf("已选：白色","支付","购买数量","请选择版本"))
                assertNull(SkuEntry.visualPrompt(p,evidence+Cell(bad,Box(80,1100,600,1180))))
        }
    }

    @Test fun bothStoresCanOpenASeparateSelectorInsideALabelledChild() {
        for (site in listOf(Store.TB,Store.JD)) {
            fun detail(frame:Long,label:String)=screen(site,frame,node("X201跑鞋",50,330),
                node("",60,660,820,108,true),node(label,90,675,540,55).put("parentRef","n1"),
                node("加入购物车",220,1750,340,95,true),node("购物车",40,1750,120,90,true))
            val old=detail(1,"已选规格：白色 512GB")
            val n=requireNotNull(old.find(ReadAction.PANEL))
            assertTrue("OPEN_SPEC" in SkuEntry.choices(old,false,false,true))
            assertNotNull(detail(2,"已选规格：白色 512GB").rebind(old,n,ReadAction.PANEL,""))
            assertNull(detail(2,"已选规格：红色").rebind(old,n,ReadAction.PANEL,""))
            assertNull(detail(2,"已选规格：立即购买").find(ReadAction.PANEL))
            assertNull(detail(2,"确认订单").find(ReadAction.PANEL))
        }
    }

    @Test fun genericConfirmRequiresPickerProvenanceAndNoPurchaseAlternative() {
        for (site in listOf(Store.JD,Store.TB)) {
            val item=CartTarget("运动旗舰店","X201",listOf("EU42"),1)
            fun sheet(extra:String)=screen(site,2,node("运动旗舰店",70,375),node("X201运动鞋",75,510),
                node("尺码",65,720),node("EU42",80,855,190,70,true).put("selected",true),
                node("数量1",700,1400),node(extra,65,1590),node("确定",80,1800,830,95,true))
            val p=sheet("")
            assertNull(sheet("无货").binding(item,item.specs,fromPicker=true))
            assertTrue(SkuEntry.opened(p))
            assertNull(p.addButton())
            assertNull(p.binding(item,item.specs))
            assertNotNull(p.binding(item,item.specs,fromPicker=true))
            for (label in listOf("立即购买","提交订单","确认支付","同意","开通")) {
                assertNull(sheet(label).binding(item,item.specs,fromPicker=true))
            }
        }
    }
}
