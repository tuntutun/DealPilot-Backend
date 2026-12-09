"""Synthetic cross-category views; local and model replies do not prove device taps."""
import copy
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from PIL import Image
ROOT=Path(__file__).resolve().parents[1]
sys.path[:0]=[str(ROOT/'app/src/main/python'),str(ROOT/'kernel/DealPilot-Backend'),str(ROOT/'kernel/DealPilot-Algorithm')]
from guided_offer_semantic import SemanticOfferBrowse, normalize, local_action, complete, page_kind
from guided_offer_scan import OfferScan

COMMAND='a'*32
BOX=[820,400,900,440]
CONTEXT=[200,380,950,470]


def control(purpose='EXPAND_DETAILS',label='展开'):
    change={'EXPAND_DETAILS':'MORE_OFFER_DETAILS_VISIBLE','OPEN_OFFERS':'OFFER_VIEW_VISIBLE',
            'SWITCH_SECTION':'REQUESTED_SECTION_SELECTED','CLOSE_VIEW':'OFFER_VIEW_CLOSED'}[purpose]
    return {'purpose':purpose,'label':label,'bounds':BOX[:],'context_bounds':CONTEXT[:],
            'context_text':'优惠明细','expected_change':change,'safe':True,
            'state':'UNSELECTED' if purpose=='SWITCH_SECTION' else 'COLLAPSED'}


def answer(ref,proposal=None,**extra):
    data={'frame_ref':ref,'coordinate_space':'normalized_1000','page_kind':'OFFER_PANEL',
          'page_loaded':True,'obstructed':False,'product_title':None,
          'offer_regions':[{'label':'商品优惠','bounds':[200,300,950,750],'expanded':True,'cutoff':False}],
          'controls':[proposal] if proposal else [],'sections':[],
          'boundary':'CONTINUES' if proposal else 'END','proposal':proposal,
          'verification':{'before_ref':None,'purpose':None,'result':'UNKNOWN','reason':''},'unknowns':[]}
    data.update(extra)
    return {'status':'SUCCESS','data':data,'evidence_refs':[ref],'conflicts':[]}


class SemanticOfferTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.runtime=Mock();self.runtime._guide_current.return_value=True
        self.runtime._frame_words.return_value=[{'text':'优惠明细','bounds':[220,400,600,440]},
                                                {'text':'展开','bounds':BOX[:]}]
        self.context={'guided':{'command_id':COMMAND,'platform':'JD','query':'商品','dispatches':[],
                                 'step':'read_offers'},'runtime':{'side':'SOURCE'}}
        self.browser=SemanticOfferBrowse(self.runtime,'task',self.context,1)

    def frame(self,ref='f1',color='white',package='com.jingdong.app.mall'):
        path=Path(self.temp.name)/(ref+'.png');Image.new('RGB',(1000,1000),color).save(path)
        return {'observation_id':ref,'screenshot_path':str(path),'screenshot_url':'/saved/'+ref,
            'surface':'offer_readonly','readonly_offer_handoff':COMMAND,
            'width':1000,'height':1000,'package':package,'targets':[],
            'native_state':{'packageName':package,'width':1000,'height':1000,'screenReady':True},'input_allowed':True,'ok':True}

    def observed(self,frame,proposal=None,**extra):
        self.runtime.engine.call.return_value=answer(frame['observation_id'],proposal,**extra)
        with patch('guided_offer_semantic.pages.page',return_value='UNKNOWN'):
            return self.browser.inspect(frame,frame)

    def dispatch(self,entry,accepted=True,sent=True):
        self.context['guided']['last_offer_action']={'key':entry['key'],'sent':sent,'accepted':accepted}
        return self.browser.receipt(entry,accepted)

    def test_cross_platform_and_category_are_image_facts_not_special_product_rules(self):
        for i,(platform,package,title) in enumerate((('JD','com.jingdong.app.mall','棉质衬衣'),
            ('TAOBAO_FAMILY','com.taobao.taobao','清洁洗衣液'),('JD','com.jingdong.app.mall','笔记本电脑'))):
            self.context['guided']['platform']=platform
            frame=self.frame(str(i));view=self.observed(frame,control(),product_title=title)
            self.assertEqual(page_kind(view),'OFFER_PANEL')
            action=self.browser.proposal(view,frame)
            self.assertEqual(action['readonly_offer']['handoff_id'],COMMAND)
            self.assertEqual(action['readonly_offer']['bounds'],BOX)
            self.assertNotIn('amount_minor',action)

    def test_current_frame_dimensions_closed_purpose_and_context_are_required(self):
        frame=self.frame();view=self.observed(frame,control())
        for mutation in ('ref','unsafe','bounds','context','purpose','change','state','ambiguous'):
            data=copy.deepcopy(view['semantic_offer']);proposal=data['proposal'];records=copy.deepcopy(self.runtime._frame_words.return_value)
            if mutation=='ref':data['frame_ref']='old'
            elif mutation=='unsafe':proposal['label']='立即领取'
            elif mutation=='bounds':proposal['bounds']=[0,0,900,700]
            elif mutation=='context':proposal['context_text']='另一卡的优惠'
            elif mutation=='purpose':proposal['purpose']='ADD_TO_CART'
            elif mutation=='change':proposal['expected_change']='OFFER_VIEW_CLOSED'
            elif mutation=='state':proposal['state']='UNKNOWN'
            else:records.append({'text':'展开','bounds':[825,400,905,440]})
            with self.subTest(mutation=mutation):
                self.assertIsNone(local_action(data,frame,frame,records,COMMAND))
        self.assertIsNone(self.browser.proposal({**view,'observation_id':'different'},frame))

    def test_unlabelled_arrow_requires_unique_exact_native_or_visual_target(self):
        frame=self.frame();proposal=control(label='')
        frame['targets']=[{'id':'arrow','class':'android.widget.ImageView','text':'','bounds':BOX[:],'clickable':True}]
        view=self.observed(frame,proposal)
        self.assertTrue(self.browser.proposal(view,frame))
        frame['targets'].append(copy.deepcopy(frame['targets'][0]))
        self.assertIsNone(self.browser.proposal({**view,'targets':frame['targets']},frame))
        frame['targets']=[];self.runtime._frame_words.return_value.append({'text':'›','bounds':BOX[:]})
        for glyph in ('›','》'):
            self.runtime._frame_words.return_value[-1]['text']=glyph
            self.assertEqual(self.browser.proposal({**view,'targets':[]},frame)['readonly_offer']['label'],glyph)
        self.runtime._frame_words.return_value[-1]['bounds']=[800,400,810,440]
        self.assertIsNone(self.browser.proposal({**view,'targets':[]},frame))

    def test_adjacent_unsafe_control_and_clickable_mixed_parent_do_not_get_the_tap(self):
        frame=self.frame();view=self.observed(frame,control())
        view['targets']=[{'id':'parent','text':'','bounds':CONTEXT[:],'clickable':True},
                         {'id':'claim','text':'立即领取','bounds':[910,400,945,440],'clickable':False}]
        self.assertIsNone(self.browser.proposal(view,frame))
        view['targets']=[{'id':'buy','text':'立即购买','bounds':BOX[:],'clickable':True}]
        self.assertIsNone(self.browser.proposal(view,frame))
        view['targets']=[{'id':'buy','text':'立即购买','bounds':[910,900,990,950],'clickable':True}]
        self.assertIsNotNone(self.browser.proposal(view,frame))

    def test_quantized_unlabelled_arrow_snaps_only_to_one_small_control_with_safe_parent(self):
        frame=self.frame();proposed=control(label='');proposed['bounds']=[821,399,899,441]
        frame['targets']=[{'id':'arrow','class':'android.widget.ImageView','text':'','bounds':BOX[:],'clickable':False},
                          {'id':'row','class':'android.view.View','text':'','bounds':[800,390,920,450],'clickable':True}]
        view=self.observed(frame,proposed)
        self.assertEqual(self.browser.proposal(view,frame)['readonly_offer']['bounds'],BOX)
        view['targets'].append({'id':'row2','text':'','bounds':[810,395,910,445],'clickable':True})
        self.assertIsNone(self.browser.proposal(view,frame))
        view['targets']=frame['targets'][:2]
        view['semantic_offer']['proposal']['bounds']=[795,399,819,441]
        self.assertIsNone(self.browser.proposal(view,frame))  # Nearby is insufficient.

    def test_non_readonly_capture_and_old_handoff_cannot_receive_semantic_page_permission(self):
        for key,value in (('surface','detail'),('readonly_offer_handoff','b'*32)):
            frame=self.frame(key);frame[key]=value
            self.assertFalse(self.browser.inspect(frame,frame)['semantic_offer']['valid'])
        self.runtime.engine.call.assert_not_called()

    def test_labelled_control_also_snaps_quantized_bounds_and_never_just_overlaps(self):
        frame=self.frame();proposed=control();proposed['bounds']=[821,399,899,441]
        view=self.observed(frame,proposed)
        self.assertEqual(self.browser.proposal(view,frame)['readonly_offer']['bounds'],BOX)
        view['semantic_offer']['proposal']['bounds']=[810,400,890,440]
        self.assertIsNone(self.browser.proposal(view,frame))

    def test_cached_inspection_cannot_bypass_a_narrower_allowed_purpose(self):
        frame=self.frame();view=self.observed(frame,control('CLOSE_VIEW','关闭'))
        self.assertEqual(view['semantic_offer']['proposal']['purpose'],'CLOSE_VIEW')
        scoped=self.browser.inspect(frame,frame,purposes=['OPEN_OFFERS','EXPAND_DETAILS','SWITCH_SECTION'])
        self.assertIsNone(scoped['semantic_offer']['proposal'])
        self.assertEqual(self.runtime.engine.call.call_count,1)

    def test_detail_and_cart_requests_only_offer_opening_and_keep_target_proof(self):
        for kind in ('PRODUCT_DETAIL','CART'):
            with self.subTest(kind=kind):
                frame=self.frame(kind)
                self.runtime.engine.call.return_value=answer(kind,control('OPEN_OFFERS'),page_kind=kind)
                with patch('guided_offer_semantic.pages.page',return_value=kind):
                    view=self.browser.inspect(frame,frame,purposes=['OPEN_OFFERS','EXPAND_DETAILS','SWITCH_SECTION'])
                request=self.runtime.engine.call.call_args.args[2]
                self.assertEqual(request['allowed_purposes'],['OPEN_OFFERS'])
                self.assertEqual(request['target_grounding_rules'],{
                    'bounds_source':'copy_actual_same_frame_ocr_or_native_control_bounds',
                    'coordinate_space':'normalized_1000','allow_enlarged_or_guessed_bounds':False,
                    'empty_label_allowed_for':'unlabelled_native_ImageView_only',
                    'ocr_label':'copy_exact_record_text_including_arrow_glyph',
                    'context_text':'copy_exact_local_ocr_record_text'})
                self.assertEqual(self.browser.proposal(view,frame)['readonly_offer']['purpose'],'OPEN_OFFERS')
                bad=copy.deepcopy(view);bad['semantic_offer']['proposal']['context_text']='另一商品优惠'
                self.assertIsNone(self.browser.proposal(bad,frame))

    def test_detail_expansion_is_rejected_with_reason_for_new_and_legacy_cached_answers(self):
        for cached in (False,True):
            with self.subTest(cached=cached):
                frame=self.frame('cached' if cached else 'new')
                reply=answer(frame['observation_id'],control(),page_kind='PRODUCT_DETAIL')
                if cached:
                    self.browser.state['inspections'][frame['observation_id']]=normalize(reply,frame)
                self.runtime.engine.call.return_value=reply
                before=self.runtime.engine.call.call_count
                with patch('guided_offer_semantic.pages.page',return_value='PRODUCT_DETAIL'):
                    view=self.browser.inspect(frame,frame,purposes=['OPEN_OFFERS','EXPAND_DETAILS','SWITCH_SECTION'])
                data=view['semantic_offer']
                self.assertIsNone(data['proposal'])
                self.assertEqual(data['proposal_rejection']['purpose'],'EXPAND_DETAILS')
                self.assertEqual(data['proposal_rejection']['allowed_purposes'],['OPEN_OFFERS'])
                self.assertIsNone(self.browser.reserve(view,frame))
                self.assertEqual(self.runtime.engine.call.call_count-before,0 if cached else 1)
                self.assertTrue(any(call.kwargs.get('data',{}).get('reason')=='proposal_rejected'
                                    for call in self.runtime.store.event.call_args_list))

    def test_unknown_page_is_inspected_but_returned_page_still_limits_actions(self):
        frame=self.frame('unknown-detail')
        view=self.observed(frame,control(),page_kind='PRODUCT_DETAIL')
        self.assertIn('EXPAND_DETAILS',self.runtime.engine.call.call_args.args[2]['allowed_purposes'])
        self.assertIsNone(view['semantic_offer']['proposal'])
        self.assertEqual(view['semantic_offer']['proposal_rejection']['page_kind'],'PRODUCT_DETAIL')
        panel=self.frame('unknown-panel','red');view=self.observed(panel,control())
        self.assertEqual(self.browser.proposal(view,panel)['readonly_offer']['purpose'],'EXPAND_DETAILS')

    def test_known_panel_has_panel_actions_and_explicit_close_can_inspect_opaque_viewer(self):
        frame=self.frame('panel')
        self.runtime.engine.call.return_value=answer('panel',control())
        with patch('guided_offer_semantic.pages.page',return_value='OFFER_PANEL'):
            view=self.browser.inspect(frame,frame,purposes=['OPEN_OFFERS','EXPAND_DETAILS','SWITCH_SECTION'])
        self.assertEqual(self.runtime.engine.call.call_args.args[2]['allowed_purposes'],['EXPAND_DETAILS','SWITCH_SECTION'])
        self.assertIsNotNone(self.browser.proposal(view,frame))
        close=self.frame('close','red')
        self.runtime.engine.call.return_value=answer('close',control('CLOSE_VIEW','关闭'))
        self.runtime._frame_words.return_value[1]['text']='关闭'
        with patch('guided_offer_semantic.pages.page',return_value='PRODUCT_DETAIL'):
            view=self.browser.inspect(close,close,purposes=['CLOSE_VIEW'])
        self.assertEqual(self.runtime.engine.call.call_args.args[2]['allowed_purposes'],['CLOSE_VIEW'])
        self.assertEqual(self.browser.proposal(view,close)['readonly_offer']['purpose'],'CLOSE_VIEW')

    def test_open_verification_can_find_panel_over_unchanged_native_detail_tree(self):
        purposes=['OPEN_OFFERS','EXPAND_DETAILS','SWITCH_SECTION']
        first=self.frame('detail');self.runtime.engine.call.return_value=answer('detail',control('OPEN_OFFERS'),page_kind='PRODUCT_DETAIL')
        with patch('guided_offer_semantic.pages.page',return_value='PRODUCT_DETAIL'):
            before=self.browser.inspect(first,first,purposes=purposes)
        entry=self.browser.reserve(before,first);self.assertTrue(self.dispatch(entry))
        second=self.frame('opened','red')
        self.runtime.engine.call.return_value=answer('opened',control(),verification={
            'before_ref':'detail','purpose':'OPEN_OFFERS','result':'ACHIEVED','reason':'优惠面板已打开'})
        previous={'frame':first,'digest':entry['digest'],'action':entry['action']}
        with patch('guided_offer_semantic.pages.page',return_value='PRODUCT_DETAIL'):
            after=self.browser.inspect(second,second,previous=previous,purposes=purposes)
        self.assertEqual(self.runtime.engine.call.call_args.args[2]['allowed_purposes'],purposes)
        self.assertIsNone(self.browser.reserve(after,second))  # Sent is not yet verified.
        self.assertTrue(self.browser.verify(entry,first,after,second))
        next_entry=self.browser.reserve(after,second)
        self.assertEqual(next_entry['action']['readonly_offer']['purpose'],'EXPAND_DETAILS')

    def test_scoped_fresh_inspection_never_releases_sent_or_unknown_attempt(self):
        first=self.frame('first');view=self.observed(first,control('OPEN_OFFERS'),page_kind='PRODUCT_DETAIL')
        entry=self.browser.reserve(view,first)
        for state in ('sent','unknown'):
            with self.subTest(state=state):
                entry['state']=state
                frame=self.frame(state,'red')
                self.runtime.engine.call.return_value=answer(state,control('OPEN_OFFERS'),page_kind='PRODUCT_DETAIL')
                with patch('guided_offer_semantic.pages.page',return_value='PRODUCT_DETAIL'):
                    current=self.browser.inspect(frame,frame,purposes=['OPEN_OFFERS'])
                self.assertIsNone(self.browser.reserve(current,frame))
                self.assertEqual(len(self.browser.state['attempts']),1)

    def test_final_close_has_reserved_capacity_for_its_fifth_image_postcheck(self):
        self.browser.state['inspections'].update({str(i):{} for i in range(4)})
        previous=self.frame('previous');after=self.frame('closed','red')
        proposed=control('CLOSE_VIEW','关闭');action={'readonly_offer':{**proposed,'frame_ref':'previous','handoff_id':COMMAND}}
        entry={'state':'sent','action':action,'digest':'different'}
        self.runtime.engine.call.return_value=answer('closed',page_kind='PRODUCT_DETAIL',offer_regions=[],
            verification={'before_ref':'previous','purpose':'CLOSE_VIEW','result':'ACHIEVED','reason':'商品详情已返回'})
        view=self.browser.inspect(after,after,previous={'frame':previous,'digest':'different','action':action},purposes=['CLOSE_VIEW'])
        self.assertTrue(self.browser.verify(entry,previous,view,after))
        self.assertEqual(self.runtime.engine.call.call_count,1)

    def test_completed_tabs_are_context_only_and_cannot_override_current_cutoff_or_trigger_repeat(self):
        frame=self.frame();proposal=control('SWITCH_SECTION','展开')
        coverage={'tabs':{'main':{'visited':['展开'],'completed':['展开'],'evidence_refs':{'展开':['old']}}}}
        self.runtime.engine.call.return_value=answer('f1',proposal)
        view=self.browser.inspect(frame,frame,coverage=coverage)
        self.assertEqual(self.runtime.engine.call.call_args.args[2]['prior_coverage'],coverage)
        self.assertIsNone(self.browser.proposal(view,frame))
        view['semantic_offer']['boundary']='END'
        self.assertTrue(complete(view['semantic_offer']))
        view['semantic_offer']['offer_regions'][0]['cutoff']=True
        self.assertFalse(complete(view['semantic_offer']))

    def test_same_frame_is_read_once_and_changed_frame_does_not_imply_success(self):
        first=self.frame();view=self.observed(first,control());entry=self.browser.reserve(view,first)
        self.assertTrue(self.dispatch(entry));self.assertIsNone(self.browser.reserve(view,first))
        self.browser.inspect(first,first);self.assertEqual(self.runtime.engine.call.call_count,1)
        second=self.frame('f2','red')
        self.runtime.engine.call.return_value=answer('f2',verification={
            'before_ref':'f1','purpose':'EXPAND_DETAILS','result':'NOT_ACHIEVED','reason':'只有轮播图变化'})
        after=self.browser.inspect(second,second,{'frame':first,'digest':entry['digest'],'action':entry['action']})
        self.assertFalse(self.browser.verify(entry,first,after,second))
        self.assertIsNone(self.browser.proposal(after,second))
        self.assertFalse(self.runtime.engine.call.call_args.args[2]['image_roles'][1]['coordinates_apply'])

    def test_repeated_pixels_stop_without_a_second_model_call_or_dispatch(self):
        first=self.frame();view=self.observed(first,control());entry=self.browser.reserve(view,first);self.dispatch(entry)
        second=self.frame('same','white')
        after=self.browser.inspect(second,second,{'frame':first,'digest':entry['digest'],'action':entry['action']})
        self.assertEqual(after['semantic_offer']['reason'],'unchanged_image')
        self.assertEqual(self.runtime.engine.call.call_count,1)
        self.assertFalse(self.browser.verify(entry,first,after,second))

    def test_at_most_two_actions_survive_reinstantiation_and_pending_never_replays(self):
        for i,color in enumerate(('white','red')):
            frame=self.frame(str(i),color);view=self.observed(frame,control())
            entry=self.browser.reserve(view,frame);self.assertIsNotNone(entry)
            recreated=SemanticOfferBrowse(self.runtime,'task',self.context,2)
            self.assertIsNone(recreated.reserve(view,frame))
            self.dispatch(entry);entry['state']='verified'
        third=self.frame('third','blue');view=self.observed(third,control())
        self.assertIsNone(self.browser.reserve(view,third));self.assertEqual(len(self.browser.state['attempts']),2)

    def test_missing_entry_two_inspections_include_verification_and_survive_recreation(self):
        self.browser.limit_inspections(2)
        first=self.frame();view=self.observed(first,control('OPEN_OFFERS'),page_kind='PRODUCT_DETAIL',offer_regions=[])
        request=self.runtime.engine.call.call_args.args[2]
        self.assertEqual(request['remaining_actions'],1)
        entry=self.browser.reserve(view,first);self.assertIsNotNone(entry)
        self.assertTrue(self.dispatch(entry))
        second=self.frame('opened','red')
        self.runtime.engine.call.return_value=answer('opened',control(),verification={
            'before_ref':'f1','purpose':'OPEN_OFFERS','result':'ACHIEVED','reason':'优惠面板已打开'})
        after=self.browser.inspect(second,second,{'frame':first,'digest':entry['digest'],'action':entry['action']})
        self.assertTrue(self.browser.verify(entry,first,after,second))
        self.assertEqual(self.runtime.engine.call.call_args.args[2]['remaining_actions'],0)
        recreated=SemanticOfferBrowse(self.runtime,'task',self.context,2)
        self.assertIsNone(recreated.reserve(after,second))
        third=self.frame('third','blue')
        self.assertEqual(recreated.inspect(third,third)['semantic_offer']['reason'],'inspection_limit')
        self.assertEqual(self.runtime.engine.call.call_count,2)
        self.assertEqual(len(recreated.state['attempts']),1)

    def test_missing_entry_failed_inspection_consumes_budget_without_authorizing(self):
        self.browser.limit_inspections(2)
        first=self.frame();self.runtime.engine.call.side_effect=RuntimeError('unavailable')
        view=self.browser.inspect(first,first)
        self.assertIsNone(self.browser.reserve(view,first))
        second=self.frame('second','red');self.browser.inspect(second,second)
        third=self.frame('third','blue');self.browser.inspect(third,third)
        self.assertEqual(self.runtime.engine.call.call_count,2)
        self.assertEqual(self.browser.state['attempts'],[])

    def test_unknown_receipt_and_explicit_rejection_stop_without_replay(self):
        frame=self.frame();view=self.observed(frame,control());entry=self.browser.reserve(view,frame)
        self.assertFalse(self.browser.receipt(entry,False));self.assertEqual(entry['state'],'unknown')
        self.assertIsNone(self.browser.reserve(view,frame))
        self.assertFalse(self.dispatch(entry,False,False));self.assertTrue(self.browser.state['stopped'])

    def test_partial_regions_sections_and_unknown_boundary_never_complete(self):
        frame=self.frame();data=normalize(answer('f1'),frame);self.assertTrue(complete(data))
        for mutation in ('cutoff','folded','section','boundary','unknown','control'):
            changed=copy.deepcopy(data)
            if mutation=='cutoff':changed['offer_regions'][0]['cutoff']=True
            elif mutation=='folded':changed['offer_regions'][0]['expanded']=False
            elif mutation=='section':changed['sections']=[{'label':'未读栏目','complete':False}]
            elif mutation=='boundary':changed['boundary']='UNKNOWN'
            elif mutation=='unknown':changed['unknowns']=['边缘文字不可读']
            else:changed['controls']=[control()]
            self.assertFalse(complete(changed),mutation)

    def test_close_button_unknown_state_is_not_unread_offer_content(self):
        data=normalize(answer('f1'),self.frame())
        close=control('CLOSE_VIEW','关闭');close['state']='UNKNOWN';data['controls']=[close]
        self.assertTrue(complete(data))
        data['controls'].append(control())
        self.assertFalse(complete(data))

    def test_last_image_audit_does_not_promote_prior_stationary_tabs_to_complete(self):
        scan=OfferScan(self.runtime,'task',self.context,1)
        self.context['guided']['offer_evidence']=[
            {'ref':'earlier','scope':'detail','image_signature':'earlier-pixels'},
            {'ref':'current','scope':'detail','image_signature':'current-pixels'}]
        scan.completed_routes.update({'offers / first','offers / second'})
        scan.semantic.state['inspections']['current']={'valid':True,'frame_ref':'current','image_digest':'current-pixels'}
        scan.note_unreviewed_history()
        self.assertEqual(scan.issues,['其他已存页面完整性未逐页核实'])
        self.assertEqual(self.context['guided']['offer_unreviewed_frames']['detail'],['earlier'])
        self.runtime.engine.call.assert_not_called()
        self.runtime._guide_action.assert_not_called()

    def test_duplicate_pixels_already_audited_do_not_create_a_history_gap(self):
        scan=OfferScan(self.runtime,'task',self.context,1)
        self.context['guided']['offer_evidence']=[{'ref':r,'scope':'detail','image_signature':'same-pixels'}
                                                 for r in ('first','second')]
        scan.semantic.state['inspections']['audit']={'valid':True,'frame_ref':'audit','image_digest':'same-pixels'}
        scan.note_unreviewed_history();self.assertEqual(scan.issues,[])

    def test_protected_obstructed_failed_and_out_of_frame_proposals_never_authorize(self):
        frame=self.frame()
        for changed in ({'page_kind':'PROTECTED'},{'obstructed':True},{'page_loaded':False},
                        {'frame_ref':'old'},{'coordinate_space':'native_pixels'}):
            self.assertIsNone(normalize(answer('f1',control(),**changed),frame))
        proposed=control();proposed['bounds']=[-1,0,100,100]
        self.assertIsNone(normalize(answer('f1',proposed),frame))

    def test_offer_scan_captures_new_post_image_and_verifies_before_completion(self):
        first=self.frame();after=self.frame('after','red')
        self.runtime.engine.call.side_effect=[answer('f1',control()),answer('after',verification={
            'before_ref':'f1','purpose':'EXPAND_DETAILS','result':'ACHIEVED','reason':'同一优惠展开了完整说明'})]
        scan=OfferScan(self.runtime,'task',self.context,1);scan.package=first['package']
        scan.capture=Mock(side_effect=[(first,first),(after,after)]);scan.read=Mock(return_value=after)
        def dispatch(view,action,key):
            self.context['guided']['last_offer_action']={'key':key,'sent':True,'accepted':True};return True
        scan.action=Mock(side_effect=dispatch)
        with patch('guided_offer_semantic.pages.page',return_value='UNKNOWN'):
            result=scan.semantic_flow(first)
        self.assertEqual(scan.capture.call_count,2)
        self.assertTrue(all(c.kwargs['readonly_offer'] for c in scan.capture.call_args_list))
        self.assertEqual(scan.action.call_count,1)
        self.assertTrue(complete(result['semantic_offer']));self.assertFalse(scan.issues)
        self.assertEqual([e['ref'] for e in self.context['guided']['offer_evidence']],['f1','after'])

    def test_missing_rule_entry_opens_only_after_bound_proposal_and_fresh_postcheck(self):
        first=self.frame();after=self.frame('opened','red')
        self.runtime.engine.call.side_effect=[
            answer('f1',control('OPEN_OFFERS','展开'),page_kind='PRODUCT_DETAIL',offer_regions=[]),
            answer('opened',verification={'before_ref':'f1','purpose':'OPEN_OFFERS',
                'result':'ACHIEVED','reason':'已打开优惠面板'})]
        scan=OfferScan(self.runtime,'task',self.context,1)
        scan.capture=Mock(side_effect=[(first,first),(after,after)])
        scan.read=Mock(return_value=after)
        def dispatch(view,action,key):
            self.context['guided']['last_offer_action']={'key':key,'sent':True,'accepted':True}
            return True
        scan.action=Mock(side_effect=dispatch)
        with patch('guided_offer_scan.pages.page',return_value='PRODUCT_DETAIL'):
            scan.run(first,first)
        self.assertEqual(self.runtime.engine.call.call_count,2)
        self.assertEqual(scan.action.call_count,1)
        self.assertEqual(scan.action.call_args.args[1]['native_intent'],'BROWSE_OFFER_READONLY')
        self.assertTrue(all(call.kwargs.get('readonly_offer') for call in scan.capture.call_args_list))
        self.assertEqual(self.context['guided']['offer_scan_result'],
            {'opened':True,'frames':1,'needs_manual_recovery':False,'entry_result':'entry_not_found'})
        self.assertEqual(scan.semantic.state['attempts'][0]['state'],'verified')
        self.assertEqual(scan.semantic.state['inspection_limit'],2)
        self.assertNotIn('offer_entry_absent',self.context['guided'])

    def test_cart_without_a_found_entry_records_a_gap_and_calls_no_model(self):
        first=self.frame();guide=self.context['guided'];guide.update(cart_ref='cart',cart_capture_binding={'saved':'proof'},
            cart={'basket_total_minor':2139900,'verification':'image_verified'})
        original=copy.deepcopy(guide['cart'])
        scan=OfferScan(self.runtime,'task',self.context,1,scope='cart:cart');scan.action=Mock()
        with patch('guided_offer_scan.pages.browse_links',return_value={}),patch('guided_offer_scan.pages.entry',return_value=None),\
             patch('guided_offer_scan.pages.page',return_value='CART'),patch('guided_user_cart.same_capture',return_value=True):
            scan.cart(first)
        self.runtime.engine.call.assert_not_called();scan.action.assert_not_called()
        self.assertEqual(guide['cart'],original)
        self.assertNotEqual(guide['cart_offer_coverage'],'complete')

    @patch('guided_offer_scan.USE_MODEL_IN_CART',True)
    def test_confirmed_cart_missing_entry_uses_only_offer_browse_and_keeps_verified_quote(self):
        # The model entry search is off by default (USE_MODEL_IN_CART); its path stays tested.
        first=self.frame();after=self.frame('offers','red')
        self.runtime.device.observe.return_value=first
        guide=self.context['guided'];guide.update(cart_ref='cart',cart_capture_binding={'saved':'proof'},
            cart={'basket_total_minor':2139900,'verification':'image_verified'})
        original=copy.deepcopy(guide['cart'])
        self.runtime.engine.call.side_effect=[answer('f1',control('OPEN_OFFERS'),page_kind='CART',offer_regions=[]),
            answer('offers',verification={'before_ref':'f1','purpose':'OPEN_OFFERS','result':'ACHIEVED','reason':'展开优惠内容'})]
        scan=OfferScan(self.runtime,'task',self.context,1,scope='cart:cart')
        scan.capture=Mock(side_effect=[(first,first),(after,after)]);scan.read=Mock(return_value=after)
        scan.restore=Mock(return_value=True)
        def dispatch(view,action,key):
            guide['last_offer_action']={'key':'cart:cart:'+key,'sent':True,'accepted':True};return True
        scan.action=Mock(side_effect=dispatch)
        with patch('guided_offer_scan.pages.browse_links',return_value={}),patch('guided_offer_scan.pages.entry',return_value=None),\
             patch('guided_offer_scan.pages.page',return_value='CART'),patch('guided_user_cart.same_capture',return_value=True):
            scan.cart(first)
        self.assertEqual(guide['cart'],original)
        self.assertEqual(guide['cart_offer_coverage'],'complete')
        self.assertEqual(scan.action.call_count,1)
        self.assertEqual(scan.action.call_args.args[1]['native_intent'],'BROWSE_OFFER_READONLY')
        scan.restore.assert_called_once_with('CART')

    def test_changed_or_unconfirmed_cart_never_receives_semantic_entry_permission(self):
        first=self.frame();guide=self.context['guided'];guide.update(cart_ref='cart',cart_capture_binding={'saved':'proof'},
            cart={'basket_total_minor':2139900,'verification':'image_verified'})
        scan=OfferScan(self.runtime,'task',self.context,1,scope='cart:cart');scan.semantic_flow=Mock()
        with patch('guided_offer_scan.pages.browse_links',return_value={}),patch('guided_offer_scan.pages.entry',return_value=None),\
             patch('guided_user_cart.same_capture',return_value=False):
            scan.cart(first)
        scan.semantic_flow.assert_not_called();self.assertEqual(guide['cart']['basket_total_minor'],2139900)

    def test_restore_rebinds_ordinary_capture_with_unique_scope_before_legacy_close(self):
        readonly=self.frame();ordinary={**readonly,'surface':'detail','observation_id':'ordinary'}
        detail={**ordinary,'observation_id':'returned','kind':'PRODUCT_DETAIL'}
        scan=OfferScan(self.runtime,'task',self.context,1);scan.package=readonly['package']
        scan.read=Mock(return_value=ordinary);scan.probe=Mock(return_value=(ordinary,ordinary))
        scan.action=Mock(return_value=True);scan.after=Mock(return_value=detail)
        with patch('guided_offer_scan.pages.page',side_effect=lambda o:o.get('kind','OFFER_PANEL')),\
             patch('guided_offer_scan.pages.texts',return_value=[]),\
             patch('guided_offer_scan.pages.detail_title',return_value=None),\
             patch('guided_offer_scan.surface_name',side_effect=lambda o:None if o.get('kind')=='PRODUCT_DETAIL' else '优惠明细'),\
             patch('guided_offer_scan.viewer.close',return_value={'type':'tap','native_intent':'CLOSE_OFFER_VIEW'}):
            for _ in range(2):
                scan.observation=readonly
                self.assertTrue(scan.restore('PRODUCT_DETAIL'))
        scopes=[c.args[1] for c in scan.probe.call_args_list]
        self.assertEqual(len(set(scopes)),2)
        self.assertTrue(all(s.startswith('semantic-restore-known:ordinary:') for s in scopes))
        self.assertTrue(all(c.args[0]['surface']=='detail' for c in scan.action.call_args_list))


if __name__=='__main__':unittest.main()
