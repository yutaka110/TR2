"""Build the offline motion viewer's data from the audited E034 sessions."""

import binascii
from bisect import bisect_right
import csv
import json
from pathlib import Path
import struct


REPO = Path(__file__).resolve().parents[1]
STUDY = REPO / "artifacts/reach_observability_20260930"
OUTPUT = REPO / "artifacts/reach_motion_replay/data.js"
CASES = {
    "normal_T2_1_1_B1": ("正常完了", "固定6 Mbps・固定遅延10 ms"),
    "outage_T2_joint": ("通信断からの復帰", "上り通信断 5–12 秒"),
    "mixed_T2_joint": ("複合障害で時間切れ", "帯域変動・遅延・損失・有限キュー"),
}
DECODE_STAGES = {
    "reassembled", "completed_rejected", "au_validated", "au_rejected",
    "input_accepted", "input_rejected", "input_abandoned", "decoded_output",
    "display_adopted", "display_rejected", "recognition_accepted",
    "recognition_rejected",
}
TERMINAL_STATES = ("success", "collision", "out_of_bounds", "timeout")


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def rows(path):
    with path.open(encoding="utf-8-sig", newline="") as source:
        return list(csv.DictReader(source))


def verify(condition, message):
    if not condition:
        raise ValueError(message)


def frame_key(row, stream="stream_id", frame="frame_id"):
    return f"{int(row[stream])}:{int(row[frame])}"


def viewer_url(path):
    return "../" + path.relative_to(REPO).as_posix()


