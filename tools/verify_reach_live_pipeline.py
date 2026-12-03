"""E060 offline check of UI counters against real journals; no app launch."""
import csv,json,hashlib
from pathlib import Path

REPO=Path(__file__).resolve().parents[1]
ROOT=REPO/'artifacts/reach_live_pipeline_20261021'
def read(p):return json.loads(p.read_text(encoding='utf-8'))
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def main():
    nav=read(ROOT/'verification/navigation_01/report.json');assert nav['passed']
    result=[]
    for item in nav['cases'][0]['sessions']:
        session=Path(item['directory']);v=read(session/'live_pipeline_summary.json')
        with (session/'decode_events.csv').open(encoding='utf-8-sig',newline='') as f:events=list(csv.DictReader(f))
        good=['reassembled','decoded_output','recognition_accepted','control_used']
        bad=[['completed_rejected'],['input_rejected','input_abandoned','decoder_failed'],['recognition_rejected'],['control_rejected']]
        for i,(ok,no) in enumerate(zip(good,bad),1):
            assert v['stages'][i]['count']==sum(e['event']==ok for e in events),(i,'count')
            assert v['stages'][i]['rejected']==sum(e['event'] in no for e in events),(i,'rejected')
        assert v['stages'][0]['count']>0 and all(s['count']>0 for s in v['stages'][1:]),'unexercised pipeline'
        assert v['displayed_capture_us']>0 and v['displayed_frame_id']>0
        assert read(session/'pipeline_checkpoint.json')['stage']=='stopped'
        result.append(dict(session=str(session),counts=[s['count'] for s in v['stages']],rejected=[s['rejected'] for s in v['stages']]))
    frozen=REPO/'artifacts/reach_delta_decode_plan_20261016/verification/prepared_01'
    plan=read(frozen/'plan.json');assert sha(frozen/'plan.json')==(frozen/'plan.sha256').read_text()
    for f,h in plan['runtime_hashes'].items():assert sha(Path(plan['runtime_directory'])/f)==h
    for f,h in plan['condition_sha256'].items():assert sha(frozen/f)==h
    for f,h in plan['source_sha256'].items():assert sha(frozen/'source'/f)==h
    report=dict(passed=True,sessions=result,ui_roundtrips=len(result),duration_each_s=20,
                scope='native navigation plus live projection audit; no OFF/ON performance trial',
                prior_frozen_comparison_unchanged=True,current_ui_build_is_separate=True)
    out=ROOT/'verification/live_audit.json';out.write_text(json.dumps(report,indent=2),encoding='utf-8');print(json.dumps(report))
if __name__=='__main__':main()
