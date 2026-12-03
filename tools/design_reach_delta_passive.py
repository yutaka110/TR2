"""E055 executable design model only. No C++ changes or native launch."""
import argparse,copy,json
from pathlib import Path
import run_reach_temporal_study as s

def decision(*,now,capture,enabled,known=True,idr=False,too_late=False,passive=False,complete=False,invalid=False):
    # capture is an already received/validated timestamp (or unchanged provisional base).
    if invalid or now<capture:return 'reject_invalid',False
    remaining=capture+190000-now
    if remaining<=0:return 'retire_deadline',False
    if complete:return 'complete_for_decode_validation',False
    # The existing IDR passive policy remains common ON in this comparison.
    if idr:
        if remaining<=12000:return 'idr_passive_wait',False
        return 'idr_existing_policy',known and not too_late
    protected=enabled and known
    if protected and (passive or remaining<=12000 or too_late):return 'delta_passive_wait',False
    if remaining<=12000:return 'retire_no_slack',False
    if not known:return 'existing_unknown_capture_wait',False
    if too_late:return 'retire_nack_too_late',False
    return 'existing_repair_policy',True  # Still requires existing retry/FEC/rate/actual-send gates.

def charge(chunks):
    if not 1<=chunks<=656:raise ValueError('invalid chunk count')
    return 2*chunks*1200  # Reserved persistent data + parity byte budget, not total process RAM.

