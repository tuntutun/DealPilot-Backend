"""Replay 0.5.89 count loss and product-logo false selection, across layouts."""
import copy
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import test_guided_shopping
from PIL import Image, ImageDraw
import guided_cart_image as image
import guided_pages as pages
import guided_user_cart as basket

FIXTURES=Path(__file__).parent/'fixtures/cart-jd-090'
EVIDENCE=json.loads((FIXTURES/'evidence.json').read_text())


def frame(case):
    return {'width':EVIDENCE['width'],'height':EVIDENCE['height'],
            'observation_id':case['ref'],'screenshot_path':str(FIXTURES/case['image']),
            'targets':[{'id':'checkout','text':'领券结算(1)',
                        'bounds':[968,2614,1204,2660],'center':[1086,2637]}]}


class Cart090ReplayTests(unittest.TestCase):
    def test_all_three_saved_captures_keep_actual_selected_product_and_footer_price(self):
        for case in EVIDENCE['cases']:
            with self.subTest(frame=case['ref']):
                runtime=Mock()
                runtime._frame_words.return_value=copy.deepcopy(case['records'])
                runtime.text_reader.read_crop.return_value=[]
                runtime.engine.call.return_value=copy.deepcopy(case['answer'])
                facts=basket.read(runtime,'task',{'platform':'JD','user_cart_ack':'confirmed'},
                                  frame(case),lambda:True)
                self.assertEqual(facts['basket_total_minor'],406700)
                self.assertEqual(facts['selected_count'],1)
                self.assertEqual(len(facts['selected_items']),1)
                item=facts['selected_items'][0]
                self.assertIn('17 Max',item['title'])
                self.assertNotIn('Ultra',item['title'])
                self.assertEqual(item['spec'],'晴空蓝、16+256')
                self.assertEqual(item['quantity'],1)
                self.assertTrue(facts['item_details_complete'])
                self.assertEqual(facts['total_evidence'][0]['text'],'y4067.00')
                self.assertEqual(facts['total_evidence'][0]['source_frame_ref'],case['ref'])
                self.assertEqual(facts['threshold_promotions']['discount_total_minor'],53200)

    def test_missing_caption_count_does_not_invent_count_or_ignore_conflicting_count(self):
        case=EVIDENCE['cases'][0];current=frame(case)
        model=case['answer']['data']['cart'];words=case['records']
        for count,conflict in [(None,[]),(1,['selected_count']),(2,[])]:
            facts={'selected_count':count,'cart_total_minor':None,'footer_conflicts':conflict}
            basket.recover_footer_total(facts,model,words,current,None)
            self.assertIsNone(facts['cart_total_minor'])
        # The known count can come from the same capture's native footer;
        # the model and independent amount OCR are still required to agree.
        facts={'selected_count':1,'cart_total_minor':None}
        basket.recover_footer_total(facts,{**model,'total_minor':406800},words,current,None)
        self.assertIsNone(facts['cart_total_minor'])

    def test_footer_geometry_and_price_provenance_remain_required(self):
        case=EVIDENCE['cases'][0];current=frame(case);model=case['answer']['data']['cart']
        for mutation in ('second_checkout','conflicting_count','old_checkout','missing_decimal','item_price_only'):
            with self.subTest(mutation=mutation):
                words=copy.deepcopy(case['records'])
                caption=next(row for row in words if row['text']=='领券结算()')
                total=next(row for row in words if row['text']=='y4067.00')
                if mutation=='second_checkout':
                    words.append({**caption,'bounds':[900,2500,1200,2540]})
                elif mutation=='conflicting_count':caption['text']='领券结算(2)'
                elif mutation=='old_checkout':caption['source_frame_ref']='older-capture'
                elif mutation=='missing_decimal':total['text']='y406700'
                else:words.remove(total)
                facts={'selected_count':1,'cart_total_minor':None}
                basket.recover_footer_total(facts,model,words,current,None)
                self.assertIsNone(facts['cart_total_minor'])

    def test_model_local_selection_disagreement_keeps_amount_but_withholds_item(self):
        case=EVIDENCE['cases'][-1];current=frame(case);runtime=Mock()
        runtime.engine.call.return_value=copy.deepcopy(case['answer'])
        runtime.text_reader.read_crop.return_value=[]
        selected_title=case['answer']['data']['cart']['product_title']
        for title,spec in [('华为 MateBook Pro X90','32GB+1TB'),(selected_title,'白色、16+512')]:
            facts={'selected_count':1,'cart_total_minor':406700,'title':'旧商品','spec':'旧规格'}
            wrong={'title':title,'spec':spec,'quantity':1,'selected':True}
            with patch.object(basket,'visible_image_rows',return_value=[wrong]):
                rows=basket._model_rows(runtime,'task','JD',current,case['records'],facts,[],lambda:True)
            basket._complete(facts,rows,case['records'],current,False,{},'confirmed','new')
            self.assertEqual(facts['basket_total_minor'],406700)
            self.assertEqual(facts['selected_items'],[])
            self.assertIsNone(facts['title'])
            self.assertIsNone(facts['spec'])
            self.assertTrue(facts['selection_review_required'])
            self.assertEqual(facts['item_selection_conflict']['reason'],'model_and_local_selection_disagree')
        facts={'selected_count':1,'cart_total_minor':406700}
        right={'title':selected_title,'spec':'晴空蓝、16GB+256GB','quantity':1,'selected':True}
        with patch.object(basket,'visible_image_rows',return_value=[right]):
            rows=basket._model_rows(runtime,'task','JD',current,case['records'],facts,[],lambda:True)
        self.assertTrue(rows[0]['selected'])
        self.assertNotIn('item_selection_conflict',facts)