def bitmap_frame(path):
    # Match the actual BMP pixels to the stream/frame ID stamped by PaintIdentity.
    bmp = path.read_bytes()
    offset = struct.unpack_from("<I", bmp, 10)[0]
    width, height, planes, bits, compression = struct.unpack_from("<iiHHI", bmp, 18)
    verify(bmp[:2] == b"BM" and (width, height, planes, bits, compression) ==
           (640, -360, 1, 32, 0) and len(bmp) == offset + 640 * 360 * 4, "unexpected BMP format")
    identity = bytearray(12)
    for bit in range(96):
        x = 34 + bit * 6
        top, bottom = (sum(bmp[offset + 4 * (y * width + x + dx)]
                           for y in range(start, start + 3) for dx in range(2))
                       for start in (11, 25))
        verify(abs(top - bottom) >= 6 * 70, "unreadable frame stamp")
        if top > bottom:
            identity[bit // 8] |= 1 << (bit % 8)
    verify(identity[:2] == b"RT" and binascii.crc_hqx(identity[:10], 0xFFFF) ==
           int.from_bytes(identity[10:], "little"), "invalid frame stamp")
    frame, stream = struct.unpack_from("<II", identity, 2)
    return f"{stream}:{frame}"


def build_trial(trial_id, record):
    session = STUDY / "runs" / f"matrix_01_{trial_id}" / "sessions" / Path(record["session"]).name
    config = read(session / "config.effective.json")
    budget = read(session / "ip_budget_summary.json")
    origin = budget["origin_us"]
    verify(record["audit_passed"] and config["task"] == "T2", f"unexpected trial: {trial_id}")
    for direction in ("uplink", "downlink"):
        verify(read(session / f"{direction}_link_summary.json")["origin_us"] == origin,
               f"{direction} and budget origins differ: {trial_id}")

    def relative(value):
        return int(value) - origin if int(value) else None

    window_us = round(config["duration_s"] * 1_000_000)
    captures = {frame_key(row): relative(row["capture_us"]) for row in rows(session / "captures.csv")}
    commands = {}
    for row in rows(session / "commands.csv"):
        sequence = int(row["sequence"])
        key = frame_key(row, "source_stream_id", "source_frame_id")
        verify(sequence not in commands, "duplicate generated command")
        verify(key == "0:0" or (key in captures and captures[key] == relative(row["source_capture_us"])),
               "generated command and capture identity differ")
        commands[sequence] = {
            "time": relative(row["generated_us"]), "until": relative(row["valid_until_us"]),
            "frame": key if key != "0:0" else None, "age": float(row["age_ms"]),
            "state": row["state"], "reason": row["reason"],
            "v": float(row["v_m_s"]), "w": float(row["w_rad_s"]),
        }

    observations = {}
    for row in rows(session / "observations.csv"):
        observations[frame_key(row)] = {
            "time": relative(row["received_us"]), "valid": row["valid"] == "1",
            "reason": row["reason"],
            "pose": [float(row[key]) for key in ("x_m", "y_m", "yaw_rad")],
        }

    frames, display, network_events = {}, [], []
    waiting_for_recovery = False
    for row in sorted(rows(session / "decode_events.csv"),
                      key=lambda item: (int(item["event_us"]), int(item["sequence"]))):
        event, reason = row["event"], row["reason"]
        time, key = relative(row["event_us"]), frame_key(row)
        if event in DECODE_STAGES and key != "0:0":
            frames.setdefault(key, []).append([time, event, reason])
        if event == "display_adopted":
            display.append([time, key])
        if event == "recovery_pending":
            waiting_for_recovery = True
        elif event == "decoded_output" and row["idr"] == "1":
            network_events.append([time, "idr", key, waiting_for_recovery])
            waiting_for_recovery = False
        elif event in ("recognition_rejected", "input_rejected", "display_rejected", "input_abandoned"):
            network_events.append([time, "decision", key, reason])

    for row in rows(session / "reassembly_events.csv"):
        event = row["event"]
        if event == "nack-sent" or event.startswith("nack-sent-"):
            network_events.append([relative(row["event_us"]), "nack", frame_key(row), event])
    network_events.sort(key=lambda event: event[0])

    applications = rows(session / "udp_applied_commands.csv")
    world = rows(session / "world.csv")
    motion, events = [], []
    terminal = None
    moving = has_moved = False
    zero_target_since = None
    verify(len(world) == window_us // 10_000, f"incomplete physics trace: {trial_id}")
    for row, applied in zip(world, applications, strict=True):
        verify(row["physics_tick"] == applied["physics_tick"], "physics tick mismatch")
        time = relative(applied["applied_us"])
        verify(not motion or time >= motion[-1][0], "physics clock reversed")
        sequence = int(applied["sequence"])
        if sequence:
            command = commands[sequence]
            expected_frame = command["frame"]
            verify(command["time"] == relative(applied["generated_us"]) <= time and
                   command["until"] == relative(applied["valid_until_us"]) and
                   int(expected_frame.split(":")[1] if expected_frame else 0) == int(applied["source_frame_id"]) and
                   captures.get(expected_frame) == relative(applied["source_capture_us"]),
                   "applied command differs from generated command")
        sample = [
            time, *[float(row[key]) for key in ("x_m", "y_m", "yaw_rad", "v_m_s", "w_rad_s")],
            sequence, applied["reason"], applied["live"] == "1",
            float(applied["v_m_s"]), float(applied["w_rad_s"]), relative(applied["accepted_us"]),
        ]
        index = len(motion)
        motion.append(sample)
        terminal_flag = next((state for state in TERMINAL_STATES if row[state] == "1"), None)
        if terminal_flag and terminal is None:
            terminal = {"kind": terminal_flag, "sample": index, "evidence": index}

        zero_target_since = (
            (index if zero_target_since is None else zero_target_since)
            if sample[9] == 0 and sample[10] == 0 else None
        )
        is_moving = abs(sample[4]) > 1e-6 or abs(sample[5]) > 1e-6
        if is_moving != moving:
            if is_moving:
                kind = "resume" if has_moved else "start"
                has_moved = True
            else:
                kind = "stop"
            evidence = zero_target_since if kind == "stop" and not terminal_flag else None
            events.append({"kind": kind, "sample": index, "evidence": evidence,
                           "terminal": terminal_flag if kind == "stop" else None})
        moving = is_moving

    verify(terminal is not None, f"missing terminal state: {trial_id}")
    verify((terminal["kind"] == "success") == record["task_success"], "terminal state differs from audit")
    events.append(terminal)
    outage = []
    steps = [*read(session / "uplink_trace.json")["impairment"], {"at_us": window_us}]
    for current, following in zip(steps, steps[1:]):
        if current["drop"] and following["at_us"] > current["at_us"]:
            if outage and outage[-1][1] == current["at_us"]:
                outage[-1][1] = following["at_us"]
            else:
                outage.append([current["at_us"], following["at_us"]])

    photo = session / "last_received.bmp"
    snapshot = None
    if photo.is_file():
        key = bitmap_frame(photo)
        verify(display and key == display[-1][1], "saved bitmap differs from last display adoption")
        audit = [row for row in rows(session / "decoded_audit.csv") if frame_key(row) == key]
        verify(len(audit) == 1 and audit[0]["identity_match"] == "1", "missing bitmap identity audit")
        snapshot = {"time": display[-1][0], "frame": key, "url": viewer_url(photo)}

    # Start the outage example at its first measured stop inside the configured interval.
    initial = len(events) - 1
    if trial_id == "outage_T2_joint":
        initial = next(n for n, event in enumerate(events) if event["kind"] == "stop" and
                       any(start <= motion[event["sample"]][0] < end for start, end in outage))
    counts = {"decoded": sum(event == "decoded_output" and 0 <= time < window_us
                             for history in frames.values() for time, event, _ in history)}
    title, description = CASES[trial_id]
    return {
        "id": trial_id, "title": title, "description": description, "mode": record["mode"],
        "window": window_us, "end": max(window_us, motion[-1][0], snapshot["time"] if snapshot else 0),
        "motion": motion, "events": events, "initial": initial, "terminal": terminal,
        "commands": commands, "captures": captures, "observations": observations, "frames": frames,
        "display": display, "snapshot": snapshot, "network": network_events, "outage": outage,
        "counts": counts, "totalBytes": budget["attempted_ip_bytes"],
        "source": viewer_url(session) + "/",
    }


def main():
    report = STUDY / "verification/final_01/report.json"
    records = {record["id"]: record for record in read(report)["trials"]}
    trials = [build_trial(trial_id, records[trial_id]) for trial_id in CASES]
    data = {"trials": trials, "report": viewer_url(report)}
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    temporary = OUTPUT.with_suffix(".tmp")
    temporary.write_text("window.reachMotionReplay = " + json.dumps(
        data, ensure_ascii=False, separators=(",", ":"), allow_nan=False) + ";\n", encoding="utf-8")
    temporary.replace(OUTPUT)
    print(f"{OUTPUT.relative_to(REPO)}: {len(trials)} audited trials")


if __name__ == "__main__":
    main()
