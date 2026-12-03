"""Offline moving-outage evidence; truth is never a receiver input."""
import csv
import json
from pathlib import Path

def audit(session):
    s=Path(session)
    def rows(n):
        with (s/n).open() as f:return list(csv.DictReader(f))
    origin=json.loads((s/'ip_budget_summary.json').read_text())['origin_us']
    applications={a['physics_tick']:a for a in rows('udp_applied_commands.csv')}
    motion=[dict(t=(int(applications[w['physics_tick']]['applied_us'])-origin)/1e6,
                 v=float(w['v_m_s']),w=float(w['w_rad_s']),x=float(w['x_m']),success=w['success']=='1') for w in rows('world.csv')]
    # Old images expire at 200 ms; commands expire at 100 ms; stopping from
    # maxima takes max(.30/.60,.8/1.6)=.5 s. Add a 20 ms physics margin.
    deadline=5+.2+.1+.5+.02
    before=[w for w in motion if 4<=w['t']<5]
    stopped=[w for w in motion if deadline<=w['t']<12]
    after=[w for w in motion if w['t']>=12 and (abs(w['v'])>1e-6 or abs(w['w'])>1e-6)]
    obs=rows('observations.csv');returned=[o for o in obs if int(o['capture_us'])>=origin+12000000]
    accepted=[o for o in returned if o['valid']=='1']
    first=returned[0] if returned else None
    gates=dict(moving_before=any(abs(w['v'])>.01 for w in before),not_finished_before=bool(before) and not any(w['success'] for w in before),
        bounded_stop=bool(stopped) and all(abs(w['v'])<1e-6 and abs(w['w'])<1e-6 for w in stopped),
        first_image_reacquiring=bool(first) and first['valid']=='0' and first['reason']=='pose_reacquiring',
        confirmed_later=bool(first) and bool(accepted) and int(accepted[0]['frame_id'])>int(first['frame_id']),
        resumed_motion=bool(after),task_completed=motion[-1]['success'])
    return dict(passed=all(gates.values()),gates=gates,outage_s=[5,12],stop_deadline_s=deadline,
        first_returned_frame=first['frame_id'] if first else None,first_returned_reason=first['reason'] if first else None,
        first_returned_capture_s=(int(first['capture_us'])-origin)/1e6 if first else None,
        first_accepted_capture_s=(int(accepted[0]['capture_us'])-origin)/1e6 if accepted else None,
        motion_resumed_s=after[0]['t'] if after else None,stationary_samples=len(stopped))
