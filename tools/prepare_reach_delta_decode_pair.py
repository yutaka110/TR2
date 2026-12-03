"""E059: saved-log diagnosis and sealed pair preparation ONLY. Never starts GE3."""
import copy,csv,hashlib,json,shutil
from collections import Counter
from pathlib import Path

REPO=Path(__file__).resolve().parents[1]
PARENT=REPO/'artifacts/reach_delta_passive_20261016'
ROOT=REPO/'artifacts/reach_delta_decode_plan_20261016'

def read(p):return json.loads(p.read_text(encoding='utf-8'))
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def save(p,obj):p.write_text(json.dumps(obj,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
def require(ok,why):
    if not ok:raise ValueError(why)
def rows(p):
    with p.open(encoding='utf-8-sig',newline='') as f:return list(csv.DictReader(f))
def key(r):return (int(r['stream_id']),int(r['frame_id']))
def one(rs,event):
    found=[r for r in rs if r['event']==event];require(len(found)==1,'expected unique '+event);return found[0]

def classify(es):
    kinds=Counter(e['event'] for e in es)
    require(kinds['reassembled']==kinds['au_validated']==1,'not a validated completed AU')
    require(kinds['decoded_output']==0,'target has real output')
    rejected=[e for e in es if e['event']=='input_rejected']
    abandoned=[e for e in es if e['event']=='input_abandoned']
    if rejected:
        require(len(rejected)==1 and not kinds['input_accepted'] and not abandoned,'conflicting input outcome')
        require(rejected[0]['reason'] in ('awaiting_initial_idr','awaiting_idr'),'unexpected rejection')
        return rejected[0]['reason'],rejected[0]
    require(kinds['input_accepted']==1 and len(abandoned)==1 and abandoned[0]['reason']=='frame_gap','unexplained missing output')
    require(int(abandoned[0]['event_us'])>=int(one(es,'input_accepted')['event_us']),'abandon before accept')
    return 'accepted_then_abandoned_frame_gap',abandoned[0]

def diagnose(session):
    common=rows(session/'receiver_common.csv');events=rows(session/'decode_events.csv')
    encoded={key(r):r for r in rows(session/'encoded.csv')};reassembly=rows(session/'reassembly_events.csv')
    passive={key(r) for r in common if r['event']=='delta_passive_enter'}
    complete={key(r) for r in events if r['event']=='reassembled'}
    decoded={key(r) for r in events if r['event']=='decoded_output'}
    targets=sorted((passive&complete)-decoded);require([k[1] for k in targets]==[25,71,73,75,76,106,108],'saved cohort changed')
    result=[];excerpts=[]
    for k in targets:
        es=[r for r in events if key(r)==k];reason,terminal=classify(es)
        src=encoded[k];capture=int(src['capture_us']);d=capture+190000
        rx=one([r for r in common if key(r)==k and r['outcome']=='completed'],'packet')
        published=int(rx['publish_check_us']);require(capture<=published<d,'late completed target')
        dq=one(es,'decode_dequeued');assembled=one(es,'reassembled')
        decision=one(es,'input_accepted' if reason.startswith('accepted_') else 'input_rejected')
        trigger=None
        if reason!='awaiting_initial_idr':
            refs=[r for r in events if r['event']=='reference_uncertain' and r['reason']=='frame_gap' and int(r['sequence'])<int(terminal['sequence'])]
            ref=refs[-1]
            au=[r for r in events if r['event']=='au_validated' and int(r['sequence'])<int(ref['sequence'])][-1]
            require(int(au['frame_id'])>int(ref['frame_id'])+1,'gap trigger not explained')
            trigger=dict(previous_input=int(ref['frame_id']),next_validated=int(au['frame_id']),
                         missing_frame_ids=list(range(int(ref['frame_id'])+1,int(au['frame_id']))),
                         reference_event_sequence=int(ref['sequence']),reference_event_us=int(ref['event_us']))
        result.append(dict(stream_id=k[0],frame_id=k[1],reason=reason,capture_us=capture,
            completed_publish_us=published,recovery_deadline_us=d,completion_age_us=published-capture,
            completion_margin_us=d-published,completed_to_dequeue_us=int(dq['event_us'])-int(assembled['event_us']),
            input_decision_us=int(decision['event_us']),input_decision_age_us=int(decision['event_us'])-capture,
            control_age_remaining_at_input_us=capture+200000-int(decision['event_us']),
            terminal_us=int(terminal['event_us']),terminal_sequence=int(terminal['sequence']),
            pending_input_us=int(terminal['event_us'])-int(decision['event_us']) if reason.startswith('accepted_') else 0,
            trigger=trigger))
        excerpts.extend(es)
    # Trace the actual unavailable predecessors; preserve every packet row, not only late ones.
    related=[]
    for fid in (1,6,22,72,74,102,103,104,105):
        k=next(k for k in encoded if k[1]==fid);src=encoded[k];d=int(src['capture_us'])+190000
        expired=one([r for r in reassembly if key(r)==k and r['outcome']=='expired'],'expired')
        packets=[dict(chunk_index=int(r['chunk_index']),fec=int(r['fec']),flags=int(r['flags']),sequence=int(r['sequence']),outcome=r['outcome'],
                      recv_return_minus_deadline_us=int(r['recv_return_us'])-d,apply_minus_deadline_us=int(r['apply_begin_us'])-d)
                 for r in common if key(r)==k and r['event']=='packet']
        missing=[int(i) for i in expired['missing_indices'].split(';') if i]
        if fid>=72:
            require(not any(key(r)==k and r['event']=='reassembled' for r in events),'missing predecessor completed')
            for index in missing:
                hits=[p for p in packets if not p['fec'] and p['chunk_index']==index]
                require(hits and all(p['recv_return_minus_deadline_us']>=0 for p in hits),'late-predecessor evidence absent')
        related.append(dict(frame_id=fid,idr=src['idr']=='1',deadline_us=d,expired_us=int(expired['event_us']),missing_indices=missing,packets=packets))
    first_idr=next(r for r in events if r['event']=='input_accepted' and r['idr']=='1')
    require(int(first_idr['event_us'])>result[0]['terminal_us'],'initial IDR already available')
    faults=0
    es=[r for r in events if key(r)==targets[0]]
    variants=[es+[dict(es[-1],event='decoded_output')],
              [r for r in es if r['event']!='input_rejected'],
              [dict(r,reason='crc_error') if r['event']=='input_rejected' else r for r in es],
              es+[dict(es[-1],event='input_accepted')]]
    for bad in variants:
        try:classify(bad)
        except ValueError:faults+=1;continue
        raise ValueError('diagnosis fault escaped')
    return dict(passed=True,source_session=str(session),new_trials=0,passive=len(passive),completed=len(passive&complete),decoded=len(passive&decoded),
                missing_output_frames=result,categories=dict(Counter(r['reason'] for r in result)),related_predecessors=related,
                first_accepted_idr={k:first_idr[k] for k in ('frame_id','event_us','generation')},
                input_decisions_over_200ms=sum(r['input_decision_age_us']>200000 for r in result),
                diagnostic_faults_rejected=faults,
                limits=['frame_gap is a conservative receiver continuity policy, not an extracted H264 reference graph',
                        'recv_return_us is userspace recvfrom return, not NIC arrival',
                        'completed-to-dequeue includes ordered queue wait and scheduling; no pure OS/decoder breakdown',
                        'over-200ms input age is an additional control constraint, not the logged rejection reason',
                        'does not show the counterfactual OFF result']),excerpts

def validate_pair(off,on,trials):
    a=copy.deepcopy(off);b=copy.deepcopy(on)
    require(a['receiver_recovery'].pop('delta_passive_completion') is False,'OFF flag')
    require(b['receiver_recovery'].pop('delta_passive_completion') is True,'ON flag')
    require(a==b,'additional comparison factor')
    require(a['receiver_comparison']['common_v1'] is True and a['duration_s']==60,'common/window mismatch')
    require([t['id'] for t in trials]==['off','on'],'fixed order')
    for t in trials:
        cmd=t['command'];arg=lambda f:cmd[cmd.index(f)+1]
        require(arg('--duration')=='60' and arg('--timeout')=='120' and arg('--receiver-common')=='on','command window/common mismatch')
        require(arg('--delta-passive-completion')==t['id'],'command flag mismatch')
    normalized=[]
    for t in trials:
        cmd=list(t['command'])
        for f in ('--name','--delta-passive-completion'):cmd[cmd.index(f)+1]='ARM'
        normalized.append(cmd)
    require(normalized[0]==normalized[1],'commands differ beyond arm/name')

def main():
    out=ROOT/'verification/prepared_01';out.mkdir(parents=True,exist_ok=False)
    verified={}
    for name in ('integration_01','final_01'):
        for f,h in read(PARENT/'verification'/name/'evidence_sha256.json').items():
            require(sha(REPO/f)==h,'parent evidence changed '+f);verified[f]=h
    parent=read(PARENT/'verification/integration_01/plan.json');build=read(PARENT/'verification/build_01/report.json')
    require(sha(PARENT/'verification/integration_01/plan.json')==(PARENT/'verification/integration_01/plan.sha256').read_text().strip(),'parent plan seal')
    require(build['passed'] and read(PARENT/'verification/final_01/report.json')['passed'],'parent not passed')
    for f,h in build['source_hashes'].items():require(sha(REPO/f)==h,'C++ changed '+f)
    session=Path(read(PARENT/'verification/final_01/report.json')['session'])
    diagnosis,excerpts=diagnose(session);save(out/'diagnosis.json',diagnosis);save(out/'decode_excerpts.json',excerpts)
    columns=[k for k in diagnosis['missing_output_frames'][0] if k!='trigger']
    with (out/'seven_frames.csv').open('w',encoding='utf-8-sig',newline='') as f:
        w=csv.DictWriter(f,columns,extrasaction='ignore');w.writeheader();w.writerows(diagnosis['missing_output_frames'])
    command=list(parent['command']);arg=lambda f:Path(command[command.index(f)+1])
    for flag,name in (('--link-config','link.json'),('--budget-config','budget.json'),('--prediction-model','paths.csv')):
        source=arg(flag);shutil.copyfile(source,out/name)
        if flag=='--prediction-model':shutil.copyfile(Path(str(source)+'.cal'),out/'paths.csv.cal')
    require(read(out/'link.json')==parent['expected']['link_model'],'link changed')
    require(read(out/'budget.json')==parent['expected']['ip_budget'],'budget changed')
    # The copied model must also match the original frozen condition plan, not just a current file.
    old=read(REPO/'artifacts/reach_early_pair_20261005/verification/prepared_02/plan.json')
    require(sha(out/'paths.csv')==old['model_sha256'] and sha(out/'paths.csv.cal')==old['cal_sha256'],'prediction drift')
    binary=ROOT/'bin/Release';binary.mkdir(parents=True,exist_ok=False)
    hashes=dict(parent['runtime']['sha256'],**{'GE3.exe':parent['exe_sha256']})
    for name,h in hashes.items():
        source=PARENT/'bin/Release'/name;require(sha(source)==h,'runtime changed '+name);shutil.copyfile(source,binary/name)
        require(sha(binary/name)==h,'copied runtime differs')
    trials=[];configs=[]
    for enabled in (False,True):
        label='on' if enabled else 'off';cfg=copy.deepcopy(parent['expected']);cfg['duration_s']=60;cfg['receiver_recovery']['delta_passive_completion']=enabled
        save(out/(label+'.requested.json'),cfg);configs.append(cfg);cmd=list(command)
        for flag,value in (('--build-name',ROOT.name),('--name','pair_01_'+label),('--duration','60'),('--timeout','120'),
                           ('--delta-passive-completion',label),('--link-config',str(out/'link.json')),('--budget-config',str(out/'budget.json')),('--prediction-model',str(out/'paths.csv'))):
            cmd[cmd.index(flag)+1]=value
        trials.append(dict(id=label,expected=label+'.requested.json',command=cmd))
    validate_pair(*configs,trials)
    faults=0
    for kind in ('duration','budget','common','flag','command','order'):
        off,on=copy.deepcopy(configs);ts=copy.deepcopy(trials)
        if kind=='duration':on['duration_s']=30
        if kind=='budget':on['ip_budget']['total']['rate_bps']+=1
        if kind=='common':on['receiver_comparison']['common_v1']=False
        if kind=='flag':off['receiver_recovery']['delta_passive_completion']=True
        if kind=='command':ts[1]['command'][ts[1]['command'].index('--duration')+1]='30'
        if kind=='order':ts.reverse()
        try:validate_pair(off,on,ts)
        except ValueError:faults+=1;continue
        raise ValueError('pair validator fault escaped '+kind)
    sources=dict(build['source_hashes'])
    for folder in ('tools','config'):
        for p in (REPO/folder).glob('*'):
            if p.is_file() and ((folder=='tools' and 'reach' in p.name and p.suffix in ('.py','.props','.vcxproj','.cpp')) or (folder=='config' and p.name.startswith('reach_rt_'))):sources[str(p.relative_to(REPO))]=sha(p)
    for f,h in sources.items():
        target=out/'source'/f;target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(REPO/f,target);require(sha(target)==h,'source copy mismatch')
    plan=dict(version='E059-delta-pair-v1',status='prepared_not_run',new_trials_this_step=0,planned_trials=2,
        order=['off','on'],duration_s=60,trials=trials,only_factor='receiver_recovery.delta_passive_completion',
        runtime_hashes=hashes,runtime_directory=str(binary),source_sha256=sources,
        expected_encoder=dict(request='auto',async_hardware=True,require_same_backend=True),
        environment=dict(host='same Windows PC',app_container=False,process_priority='above_normal',precise_wait=True,headless=True,
                         sequential=True,concurrent_experiments=False,automatic_warmup_trials=0,
                         environment_policy='launcher removes RNVP_/TR2_NETWORK_/TR2_REACH_/TR2_RESEARCH_ inherited variables; persist actual overrides and token'),
        windows=dict(origin='ip_budget_summary.origin_us; verify link origins agree; do not substitute manifest.started origin',
                     primary='[origin, origin+60000000) by event_us',subwindows_us=[[0,2000000],[2000000,6000000],[6000000,60000000]],
                     all_records='separate totals including shutdown drain; full-run attempted IP budget audit',
                     cohorts='unique (stream_id,frame_id); entry in window; post-window completion/output labeled censored/after-window, never added to primary count'),
        metrics=dict(
            mechanism=['ON unique delta passive entries by reason; OFF must have zero',
                       'unique accepted original/retransmit/FEC chunks after entry before D; duplicates reported separately',
                       'passive completed before D; hard expiry, capacity rejection, shutdown cancellation',
                       'new Missing ACK/NACK approvals and wire sends after passive or >=D-12000 must be zero'],
            decode=['all and passive-cohort completed -> validated -> input accepted -> real output -> recognition -> control unique frame counts',
                    'missing-output classes: initial IDR wait, recovery IDR wait, accepted then frame-gap abandoned, other reject, decoder failure, end-of-stream abandonment, unexplained',
                    'initial first accepted/output IDR delay; per accepted-IDR generation first frame_gap break and next accepted/output IDR wait; repeated waiting gaps not separate episodes',
                    'gap directly to an accepted IDR counted separately, excluded from primary broken-reference episodes',
                    'C-to-publish, completed-to-dequeue, C-to-input, accepted-input-to-output/abandon times; remaining 200ms control age at input; descriptive p50/p95/max'],
            task=['T2 truth-evaluator success/collision/out_of_bounds/timeout; terminal time from budget origin',
                  'completion time only for success; timeout right-censored at 60s, never treated as successful 60s',
                  'full 6000 physics / 1800 capture+encode / 1200 control notifications retained after early terminal'],
            resources=['attempted IP bytes total and both directions/all classes including repair FEC ACK NACK commands notifications',
                       'pacer enqueue/dispatch/drop conservation and per-reason counts; action_wire send/reject after dispatch',
                       'receiver reservation peak and time-integral, active/passive overlap, payload/capacity/metadata and temporary AU; 8MiB is not RSS',
                       'capacity rejections, queue pressure, send-to-recv-return and recv-return-to-apply; do not equate relay delivery with receiver receipt']),
        audit_gates=['verify frozen EXE/DLL/config/model/source and actual environment before each launch',
                     'exit 0; one session; complete logs; stopped; 1800 captured and encoded; same async_hardware backend',
                     'common hard deadline and reservation/pacer conservation; end zero; common and passive journal agreement',
                     'existing integration/command/world, IP budget, decode/state/action/scheduler, temporal pose and corner audits',
                     'selection p95<=2000us and p99<=5000us; no accepted pose undercoverage',
                     'no approved or sent late Missing ACK/NACK, no late publication; unexplained missing output is audit failure'],
        stop_rule='OFF launch/provenance/integrity/audit failure stops before ON. ON failure stops pair. Preserve every attempt and failure; no retry, replacement, extra seed, deadline/queue adjustment or result-based exclusion.',
        valid_negative_results=['no passive activation or no completion','zero usable decode/control','task timeout/collision/out_of_bounds with intact audits',
                                'worse reference gaps, task time, byte cost or capacity pressure','pending frame expired or capacity rejected'],
        decisions=dict(validity='separate intact evidence from task outcome; audit failure forbids comparative conclusion, keeps raw result',
                       activation='ON entries>0 AND unique post-entry timely chunk adoption>0; otherwise mechanism unexercised',
                       completion='ON passive completion>0; otherwise no completion benefit observed',
                       usefulness='report actual output/recognition/control of passive completions separately; do not call these counterfactual gains',
                       comparison='ON-OFF deltas in all predefined metrics; mixed directions reported as tradeoffs. Success differs: report outcome. Both succeed: report completion-time difference. Both fail: no successful time difference.',
                       adoption='one fixed-order pair cannot establish statistical superiority or safety; keep G4 HOLD and default OFF'),
        limitations=['OS timing and encoded sizes vary; no equal-frame-ID counterfactual across arms',
                     'OFF->ON fixed order has unestimated order/thermal effects',
                     'model probabilities remain uncalibrated; no claim of general task-success probability',
                     'frame-gap guard is conservative; actual codec reference graph not extracted'],
        parent_evidence_sha256=verified,condition_sha256={p.name:sha(p) for p in out.iterdir() if p.is_file()},
        preparation_checks=dict(diagnosis_targets=7,diagnosis_faults=diagnosis['diagnostic_faults_rejected'],config_faults=faults),
        next='Implement/use a coordinator that enforces this seal and audits OFF before ON; then execute exactly this pair when requested. No launcher is invoked by this preparation tool.')
    save(out/'plan.json',plan);(out/'plan.sha256').write_text(sha(out/'plan.json'),encoding='ascii')
    for f,h in verified.items():require(sha(REPO/f)==h,'parent modified during preparation')
    require(not (ROOT/'runs').exists(),'unexpected experiment execution')
    save(out/'report.json',dict(passed=True,new_trials=0,cpp_changed=False,builds=0,runtime_copied_not_loaded=True,
                               verified_parent_files=len(verified),targets=7,categories=diagnosis['categories'],plan_sha256=sha(out/'plan.json'),
                               config_faults_rejected=faults,diagnosis_faults_rejected=diagnosis['diagnostic_faults_rejected'],
                               status='prepared_not_run',g4='HOLD',progress='28/38',g4_progress='4/5',gates='4/7',g5_executed=False,default_on=False))
    save(out/'evidence_sha256.json',{str(p.relative_to(REPO)):sha(p) for p in out.rglob('*') if p.is_file() and p.name!='evidence_sha256.json'})
    print(json.dumps(read(out/'report.json'),ensure_ascii=False))

if __name__=='__main__':main()
