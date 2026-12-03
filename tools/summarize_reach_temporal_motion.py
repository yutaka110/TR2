"""Exploratory subdivision, without changing the frozen primary audit/denominator."""
import argparse,bisect,csv,hashlib,json,math
from pathlib import Path
from run_reach_temporal_study import ROOT,check
from verify_reach_closed_loop import read,rows,save

def main():
    p=argparse.ArgumentParser();p.add_argument('--study',required=True);p.add_argument('--name',required=True);a=p.parse_args()
    assert all(n.replace('_','').isalnum() for n in (a.study,a.name))
    base=ROOT/'verification'/a.study;plan=read(base/'plan.json');check(base,plan);report=read(base/'report.json')
    assert report.get('finished')
    out=ROOT/'verification'/a.name;out.mkdir(exist_ok=False)
    result=[]
    for trial in report['trials']:
        if not trial['passed']:continue
        s=Path(trial['session']);states=rows(s/'world.csv');apps=rows(s/'udp_applied_commands.csv')
        commands={c['sequence']:c for c in rows(s/'commands.csv')};observations={o['frame_id']:o for o in rows(s/'observations.csv')}
        times=[int(a['applied_us']) for a in apps];cfg=read(s/'config.effective.json')
        initial=dict(x_m=0,y_m=cfg['world']['initial_y_m'],yaw_rad=cfg['world']['initial_yaw_rad'],v_m_s=0,w_rad_s=0)
        item=dict(id=trial['id'],fresh_generation=0,moving_generation=0,moving_application=0,fresh_application=0,
                  capture_age_over_100ms_generation=0,excluded_stale_zero_applications=0,violations=[],max_moving_position_error_m=0,max_moving_yaw_error_rad=0)
        def inspect(o,t,p,y,phase,identity):
            pe=math.hypot(float(t['x_m'])-float(o['x_m']),float(t['y_m'])-float(o['y_m']))
            ye=abs(math.remainder(float(t['yaw_rad'])-float(o['yaw_rad']),2*math.pi))
            item['max_moving_position_error_m']=max(item['max_moving_position_error_m'],pe)
            item['max_moving_yaw_error_rad']=max(item['max_moving_yaw_error_rad'],ye)
            if pe>p+1e-8 or ye>y+1e-8:item['violations'].append(dict(phase=phase,identity=identity,position=pe,position_bound=p,yaw=ye,yaw_bound=y))
        for c in commands.values():
            if c['uncertainty_propagated']!='1':continue
            item['fresh_generation']+=1;item['capture_age_over_100ms_generation']+=float(c['age_ms'])>100
            idx=bisect.bisect_left(times,int(c['generated_us']))-1;t=states[idx] if idx>=0 else initial
            if abs(float(t['v_m_s']))+abs(float(t['w_rad_s']))<=1e-6:continue
            item['moving_generation']+=1
            inspect(observations[c['source_frame_id']],t,float(c['position_allowance_now_m']),float(c['yaw_allowance_now_rad']),'generation',c['sequence'])
        for idx,a in enumerate(apps):
            if a['live']!='1' or a['sequence'] not in commands:continue
            c=commands[a['sequence']]
            if c['uncertainty_propagated']!='1':
                if a['source_frame_id'] in observations and observations[a['source_frame_id']]['valid']=='1':
                    assert float(c['v_m_s'])==float(c['w_rad_s'])==0
                    item['excluded_stale_zero_applications']+=1
                continue
            item['fresh_application']+=1;t=states[idx-1] if idx else initial
            if abs(float(t['v_m_s']))+abs(float(t['w_rad_s']))<=1e-6:continue
            item['moving_application']+=1;o=observations[a['source_frame_id']];age=(int(a['applied_us'])-int(o['capture_us']))/1e6
            inspect(o,t,float(o['position_error_m'])+.3*age+.15*age*age,float(o['yaw_error_rad'])+.8*age,'application',a['physics_tick'])
        result.append(item)
    fields=['fresh_generation','moving_generation','fresh_application','moving_application','capture_age_over_100ms_generation','excluded_stale_zero_applications']
    summary={f:sum(t[f] for t in result) for f in fields}
    summary.update(invalid_trials_retained=[t['id'] for t in report['trials'] if not t['passed']],primary_plan_complete=report['complete'],passed=all(not t['violations'] for t in result),moving_position_error_max_m=max(t['max_moving_position_error_m'] for t in result),moving_yaw_error_max_rad=max(t['max_moving_yaw_error_rad'] for t in result),
        scope='post-freeze exploratory subdivision; no trial exclusion or change to primary acceptance; correlated samples, not independent repeats')
    save(out/'report.json',dict(summary=summary,trials=result))
    (out/'source.py').write_bytes(Path(__file__).read_bytes())
    save(out/'evidence.json',{p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in out.iterdir() if p.is_file()})
    print(json.dumps(summary))

if __name__=='__main__':main()
