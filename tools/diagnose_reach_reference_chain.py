"""E043: account for every accepted IDR, including supersession and censoring.

Evidence labels can overlap. Packet delivery is relay dispatch, not receiver arrival;
the frame-gap guard is a receiver policy, not an extracted H.264 dependency graph.
"""
from collections import Counter, defaultdict
from run_reach_temporal_study import rows, read, require


def reference_episodes(events):
    episodes = []
    active = None
    current = None
    unanchored = 0
    for e in events:
        if e['event'] == 'au_validated':
            current = e
        if e['event'] == 'input_accepted' and e['idr'] == '1':
            if active is not None:
                active.update(end='superseded_by_idr', end_us=int(e['event_us']))
                episodes.append(active)
            active = dict(idr_frame=int(e['frame_id']), generation=int(e['generation']),
                          start_us=int(e['event_us']), accepted_frames=[])
        if e['event'] == 'input_accepted' and active is not None:
            active['accepted_frames'].append(int(e['frame_id']))
        if e['event'] == 'reference_uncertain':
            if active is None:
                unanchored += 1
                continue
            active.update(end='reference_broken', reason=e['reason'], end_us=int(e['event_us']),
                          previous_input=int(e['frame_id']),
                          next_validated=int(current['frame_id']) if current else None,
                          next_validated_idr=current['idr'] == '1' if current else None)
            episodes.append(active)
            active = None
    if active is not None:
        active.update(end='right_censored', end_us=max(int(e['event_us']) for e in events))
        episodes.append(active)
    require(len(episodes) == sum(e['event'] == 'input_accepted' and e['idr'] == '1' for e in events),
            'lost accepted IDR episode')
    return episodes, unanchored