class CartGenericIdentityTests(unittest.TestCase):
    def test_measurements_after_model_suffix_are_not_product_generations(self):
        for known,observed in [
            ('小米17 Max 2亿像素徕卡','小米17Max 21亿像素徠卡'),
            ('荣耀Magic8 Pro 2亿像素手机','荣耀Magic8Pro 21亿像素手机'),
            ('示例 Camera Pro 24万像素','示例Camera Pro 241万像素'),
            ('示例平板 Max 12.8英寸','示例平板Max 12.9英寸')]:
            with self.subTest(known=known):self.assertTrue(pages.cart_name_matches(known,observed))
        for known,observed in [
            ('小米17 Max 2亿像素','小米18 Max 2亿像素'),
            ('iPhone17 Pro 手机','iPhone18 Pro 手机'),
            ('相机Pro2 100万像素','相机Pro3 100万像素'),
            ('华为 MateBook X90','华为 MateBook X80')]:
            with self.subTest(known=known):self.assertFalse(pages.cart_name_matches(known,observed))

    def test_checkbox_column_uses_page_alignment_across_sizes_not_a_fixed_coordinate(self):
        for width,ratio in [(600,.05),(900,.09)]:
            with self.subTest(width=width),tempfile.TemporaryDirectory() as folder:
                height=1200;center=round(width*ratio);radius=round(width*.025)
                pic=Image.new('RGB',(width,height),'white');draw=ImageDraw.Draw(pic)
                for y in (220,700):
                    draw.ellipse((center-radius,y-radius,center+radius,y+radius),outline=(160,160,160),width=3)
                draw.ellipse((center-radius,400-radius,center+radius,400+radius),fill=(255,60,30))
                logo=round(width*.135);lr=round(width*.012)
                draw.rounded_rectangle((logo-lr,500-lr,logo+lr,500+lr),radius=4,fill=(245,125,35))
                path=Path(folder)/'layout.png';pic.save(path)
                current={'screenshot_path':str(path),'width':width,'height':height}
                actual=image._checkbox(current,[0,350,width,450])
                self.assertIsNotNone(actual)
                self.assertLess(abs((actual[0]+actual[2])/2-center),3)
                self.assertIsNone(image._checkbox(current,[0,460,width,550]))

    def test_no_empty_rings_requires_checkmark_not_only_brand_coloured_fill(self):
        with tempfile.TemporaryDirectory() as folder:
            pic=Image.new('RGB',(600,1000),'white');draw=ImageDraw.Draw(pic)
            draw.ellipse((25,325,65,365),fill=(255,60,30))
            draw.line([(34,345),(42,353),(57,336)],fill='white',width=4)
            draw.rounded_rectangle((25,490,55,520),radius=5,fill=(245,125,35))
            path=Path(folder)/'filled.png';pic.save(path)
            current={'screenshot_path':str(path),'width':600,'height':1000}
            self.assertIsNotNone(image._checkbox(current,[0,300,600,390]))
            self.assertIsNone(image._checkbox(current,[0,450,600,550]))

    def test_equally_supported_columns_cannot_authorize_an_unmarked_coloured_dot(self):
        # Change row positions too: set iteration order must not decide which
        # equally supported column is trusted as the checkbox column.
        for offset in range(6):
            with self.subTest(offset=offset),tempfile.TemporaryDirectory() as folder:
                pic=Image.new('RGB',(600,1000),'white');draw=ImageDraw.Draw(pic)
                for x in (35,75):
                    for y in (200+offset,600+offset):
                        draw.ellipse((x-11,y-11,x+11,y+11),outline=(160,160,160),width=3)
                draw.ellipse((64,390,86,412),fill=(245,125,35))
                draw.ellipse((15,325,55,365),fill=(255,60,30))
                draw.line([(24,345),(32,353),(47,336)],fill='white',width=4)
                path=Path(folder)/'ambiguous-columns.png';pic.save(path)
                current={'screenshot_path':str(path),'width':600,'height':1000}
                self.assertIsNone(image._checkbox(current,[0,380,600,440]))
                self.assertIsNotNone(image._checkbox(current,[0,300,600,375]))


if __name__=='__main__':unittest.main()
