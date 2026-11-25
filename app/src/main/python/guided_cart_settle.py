"""Bounded, read-only fresh captures while the platform calculates cart offers."""
import time

import guided_pages as pages
import guided_user_cart as cart

WAITS = (.5, 1., 2.)
MAX_SECONDS = 12.


def settle(runtime, task_id, context, generation, observation, frame):
    guide=context['guided']
    pending=cart.calculation_pending(frame,runtime._frame_words(frame))
    if not pending:
        guide.pop('cart_calculation_wait',None)
        return observation,frame,None
    binding=cart.capture_binding(frame)
    state={'state':'waiting','attempts':0,'frame_refs':[frame['observation_id']]}
    guide['cart_calculation_wait']=state
    guide['quote_pending']=True

    def record(reason):
        state['state']=reason
        runtime._check(task_id,generation)
        runtime._save(task_id,context,generation)
        runtime.store.event(task_id,'GUIDED_CART_SETTLE',message='等待平台计算优惠并重新保存购物车画面',data=dict(state))
        return observation,frame,reason

    if (guide.get('cart_selection_owner')!='user' or not guide.get('user_cart_ack')
            or pages.page(observation)!='CART' or not cart.same_capture(binding,observation['native_state'])):
        return record('surface_unconfirmed')
    guide['message']='平台正在计算优惠，正在等待合计稳定并重新读取购物车。'
    record('waiting')
    deadline=time.monotonic()+MAX_SECONDS
    for delay in WAITS:
        runtime._check(task_id,generation)
        if time.monotonic()+delay>=deadline:
            break
        runtime._pause(task_id,delay)
        runtime._check(task_id,generation)
        current=runtime._guide_read(task_id,context,generation)
        if (not cart.same_capture(binding,current['native_state'])
                or current['package']!=observation['package'] or pages.page(current) not in {'CART','UNKNOWN'}):
            return record('page_changed')
        state['attempts']+=1
        # _cart_probe always captures; a native WebView can keep the identical
        # tree while its footer pixels change. Do not use picture-key caching.
        fresh,new_frame,reason=runtime._cart_probe(task_id,context,generation,current)
        runtime._check(task_id,generation)
        if not new_frame:
            return record('page_changed' if reason in {'protected','obstructed'} else 'capture_unconfirmed')
        if (not cart.same_capture(binding,new_frame['native_state']) or fresh['package']!=observation['package']
                or pages.page(fresh)!='CART'):
            return record('page_changed')
        if new_frame['observation_id'] in state['frame_refs']:
            return record('stale_frame')
        observation,frame=fresh,new_frame
        state['frame_refs'].append(frame['observation_id'])
        pending=cart.calculation_pending(frame,runtime._frame_words(frame))
        if not pending:
            record('stable')
            return observation,frame,None
        record('waiting')
    return record('timed_out')
