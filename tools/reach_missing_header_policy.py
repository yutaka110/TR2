"""Offline comparison prototype only; not connected to the receiver.

Inputs are receiver-known timestamps. Ground-truth capture is never an input
when chunk zero is missing. NACK admission and passive retention are separate.
"""
def decide(*,now_us,send_us,capture_us,missing_chunks,mode='current',guard_us=0):
    if mode not in ('current','guard','header_required'):raise ValueError('unknown policy')
    if now_us<0 or send_us<=0 or missing_chunks<0 or guard_us<0:raise ValueError('invalid input')
    if capture_us is not None and not 0<capture_us<=send_us:raise ValueError('invalid received capture')
    retention=(capture_us if capture_us is not None else send_us)+190000
    if missing_chunks==0:return dict(allow=True,retention_deadline_us=retention,request_deadline_us=None,reason='complete_ack')
    if capture_us is None and mode=='header_required':
        return dict(allow=False,retention_deadline_us=retention,request_deadline_us=None,reason='capture_unknown')
    deadline=retention-(guard_us if capture_us is None and mode=='guard' else 0)
    return dict(allow=now_us<deadline-12000,retention_deadline_us=retention,request_deadline_us=deadline,reason='received_capture' if capture_us is not None else 'provisional')

def boundary_checks():
    n=0
    def check(value):
        nonlocal n
        assert value;n+=1
    base=dict(send_us=1010000,capture_us=1000000,missing_chunks=1)
    for mode in ('current','guard','header_required'):
        check(decide(now_us=1177999,mode=mode,guard_us=60000,**base)['allow'])
        check(not decide(now_us=1178000,mode=mode,guard_us=60000,**base)['allow'])
    unknown=dict(send_us=1000000,capture_us=None,missing_chunks=1,now_us=1120000)
    check(decide(**unknown)['allow'])
    check(decide(**unknown,mode='guard',guard_us=40000)['allow'])
    # Hidden capture=940000: a 60 ms pre-send delay defeats a 40 ms guard.
    check(unknown['now_us']>=940000+178000)
    check(not decide(**unknown,mode='guard',guard_us=60000)['allow'])
    strict=decide(**unknown,mode='header_required');check(not strict['allow']);check(strict['retention_deadline_us']==1190000)
    check(decide(**dict(unknown,missing_chunks=0,now_us=1300000),mode='header_required')['allow'])
    # Receiving the header enables a timely request without any truth lookup.
    check(decide(**dict(unknown,capture_us=990000),mode='header_required')['allow'])
    for mode in ('current','guard','header_required'):
        check(decide(**unknown,mode=mode,guard_us=60000)['retention_deadline_us']==1190000)
    try:decide(**dict(unknown,capture_us=1000001))
    except ValueError:check(True)
    else:raise AssertionError('future capture accepted')
    return n