def diagnose(session):
    events = rows(session/'decode_events.csv')
    episodes, unanchored = reference_episodes(events)
    encoded = {int(e['frame_id']): e for e in rows(session/'encoded.csv')}
    grouped = []
    for name in ('reassembly_events.csv', 'action_events.csv', 'action_wire.csv', 'decode_events.csv'):
        group = defaultdict(list)
        for r in rows(session/name):
            group[int(r['frame_id'])].append(r)
        grouped.append(group)
    chunks, actions, wire, decoded = grouped
    packets = {}; by_frame = defaultdict(list)
    queue = read(session/'config.effective.json')['link_model']['uplink']['queue_ip_bytes']
    origin = read(session/'uplink_link_summary.json')['origin_us']
    for r in rows(session/'uplink_link.csv'):
        pid = r['packet_id']
        if r['wire_hex']:
            b = bytes.fromhex(r['wire_hex'])
            if b[:4] != b'RNVP' or b[5] not in (0, 6):
                continue
            p = dict(frame=int.from_bytes(b[16:20], 'big'), chunk=int.from_bytes(b[20:22], 'big'),
                     type=b[5], retransmission=bool(int.from_bytes(b[36:40], 'big') & 16), events=[])
            packets[pid] = p; by_frame[p['frame']].append(p)
        if pid in packets:
            packets[pid]['events'].append(r)
            if r['event'] == 'tail_drop':
                require(int(r['occupied_ip_bytes']) + int(r['ip_bytes']) > queue, 'tail drop without full queue')
    labels = Counter()
    for ep in episodes:
        ep['accepted_count'] = len(ep['accepted_frames'])
        # Decoder generations uniquely identify accepted IDRs; include delayed outputs.
        ep['outputs_in_generation'] = sum(e['event'] == 'decoded_output' and int(e['generation']) == ep['generation'] for e in events)
        if ep['end'] != 'reference_broken' or ep['reason'] != 'frame_gap':
            continue
        previous, following = ep['previous_input'], ep['next_validated']
        require(following is not None and following > previous + 1, 'unexplained frame gap')
        fid = previous + 1; end = ep['end_us']
        ep['missing_span'] = [previous + 1, following - 1]
        ep['first_missing_frame'] = fid
        p = by_frame[fid]
        outcomes = Counter(r['event'] for x in p for r in x['events'] if r['event'] in ('tail_drop', 'trace_drop', 'delivered'))
        prior_outcomes = Counter(r['event'] for x in p for r in x['events']
            if r['event'] in ('tail_drop', 'trace_drop', 'delivered') and origin + int(r['event_us']) <= end)
        before = lambda rs: [r for r in rs if int(r['event_us']) <= end]
        re = before(chunks[fid]); de = before(decoded[fid]); ac = before(actions[fid]); aw = before(wire[fid])
        expired = [r for r in re if r['event'] in ('expired', 'expired-no-slack')]
        offered = any(r['event'] == 'offer' for r in ac)
        completed = any(r['event'] == 'completed' for r in re)
        evidence = []
        if not offered: evidence.append('not_offered_before_break')
        if prior_outcomes['tail_drop']: evidence.append('queue_tail_drop')
        if prior_outcomes['trace_drop']: evidence.append('trace_drop')
        if expired and not completed: evidence.append('incomplete_retired_before_break')
        if completed: evidence.append('reassembled_before_break')
        for status in ('generation_changed', 'metadata_unavailable', 'budget_rejected', 'expired_during_budget_wait'):
            if any(r['status'] == status for r in aw): evidence.append(status)
        if any(r['event'] == 'input_rejected' for r in de): evidence.append('decoder_input_rejected')
        if not evidence: evidence.append('unresolved')
        labels.update(evidence)
        ep['first_missing'] = dict(encoded=encoded.get(fid), offered_before_break=offered,
            reassembled_before_break=completed, packet_outcomes_whole_run=dict(outcomes), packet_outcomes_before_break=dict(prior_outcomes),
            wire_status_before_break=dict(Counter(r['status'] for r in aw)),
            receiver_events_before_break=re, decode_events_before_break=de,
            evidence_labels=evidence, expiry=expired[-1] if expired else None)
    for i, ep in enumerate(episodes):
        if ep['end'] == 'reference_broken':
            following = episodes[i+1] if i+1 < len(episodes) else None
            ep['next_accepted_idr'] = following['idr_frame'] if following else None
            ep['recovery_wait_us'] = following['start_us'] - ep['end_us'] if following else None
            ep['gap_directly_to_accepted_idr'] = bool(ep.get('next_validated_idr') and following and following['idr_frame'] == ep.get('next_validated'))
    return dict(accepted_idrs=len(episodes), ends=dict(Counter(e['end'] for e in episodes)),
        gaps_directly_to_accepted_idr=sum(e.get('gap_directly_to_accepted_idr', False) for e in episodes),
        break_reasons=dict(Counter(e['reason'] for e in episodes if e['end'] == 'reference_broken')),
        first_missing_labels=dict(labels), unanchored_reference_events=unanchored, episodes=episodes,
        caveat='Labels may overlap; packet outcomes cover the whole run, receiver evidence stops at break. No counterfactual success claim. Right censoring is not a break.')


def boundary_checks():
    def e(kind, fid, time, idr=False, generation=1, reason=''):
        return dict(event=kind, frame_id=str(fid), event_us=str(time), idr=str(int(idr)), generation=str(generation), reason=reason)
    # A healthy generation must survive as censored; a fresh IDR closes its predecessor.
    a = [e('input_accepted', 1, 10, True), e('input_accepted', 2, 20),
         e('input_accepted', 3, 30, True, 2)]
    r, u = reference_episodes(a)
    require([x['end'] for x in r] == ['superseded_by_idr', 'right_censored'], 'censor/supersession')
    require(r[0]['accepted_frames'] == [1, 2] and r[1]['accepted_frames'] == [3], 'episode membership')
    # Unsynchronized gap events are not extra recovered generations.
    a += [e('au_validated', 5, 40), e('reference_uncertain', 3, 41, reason='frame_gap'),
          e('reference_uncertain', 5, 50, reason='frame_gap')]
    r, u = reference_episodes(a)
    require(len(r) == 2 and r[-1]['next_validated'] == 5 and u == 1, 'break accounting')
    # Decoder errors and a final healthy IDR must not be forced into tail-drop explanations.
    r, u = reference_episodes([e('input_accepted', 7, 70, True),
        e('reference_uncertain', 7, 71, reason='decoder_error'), e('input_accepted', 9, 90, True, 2)])
    require(r[0]['reason'] == 'decoder_error' and r[1]['end'] == 'right_censored', 'non-gap error')
    return 4
