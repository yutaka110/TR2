"""Launch Reach-RT foundation, video, or visual control with attributable evidence."""
from __future__ import annotations
import argparse
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import time
from reach_execution_context import read_context, validate_stage


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def write_json(path: Path, data: object) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--name", required=True, help="Unique directory name for this invocation")
    parser.add_argument("--stage", choices=["foundation", "robot_video", "visual_control", "command_udp"], default="foundation")
    parser.add_argument("--command-scenario", choices=["normal", "duplicate", "reorder", "late", "outage", "recovery", "invalid"], default="normal")
    parser.add_argument("--build-name", help="Build artifact directory name")
    parser.add_argument("--link-config", type=Path, help="G2 direction settings JSON (uplink/downlink); command_udp only")
    parser.add_argument("--trace-bundle", type=Path, help="G2-02 frozen link.json + manifest.json; verifies seed, hash and horizon")
    parser.add_argument("--budget-config", type=Path, help="G2-03 shared/directional IP budget and FEC configuration")
    parser.add_argument("--state-feedback", action="store_true", help="G2-05 receiver/task reports over budgeted downlink")
    parser.add_argument("--baseline", choices=['B0','B1','B2','B3','G4-01','G4-02','G4-03','G4-04'])
    parser.add_argument('--scheduler-variant',choices=['common','decode','task','joint','scalar'])
    parser.add_argument("--scheduler-diagnostic",choices=['timeout'],help="G4-03 synthetic budget exhaustion; not a measured CPU overload")
    parser.add_argument("--prediction-model",type=Path,help="G4-02 empirical paths; frozen model and optional .cal copied into invocation")
    parser.add_argument("--process-priority", choices=['normal','above_normal'], default='normal')
    parser.add_argument("--precise-wait",action='store_true')
    parser.add_argument("--baseline-lambda",type=float,default=.1)
    parser.add_argument("--state-diagnostic", choices=['normal','duplicate','invalid'], default='normal')
    parser.add_argument("--duration", type=float, help="Override observation interval in seconds")
    parser.add_argument("--task", choices=["T1", "T2"])
    parser.add_argument("--encoder", choices=["auto", "software"], default="auto")
    parser.add_argument("--idr-passive-completion", choices=["off", "on"], help="Explicit receiver comparison; omitted retains OFF, same 190 ms recovery window")
    parser.add_argument("--decode-gap-wait-us",type=int,choices=[20000,80000],help="Explicit gap comparison; requires --idr-passive-completion")
    parser.add_argument('--require-capture-for-missing-ack',choices=['off','on'])
    parser.add_argument('--packet-spacing-rate-bps',type=int,help='Independent fixed IP packet spacing; 0 preserves burst pacing')
    parser.add_argument("--sender-congestion",choices=["off","on"])
    parser.add_argument("--idr-transition-guard",choices=["off","on"])
    parser.add_argument("--validate-feedback",choices=["off","on"])
    parser.add_argument("--conditional-transition",choices=["off","on"])
    parser.add_argument("--floor-recheck",choices=["off","on"])
    parser.add_argument("--receiver-common",choices=["off","on"])
    parser.add_argument("--delta-passive-completion",choices=["off","on"],help="Explicit delta comparison; requires receiver-common on")
    parser.add_argument("--retain-inflight",choices=["off","on"])
    parser.add_argument("--initial-y", type=float, default=0)
    parser.add_argument("--initial-yaw", type=float, default=0)
    parser.add_argument("--diagnostic-drop-frame", type=int, default=0, help="Omit one complete AU before UDP; validation only")
    parser.add_argument("--diagnostic-recognition-delay-ms", type=int, default=0, help="Pause recognition once at image 60 (0..500 ms); diagnostic only")
    parser.add_argument("--packet-trace", action="store_true", help="Record sendto/recvfrom packet identities")
    parser.add_argument("--show", action="store_true", help="Display dashboard; close it to return")
    parser.add_argument("--timeout", type=float, default=90, help="Headless timeout only")
    args = parser.parse_args()
    if args.link_config and args.trace_bundle:parser.error('choose link-config or trace-bundle')
    if not 0 <= args.diagnostic_recognition_delay_ms <= 500:
        parser.error("diagnostic recognition delay must be 0..500 ms")
    if not args.name.replace("_", "").replace("-", "").isalnum():
        parser.error("name must contain only letters, digits, underscore or hyphen")
    repo = Path(__file__).resolve().parents[1]
    build_name = args.build_name or ("reach_g1_command_20260921" if args.stage == "command_udp" else "reach_g1_visual_20260921" if args.stage == "visual_control" else "reach_g1_robot_20260921" if args.stage == "robot_video" else "reach_g1_20260921")
    if not build_name.replace("_", "").replace("-", "").isalnum():
        parser.error("invalid build directory name")
    root = repo / "artifacts" / build_name
    exe = root / "bin/Release/GE3.exe"
    if not exe.is_file():
        parser.error("Build Release with OutputName=reach_g1_20260921 first")
    invocation = root / "runs" / args.name
    invocation.mkdir(parents=True, exist_ok=False)
    try:
        execution_context=read_context()
    except OSError as error:
        execution_context={'version':'desktop_media_v1','query_error':error.winerror or -1,'video_supported':False}
    write_json(invocation/'execution_context.json',execution_context)
    try:
        validate_stage(args.stage,execution_context)
    except ValueError as error:
        write_json(invocation/'preflight_failure.json',{'status':'not_started','reason':str(error),'stage':args.stage,'process_created':False})
        print(json.dumps({'invocation':str(invocation),'status':'not_started','reason':str(error)},ensure_ascii=False))
        return 2
    config_name = {"foundation": "reach_rt_g1_foundation.json", "robot_video": "reach_rt_g1_robot.json", "visual_control": "reach_rt_g1_visual.json", "command_udp": "reach_rt_g1_command.json"}[args.stage]
    config = json.loads((repo / "config" / config_name).read_text(encoding="utf-8"))
    config["stage"] = args.stage
    if args.idr_passive_completion is not None:
        if args.stage == "foundation":parser.error("IDR passive completion requires video stage")
        config["receiver_recovery"]={"idr_passive_completion":args.idr_passive_completion=="on"}
    if args.decode_gap_wait_us is not None:
        if args.idr_passive_completion is None:parser.error("gap comparison requires explicit passive setting")
        config["receiver_recovery"]["decode_gap_wait_us"]=args.decode_gap_wait_us
    if args.require_capture_for_missing_ack is not None:
        if args.idr_passive_completion is None:parser.error('capture-required comparison requires explicit passive setting')
        config['receiver_recovery']['require_capture_for_missing_ack']=args.require_capture_for_missing_ack=='on'
    if args.packet_spacing_rate_bps is not None:
        rate=args.packet_spacing_rate_bps
        if args.stage!='command_udp' or not args.baseline or (rate!=0 and not 100000<=rate<=10000000):parser.error('spacing requires budgeted baseline and rate 0 or 100000..10000000')
        config['sender_pacing']={'packet_spacing_rate_bps':rate}
    if args.sender_congestion is not None or args.idr_transition_guard is not None:
        if args.baseline!="G4-04" or (args.packet_spacing_rate_bps or 0)<1000000:parser.error("sender control requires G4-04 and pacing >=1 Mbps")
        config["sender_control"]={"congestion_control":args.sender_congestion=="on","idr_transition_guard":args.idr_transition_guard=="on"}
    if args.validate_feedback is not None or args.conditional_transition is not None:
        if "sender_control" not in config:parser.error("evidence requires sender control")
        if args.validate_feedback=="on" and args.sender_congestion!="on":parser.error("validation requires congestion control")
        if args.conditional_transition=="on" and args.idr_transition_guard!="on":parser.error("conditional transition requires guard")
        config["sender_control"].update(validate_feedback=args.validate_feedback=="on",conditional_transition=args.conditional_transition=="on")
    if args.floor_recheck is not None:
        if args.sender_congestion!="on" or args.validate_feedback!="on":parser.error("floor recheck requires congestion and verified feedback")
        config['sender_recovery']={'floor_recheck':args.floor_recheck=='on'}
    if args.receiver_common is not None:
        if args.stage=='foundation':parser.error('receiver common requires video stage')
        config['receiver_comparison']={'common_v1':args.receiver_common=='on'}
    if args.retain_inflight is not None:
        if 'sender_control' not in config:parser.error('retain inflight requires paced G4-04 sender control')
        config['sender_lifetime']={'retain_inflight':args.retain_inflight=='on'}
    if args.delta_passive_completion is not None:
        if args.stage=='foundation' or args.receiver_common!='on':parser.error('explicit delta OFF/ON requires video stage and receiver-common on')
        config.setdefault('receiver_recovery',{'idr_passive_completion':False})['delta_passive_completion']=args.delta_passive_completion=='on'
    if args.stage == "command_udp":
        config["command_link"]["scenario"] = args.command_scenario
    elif args.command_scenario != "normal":
        parser.error("command scenario requires --stage command_udp")
    if args.stage != "foundation":
        config["encoder"] = args.encoder
        config["world"]["initial_y_m"] = args.initial_y
        config["world"]["initial_yaw_rad"] = args.initial_yaw
    if args.duration is not None:
        config["duration_s"] = args.duration
    if args.task:
        config["task"] = args.task
    if args.link_config:
        if args.stage != "command_udp":parser.error("link config requires command_udp")
        config["link_model"] = json.loads(args.link_config.read_text(encoding="utf-8"))
    trace_metadata = None
    if args.trace_bundle:
        if args.stage != 'command_udp':parser.error('trace bundle requires command_udp')
        from generate_reach_trace import load_bundle
        config['link_model'],trace_metadata=load_bundle(args.trace_bundle,round(config['duration_s']*1000000))
        saved_bundle=invocation/'trace_bundle';saved_bundle.mkdir()
        for filename in ('link.json','manifest.json'):
            (saved_bundle/filename).write_bytes((args.trace_bundle/filename).read_bytes())
    config_path = invocation / "requested_config.json"
    if args.budget_config:
        if args.stage!='command_udp' or 'link_model' not in config:parser.error('budget requires command_udp and a link configuration')
        config['ip_budget']=json.loads(args.budget_config.read_text(encoding='utf-8'))
    write_json(config_path, config)
    if args.state_feedback:
        if args.stage!='command_udp' or 'ip_budget' not in config:parser.error('state feedback requires budget and link configuration')
        config['state_feedback']=True;write_json(config_path,config)
    if args.baseline:
        if not args.state_feedback:parser.error('baseline requires --state-feedback')
        config['baseline']=dict(mode=args.baseline,**{'lambda':args.baseline_lambda});write_json(config_path,config)
    env = {key: value for key, value in os.environ.items()
           if not key.upper().startswith(("RNVP_", "TR2_NETWORK_", "TR2_REACH_", "TR2_RESEARCH_"))}
    overrides = {"TR2_RESEARCH_MODE": "reach_rt", "TR2_REACH_CONFIG": str(config_path),
                 "TR2_REACH_OUTPUT_ROOT": str(invocation / "sessions"),
                 "TR2_REACH_HEADLESS": "0" if args.show else "1"}
    env.update(overrides)
    if args.prediction_model:
        if args.baseline not in ('G4-02','G4-03','G4-04'):parser.error('prediction model requires G4-02/03/04')
        model=invocation/'prediction_paths.csv';model.write_bytes(args.prediction_model.read_bytes())
        cal=Path(str(args.prediction_model)+'.cal')
        if cal.exists():Path(str(model)+'.cal').write_bytes(cal.read_bytes())
        overrides['TR2_REACH_PREDICTION_MODEL']=str(model);env.update(overrides)
    if args.scheduler_variant:
        if args.baseline!='G4-04':parser.error('scheduler variant requires G4-04')
        overrides['TR2_REACH_SCHEDULER_VARIANT']=args.scheduler_variant;env.update(overrides)
    if args.scheduler_diagnostic:
        if args.baseline not in ('G4-03','G4-04'):parser.error('scheduler diagnostic requires G4-03/04')
        overrides['TR2_REACH_SCHEDULER_DIAGNOSTIC']=args.scheduler_diagnostic;env.update(overrides)
    if args.state_diagnostic!='normal':
        if not args.state_feedback:parser.error('state diagnostic requires state feedback')
        overrides['TR2_REACH_STATE_DIAGNOSTIC']=args.state_diagnostic;env.update(overrides)
    if args.packet_trace:
        overrides["TR2_REACH_PACKET_TRACE"] = "1"
        env.update(overrides)
    if args.diagnostic_drop_frame:
        overrides["TR2_REACH_DIAGNOSTIC_DROP_FRAME"] = str(args.diagnostic_drop_frame)
        env.update(overrides)
    if args.precise_wait:
        overrides['TR2_REACH_PRECISE_WAIT']='1';env.update(overrides)
    if args.diagnostic_recognition_delay_ms:
        overrides["TR2_REACH_DIAGNOSTIC_RECOGNITION_DELAY_MS"] = str(args.diagnostic_recognition_delay_ms)
        env.update(overrides)
    patch = subprocess.check_output(["git", "diff", "--binary", "HEAD"], cwd=repo)
    (invocation / "source.patch").write_bytes(patch)
    # Include new untracked research files, which git diff alone would omit.
    candidates = subprocess.check_output(["git", "ls-files", "--cached", "--others", "--exclude-standard", "-z"], cwd=repo)
    source_hashes = {}
    snapshot = invocation / "research_source"
    snapshot.mkdir()
    for relative in set(candidates.decode("utf-8").split("\0")):
        path = repo / relative
        if relative and path.is_file() and path.suffix in {".h", ".cpp", ".vcxproj", ".props", ".py", ".json"}:
            source_hashes[relative] = digest(path)
            if relative.startswith(("research/", "network/", "config/reach_rt_")) or (relative.startswith("tools/") and "reach" in relative.lower()):
                saved = snapshot / relative
                saved.parent.mkdir(parents=True, exist_ok=True)
                saved.write_bytes(path.read_bytes())
    write_json(invocation / "source_hashes.json", source_hashes)
    manifest = {"started_at": datetime.now().astimezone().isoformat(), "execution_context": execution_context, "arguments": {k:str(v) if isinstance(v,Path) else v for k,v in vars(args).items()},
                "exogenous_trace": trace_metadata,
                "executable_sha256": digest(exe), "launcher_sha256": digest(Path(__file__)),
                "head": subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=repo, text=True).strip(),
                "source_diff_sha256": hashlib.sha256(patch).hexdigest(), "environment_overrides": overrides,
                "task_execution": "received_image_reverse_udp" if args.stage == "command_udp" else "received_image_local_diagnostic" if args.stage == "visual_control" else "scripted_integration_validation" if args.stage == "robot_video" else "not_implemented_in_G1_01"}
    write_json(invocation / "launch.json", manifest)
    startup = subprocess.STARTUPINFO()
    startup.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    startup.wShowWindow = 5 if args.show else subprocess.SW_HIDE  # Win32 SW_SHOW = 5
    with (invocation / "stdout.txt").open("wb") as stdout, (invocation / "stderr.txt").open("wb") as stderr:
        flags=subprocess.ABOVE_NORMAL_PRIORITY_CLASS if args.process_priority=='above_normal' else 0
        process = subprocess.Popen([str(exe)], cwd=invocation, env=env, startupinfo=startup, stdout=stdout, stderr=stderr,creationflags=flags)
        manifest["process_id"] = process.pid
        write_json(invocation / "launch.json", manifest)
        try:
            if args.show:
                code = process.wait()
            else:
                # Poll an absolute deadline, so a long host pause cannot restart
                # the remaining relative wait interval on resume.
                deadline = time.monotonic() + args.timeout
                while True:
                    remaining = deadline-time.monotonic()
                    if remaining <= 0:
                        raise subprocess.TimeoutExpired(str(exe), args.timeout)
                    try:
                        code = process.wait(timeout=min(.25, remaining))
                        break
                    except subprocess.TimeoutExpired:
                        continue
            timed_out = False
        except subprocess.TimeoutExpired:
            process.kill()  # Only this launcher's child process.
            code = process.wait()
            timed_out = True
    sessions = list((invocation / "sessions").glob("*/summary.json"))
    result = json.loads(sessions[0].read_text(encoding="utf-8")) if len(sessions) == 1 else None
    manifest.update(finished_at=datetime.now().astimezone().isoformat(), exit_code=code,
                    timed_out=timed_out, session_summary=result)
    write_json(invocation / "launch.json", manifest)
    print(json.dumps({"invocation": str(invocation), "exit_code": code, "timed_out": timed_out,
                      "summary": result}, ensure_ascii=False), flush=True)
    return 0 if code == 0 and not timed_out and result and result["status"] == args.stage + "_completed" else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    raise SystemExit(main())
