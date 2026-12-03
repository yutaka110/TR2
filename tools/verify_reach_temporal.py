"""Independent time-qualified pose coverage. Uses truth only after each run."""
import bisect
import math
from verify_reach_closed_loop import read, rows

def audit(session):
    cfg=read(session/'config.effective.json')
    assert read(session/'visual_model.json')['controller']=='fixed_observe_approach_align_hold_v3_time_enclosure'
    obs={o['frame_id']:o for o in rows(session/'observations.csv')}
    captures={o['frame_id']:o for o in rows(session/'capture_evaluation.csv')}
    states=rows(session/'world.csv');applications=rows(session/'udp_applied_commands.csv')
    times=[int(a['applied_us']) for a in applications]
    assert len(states)==len(times) and times==sorted(times)
    initial=dict(x_m=0,y_m=cfg['world']['initial_y_m'],yaw_rad=cfg['world']['initial_yaw_rad'])
    violations=[];counts={'capture':0,'generation':0,'application':0,'recovery_capture':0}
    maxima={k:dict(position_m=0,yaw_rad=0,position_ratio=0,yaw_ratio=0) for k in counts}
    def evaluate(scope,o,t,p,y,identity):
        pe=math.hypot(float(o['x_m'])-float(t['x_m']),float(o['y_m'])-float(t['y_m']))
        ye=abs(math.remainder(float(o['yaw_rad'])-float(t['yaw_rad']),2*math.pi));counts[scope]+=1
        for key,v in [('position_m',pe),('yaw_rad',ye),('position_ratio',pe/p if p else math.inf),('yaw_ratio',ye/y if y else math.inf)]:
            maxima[scope][key]=max(maxima[scope][key],v)
        if pe>p+1e-8 or ye>y+1e-8:violations.append(dict(scope=scope,identity=identity,position_error=pe,position_bound=p,yaw_error=ye,yaw_bound=y))
    last_accepted=None;recovery_end=0;recovery_tracks=0
    for o in obs.values():
        if o['valid']!='1':continue
        capture=int(o['capture_us'])
        if last_accepted is None or capture-last_accepted>200000:
            recovery_end=capture+500000;recovery_tracks+=1
        evaluate('capture',o,captures[o['frame_id']],float(o['position_error_m']),float(o['yaw_error_rad']),o['frame_id'])
        if capture<=recovery_end:evaluate('recovery_capture',o,captures[o['frame_id']],float(o['position_error_m']),float(o['yaw_error_rad']),o['frame_id'])
        last_accepted=capture
    commands=rows(session/'commands.csv');lateral_violations=[]
    for c in commands:
        if c['uncertainty_propagated']!='1':continue
        o=obs[c['source_frame_id']];index=bisect.bisect_left(times,int(c['generated_us']))-1
        # Control and physics run on the same thread: generation precedes that
        # iteration's physics step. Use the last earlier post-step state.
        t=states[index] if index>=0 else initial
        evaluate('generation',o,t,float(c['position_allowance_now_m']),float(c['yaw_allowance_now_rad']),c['sequence'])
        if abs(float(t['y_m'])-float(o['y_m']))>float(c['lateral_allowance_now_m'])+1e-8:lateral_violations.append(c['sequence'])
    for a,t in zip(applications,states):
        if a['live']!='1' or a['source_frame_id'] not in obs:continue
        o=obs[a['source_frame_id']]
        if o['valid']!='1':continue
        age=(int(a['applied_us'])-int(o['capture_us']))/1e6
        # Application log time precedes its 10 ms integration step. Compare
        # its PRE-step state, not the state advanced into the next time step.
        index=int(a['physics_tick'])-2;truth=states[index] if index>=0 else initial
        evaluate('application',o,truth,float(o['position_error_m'])+.3*age+.15*age*age,float(o['yaw_error_rad'])+.8*age,a['physics_tick'])
    return dict(passed=not violations and not lateral_violations,counts=counts,maxima=maxima,violations=violations,lateral_violations=lateral_violations,
        recovery_tracks=recovery_tracks,recovery_definition='first accepted capture after start or accepted-image gap >200ms, and following 500ms',
        numerical_tolerance=1e-8,truth_feedback=False)