def admit(existing,reserved,chunks):
    return existing<16 and reserved+charge(chunks)<=8388608

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--name',default='design_01');args=parser.parse_args()
    s.require(args.name.replace('_','').isalnum(),'unsafe name')
    source=s.REPO/'artifacts/reach_arrival_deadline_20261005/verification/analysis_01'
    evidence=s.read(source/'evidence.json');verified=0
    for f,h in evidence['inputs'].items():s.require(s.sha(Path(f))==h,'input changed');verified+=1
    for f,h in evidence['outputs'].items():s.require(s.sha(source/f)==h,'analysis changed');verified+=1
    code=s.REPO/'tools/diagnose_reach_arrival_deadline.py';s.require(s.sha(code)==evidence['tool_sha256'],'diagnostic code changed')
    cases=[]
    def check(name,expected,**kw):
        args=dict(now=1000000+177999,capture=1000000,enabled=True);args.update(kw)
        actual=decision(**args);s.require(actual==expected,name);cases.append(dict(name=name,input=args,expected=expected,actual=actual))
    check('before_request_cutoff',('existing_repair_policy',True))
    check('cutoff_equal_on',('delta_passive_wait',False),now=1178000)
    check('cutoff_equal_off',('retire_no_slack',False),now=1178000,enabled=False)
    check('deadline_minus_one',('delta_passive_wait',False),now=1189999)
    check('deadline_equal',('retire_deadline',False),now=1190000)
    check('deadline_plus_one',('retire_deadline',False),now=1190001)
    check('complete_before_deadline',('complete_for_decode_validation',False),now=1189999,complete=True)
    check('complete_at_deadline_rejected',('retire_deadline',False),now=1190000,complete=True)
    check('unknown_not_extended',('retire_no_slack',False),now=1178000,known=False)
    check('unknown_no_missing_request',('existing_unknown_capture_wait',False),known=False)
    check('new_capture_reveals_expiry',('retire_deadline',False),now=1190000)
    check('request_forecast_too_late_on',('delta_passive_wait',False),too_late=True)
    check('request_forecast_too_late_off',('retire_nack_too_late',False),too_late=True,enabled=False)
    check('passive_latched',('delta_passive_wait',False),passive=True)
    check('idr_unchanged_on',('idr_passive_wait',False),idr=True,now=1178000)
    check('idr_unchanged_off',('idr_passive_wait',False),idr=True,now=1178000,enabled=False)
    check('future_capture',('reject_invalid',False),now=999999)
    check('invalid_header',('reject_invalid',False),invalid=True)
    # Separate receipt and processing times: do not replace lock-time checks with recv time.
    check('received_before_but_processed_at_deadline',('retire_deadline',False),now=1190000,complete=True)
    capacity=[]
    for n,b,ch,expected in [(15,0,1,True),(16,0,1,False),(0,8388608-2400,1,True),(0,8388608-2399,1,False),(0,0,656,True)]:
        actual=admit(n,b,ch);s.require(actual==expected,'capacity boundary');capacity.append(dict(frames=n,reserved=b,chunks=ch,allowed=actual))
    rejected=0
    for ch in (0,657):
        try:charge(ch)
        except ValueError:rejected+=1
    s.require(rejected==2,'malformed allocation bounds')
    common=dict(duration_s=60,task='T2',seed=101,initial_y=0,initial_yaw=0,baseline='G4-04',variant='joint',lambda_value=1,
        sender_retain_inflight=True,floor_recheck=True,idr_passive_completion=True,require_capture_for_missing_ack=True,
        recovery_us=190000,control_us=200000,request_min_slack_us=12000,decode_gap_us=80000,
        uplink_capacity=[dict(at_us=0,bps=750000),dict(at_us=2000000,bps=6000000)],uplink_queue_ip_bytes=8192,
        downlink_capacity_bps=6000000,downlink_queue_ip_bytes=16384,delay_us=10000,exogenous_loss=False,
        pending_frame_limit=16,pending_payload_reservation_limit=8388608,unknown_capture_extension=False,
        received_and_applied_timestamp_logs=True,per_packet_pacer_outcome_logs=True,common_hard_deadline_gate=True)
    arms=[dict(common,delta_passive_completion=x) for x in (False,True)]
    a,b=map(copy.deepcopy,arms);a['delta_passive_completion']=True;s.require(a==b,'multiple comparison factors')
    plan=dict(version='E055-delta-passive-design-v1',created=s.now(),status='design_only_not_runtime_configuration',
        native_trials_this_step=0,production_modified=False,default_promoted=False,G4_gate_passed=False,
        prerequisites=['implement common measurement, capacity and hard deadline gates in both arms',
            'validate actual C++ boundary and duplicate/FEC/lock-wait/stream-change paths',
            'freeze new EXE, DLLs, source, model and resolved configurations; reject unknown keys'],
        subsequent_trial_plan=dict(order=['off','on'],count=2,retries=0,execute_now=False,arms=arms,
            parent_common_config=str(s.REPO/'artifacts/reach_flight_pair_20261005/verification/paired_01/on.requested.json'),
            parent_config_sha256=s.sha(s.REPO/'artifacts/reach_flight_pair_20261005/verification/paired_01/on.requested.json')),
        primary_mechanism='ON enters delta passive with >0 unique original/FEC materializations after entry and at least one completion before hard deadline. Exposure-only and completion are separate results.',
        performance='Reassembly, decoded outputs, non-immediate reference breaks, task outcome/time, full shared IP bytes reported separately; no superiority claim from one pair.',
        invalid='Launch/provenance/clock/log/join/deadline/budget/pose/scheduler failure stops subsequent trials; task timeout, no exposure, resource rejection and negative performance are retained results.',
        resource_policy='Common reservation 2*chunkCount*1200 per pending frame, max 16 frames and 8 MiB. Reject new frame on overflow; no eviction or reanimation, no per-packet count growth. Actual heap and transient AU/FEC buffers are separately bounded and logged.',
        timing='recv_return_us and apply_begin_us are separate; use fresh monotonic clock under frame lock for expiry, revalidate before publishing completed AU and before actual missing request send. D equality is expired.',
        scope='Known capture H264 non-IDR only. Suppression of NACK never suppresses completion ACK or already arriving authorized retransmissions; all still subject to existing validation and deadline.',
        evidence_verified=verified,tool_sha256=s.sha(Path(__file__)),model_cases=cases,capacity_cases=capacity,malformed_chunk_cases=rejected,
        model_limit='This Python policy sketch is not the C++ implementation and does not demonstrate decoding, realtime execution or task improvement.')
    out=s.REPO/'artifacts/reach_delta_passive_design_20261005/verification'/args.name;out.mkdir(parents=True,exist_ok=False)
    s.save(out/'design.json',plan);(out/'design.sha256').write_text(s.sha(out/'design.json'))
    s.save(out/'checks.json',dict(passed=True,state_cases=len(cases),capacity_cases=len(capacity),malformed_cases=rejected,
        one_factor_difference=True,native_trials=0,production_tested=False))
    print(json.dumps(dict(passed=True,state_cases=len(cases),capacity_cases=len(capacity),malformed_cases=rejected,source_hashes_verified=verified,native_trials=0)))

if __name__=='__main__':main()
