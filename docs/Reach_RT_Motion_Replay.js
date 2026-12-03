"use strict";

const data = window.reachMotionReplay;
const $ = (id) => document.getElementById(id);

const motionLabels = {
  start: "走行開始", stop: "停止", resume: "再始動", success: "目標達成",
  timeout: "時間切れ", collision: "衝突", out_of_bounds: "領域外",
};
const motionColors = {
  start: "#b1d3e9", stop: "#ed9b66", resume: "#62e1cb", success: "#8ee9aa",
  timeout: "#f4c46e", collision: "#ee867e", out_of_bounds: "#ee867e",
};
const stageLabels = {
  reassembled: "再構成", completed_rejected: "再構成後の破棄", au_validated: "CRC・NAL検査",
  au_rejected: "CRC・NAL検査で拒否", input_accepted: "復号入力", input_rejected: "復号入力を拒否",
  input_abandoned: "復号入力後に破棄", decoded_output: "実復号", display_adopted: "表示に採用",
  display_rejected: "表示に不採用", recognition_accepted: "認識に採用", recognition_rejected: "認識に不採用",
};
const reasonLabels = {
  active: "有効な受信指令", awaiting_command: "有効な指令の受信待ち", command_expired: "指令の有効期限切れ",
  watchdog_timeout: "有効な指令の受信途絶", image_feedback: "受信画像に基づく制御",
  no_image: "利用できる画像なし", observation_expired: "観測の有効期限切れ（200 ms超）",
  stale_at_receive: "認識処理時に画像の期限切れ", pose_reacquiring: "姿勢の再取得・整合性確認中",
  uncertainty_stop: "姿勢の不確かさが停止閾値を超過", wall_margin_stop: "壁余裕不足",
  awaiting_initial_idr: "初期IDR待ち", awaiting_idr: "参照回復IDR待ち", frame_gap: "参照画像の欠落",
  marker_missing: "マーカーを未検出", pose_rejected: "姿勢推定を拒否", ok: "姿勢推定を採用",
};

const seconds = (us, digits = 3) => us == null ? "—" : (us / 1e6).toFixed(digits) + " 秒";
const number = (n, digits = 3) => Number(n).toFixed(digits);
const frameId = (key) => key ? "#" + key.split(":")[1] : "—";
const byTime = (row) => row[0];
const clamp = (n, min, max) => Math.max(min, Math.min(max, n));

function node(tag, value, className) {
  const element = document.createElement(tag);
  if (value != null) element.textContent = value;
  if (className) element.className = className;
  return element;
}

function lastAtOrBefore(rows, time, key = byTime) {
  let low = 0;
  let high = rows.length;
  while (low < high) {
    const mid = (low + high) >>> 1;
    if (key(rows[mid]) <= time) low = mid + 1;
    else high = mid;
  }
  return low - 1;
}

function surface(canvas) {
  const { width, height } = canvas.getBoundingClientRect();
  const ratio = window.devicePixelRatio || 1;
  const pixelsWide = Math.round(width * ratio);
  const pixelsHigh = Math.round(height * ratio);
  if (canvas.width !== pixelsWide || canvas.height !== pixelsHigh) {
    canvas.width = pixelsWide;
    canvas.height = pixelsHigh;
  }
  const ctx = canvas.getContext("2d");
  ctx.setTransform(ratio, 0, 0, ratio, 0, 0);
  ctx.clearRect(0, 0, width, height);
  return { ctx, width, height };
}

function line(ctx, x0, y0, x1, y1, color, width = 1) {
  ctx.beginPath();
  ctx.moveTo(x0, y0);
  ctx.lineTo(x1, y1);
  ctx.lineWidth = width;
  ctx.strokeStyle = color;
  ctx.stroke();
}

function circle(ctx, x, y, radius, fill, stroke) {
  ctx.beginPath();
  ctx.arc(x, y, radius, 0, Math.PI * 2);
  ctx.fillStyle = fill;
  ctx.fill();
  if (stroke) {
    ctx.lineWidth = 1.5;
    ctx.strokeStyle = stroke;
    ctx.stroke();
  }
}

function drawMap(trial, sampleIndex, pins) {
  const { ctx, width, height } = surface($("birdseye"));
  if (width <= 38 || height <= 80) return;
  const scale = Math.min((width - 38) / 2.8, (height - 80) / 1.58);
  const centerX = width / 2 - scale;
  const centerY = height / 2;
  const plotX = (x) => centerX + x * scale;
  const plotY = (y) => centerY - y * scale;
  ctx.font = "11px system-ui";
  ctx.fillStyle = "#9db7c6";
  ctx.textAlign = "center";
  for (let x = 0; x <= 2; x += .25) {
    const major = x % .5 === 0;
    line(ctx, plotX(x), 20, plotX(x), height - 28, major ? "#2d4a5b" : "#1c384a");
    if (major) ctx.fillText(x.toFixed(1), plotX(x), height - 12);
  }
  for (const y of [-.5, -.25, 0, .25, .5]) {
    ctx.setLineDash(y === 0 ? [4, 5] : []);
    line(ctx, 20, plotY(y), width - 20, plotY(y), y === 0 ? "#476779" : "#213e50");
  }
  ctx.setLineDash([]);
  ctx.textAlign = "left";
  ctx.fillText("y ＋ 左", 14, 19);
  ctx.textAlign = "right";
  ctx.fillText("x / m", width - 12, height - 12);

  circle(ctx, plotX(2), plotY(0), .1 * scale, "#285b51", "#8ee9aa");
  ctx.fillStyle = "#b6e8ca";
  ctx.textAlign = "center";
  ctx.fillText("目標範囲", plotX(2), plotY(0) + .1 * scale + 16);

  function trace(last, color, dashed) {
    ctx.beginPath();
    ctx.moveTo(plotX(trial.motion[0][1]), plotY(trial.motion[0][2]));
    for (let i = 1; i <= last; i++) {
      const [, x, y] = trial.motion[i];
      ctx.lineTo(plotX(x), plotY(y));
    }
    ctx.setLineDash(dashed ? [4, 5] : []);
    ctx.strokeStyle = color;
    ctx.lineWidth = dashed ? 2 : 3;
    ctx.stroke();
    ctx.setLineDash([]);
  }
  trace(trial.motion.length - 1, "#597887", true);
  trace(sampleIndex, "#5be4ca", false);

  const [, x, y, yaw] = trial.motion[sampleIndex];
  const px = plotX(x);
  const py = plotY(y);
  const tipX = px + Math.cos(yaw) * .27 * scale;
  const tipY = py - Math.sin(yaw) * .27 * scale;
  circle(ctx, px, py, .2 * scale, "#1b7f7e66", "#76eddb");
  circle(ctx, px, py, 3, "#d7fff6");
  line(ctx, px, py, tipX, tipY, "#cbfcf4", 2);
  for (const side of [-1, 1]) {
    const angle = yaw + side * Math.PI / 6;
    line(ctx, tipX, tipY, tipX - 8 * Math.cos(angle), tipY + 8 * Math.sin(angle), "#cbfcf4", 2);
  }

  const occupied = [];
  const levels = [-58, 58, -88, 88, -118, 118, -34, 34];
  trial.events.forEach((event, index) => {
    const [, x, y] = trial.motion[event.sample];
    const anchorX = plotX(x);
    const anchorY = plotY(y);
    const margin = pins[index].offsetWidth / 2 + 7;
    const labelX = clamp(anchorX, margin, width - margin);
    let lane = occupied.findIndex((labels) => labels.every(
      ({ x, margin: prior }) => Math.abs(labelX - x) > margin + prior));
    if (lane < 0) {
      lane = occupied.length;
      occupied.push([]);
    }
    occupied[lane].push({ x: labelX, margin });
    const labelY = clamp(centerY + levels[lane % levels.length], 17, height - 33);
    const color = motionColors[event.kind];
    line(ctx, anchorX, anchorY, labelX, labelY, color + "8a");
    circle(ctx, anchorX, anchorY, 3.3, color, "#102738");
    pins[index].style.left = labelX + "px";
    pins[index].style.top = labelY + "px";
  });
}

function drawTimeline(trial, time) {
  const { ctx, width, height } = surface($("timeline"));
  if (width <= 2 || height <= 0) return;
  const x = (us) => 1 + clamp(us, 0, trial.end) / trial.end * (width - 2);
  const lane = height / 3;
  for (const row of [0, 1, 2]) {
    ctx.fillStyle = row === 1 ? "#f4f8fa" : "#eaf1f4";
    ctx.fillRect(0, row * lane + 1, width, lane - 2);
  }
  ctx.fillStyle = "#a64b2e55";
  for (const [start, end] of trial.outage) ctx.fillRect(x(start), 1, x(end) - x(start), lane - 2);
  for (const [at, kind, , detail] of trial.network) {
    if (kind === "nack") line(ctx, x(at), 10, x(at), lane - 4, "#2459a066");
    if (kind === "decision") line(ctx, x(at), lane + 12, x(at), 2 * lane - 4, "#ad4a2550");
    if (kind === "idr") line(ctx, x(at), lane + 3, x(at), lane + 12, detail ? "#007d76" : "#47747e");
  }
  for (const event of trial.events) {
    const color = event.kind === "stop" ? "#ac4a21" : event.kind === "timeout" ? "#875900" : "#007d76";
    circle(ctx, x(trial.motion[event.sample][0]), height - lane / 2, 3.5, color);
  }
  line(ctx, x(time), 0, x(time), height, "#122f42", 1.5);
}

function fillFields(id, fields) {
  $(id).replaceChildren(...fields.flatMap(([label, value, code]) => [
    node("dt", label), node("dd", value, code ? "codes" : ""),
  ]));
}

function reasonText(reason) {
  return reasonLabels[reason] ? reasonLabels[reason] + " / " + reason : reason;
}

function velocity(v, w) {
  return number(v) + " m/s、" + number(w) + " rad/s";
}

function eventTitle(trial, event, sample) {
  const position = " x " + number(sample[1]) + " m、y " + number(sample[2]) + " m";
  if (!event) return "選択時刻の真値" + position;
  const prefix = motionLabels[event.kind] + "地点" + position;
  if (event.kind === "stop" && event.terminal) return prefix + "。同じ物理更新で" + motionLabels[event.terminal] + "を記録。";
  if (event.kind === "stop" && event.evidence != null) {
    return prefix + "。速度目標がゼロになった時刻は " + seconds(trial.motion[event.evidence][0]) + "。";
  }
  return prefix;
}

function showEvidence(trial, time, sampleIndex, event, override) {
  const sample = trial.motion[sampleIndex];
  const applied = trial.motion[event?.evidence ?? sampleIndex];
  const seq = applied[6];
  const command = trial.commands[seq];
  const matched = applied[0] <= time && command && command.time <= applied[0];
  const source = matched ? command.frame : null;
  $("detail-heading").textContent = eventTitle(trial, event, sample);
  $("detail-time").textContent = seconds(time);
  $("applied-title").textContent = event?.kind === "stop" && event.evidence != null
    ? "速度目標がゼロになった更新の適用判定" : "ロボット側の適用判定";
  fillFields("applied", applied[0] <= time ? [
    ["判定時刻", seconds(applied[0])],
    ["指令番号", seq ? "#" + seq : "—"],
    ["適用理由", reasonText(applied[7]), true],
    ["指令の有効状態", applied[8] ? "有効" : "無効／未受信"],
    ["受理時刻", seconds(applied[11])],
    ["速度目標 v / ω", velocity(applied[9], applied[10])],
    ["選択時刻の実速度 v / ω", velocity(sample[4], sample[5])],
  ] : [["適用判定", "この時刻までの記録なし"]]);
  fillFields("command", matched ? [
    ["生成時刻", seconds(command.time)],
    ["有効期限", seconds(command.until)],
    ["制御状態", command.state, true],
    ["生成理由", reasonText(command.reason), true],
    ["目標 v / ω", velocity(command.v, command.w)],
    ["根拠画像", source ? frameId(source) + " · 生成時の画像年齢 " + number(command.age, 1) + " ms" : "なし"],
  ] : [["生成指令", "適用指令と対応する記録なし"]]);

  const key = override ?? source;
  const observation = trial.observations[key];
  const history = (trial.frames[key] ?? []).filter((entry) => entry[0] <= time);
  const recognition = history.find(([, stage]) => stage === "recognition_accepted" || stage === "recognition_rejected");
  $("frame-title").textContent = override ? "通信・映像ログで選んだ画像" : "指令の根拠画像";
  $("reset-frame").hidden = !override;
  const frameFields = key ? [
    ["画像ID", frameId(key) + " / stream " + key.split(":")[0], true],
    ["撮影時刻", seconds(trial.captures[key])],
    ["認識判定", recognition ? reasonText(observation?.reason ?? recognition[2]) : "この時刻までの記録なし", true],
  ] : [["画像", "適用指令に根拠画像なし"]];
  if (recognition && observation?.valid) {
    const [x, y, yaw] = observation.pose;
    frameFields.push(["受信画像からの推定", "x " + number(x) + " m、y " + number(y) + " m、yaw " + number(yaw) + " rad"]);
  }
  fillFields("frame", frameFields);
  $("stages").replaceChildren(...history.map(([at, stage, reason]) => {
    const item = node("li");
    item.append(node("span", seconds(at), "codes"),
      node("span", (stageLabels[stage] ?? stage) + " · " + reasonText(reason)));
    return item;
  }));
}

function networkTitle([, kind, key, detail]) {
  if (kind === "idr") return (detail ? "参照回復後のIDR実復号" : "IDR実復号") + " " + frameId(key);
  if (kind === "nack") return "再送要求 " + frameId(key) + " · " + detail;
  return "画像判定 " + frameId(key) + " · " + reasonText(detail);
}

function main() {
  if (!data?.trials.length) {
    $("trial").disabled = true;
    return;
  }
  $("data-warning").hidden = true;
  $("replay").hidden = false;
  $("study-report").href = data.report;
  for (const trial of data.trials) $("trial").add(new Option(trial.title, trial.id));

  let trial, time, selected, override, pins, eventButtons;
  let playing = false;
  let playbackToken = 0;
  let previousRender = -Infinity;

  function render() {
    const sampleIndex = Math.max(0, lastAtOrBefore(trial.motion, time));
    const sample = trial.motion[sampleIndex];
    $("clock").textContent = seconds(time) + " / " + number(trial.end / 1e6, 2);
    $("scrub").value = time;
    $("scrub").setAttribute("aria-valuetext", seconds(time));
    $("pose").textContent = "真値  x " + number(sample[1]) + " m  /  y " + number(sample[2]) +
      " m  /  " + velocity(sample[4], sample[5]);
    for (const buttons of [pins, eventButtons]) {
      buttons.forEach((button, index) => button.setAttribute("aria-pressed", String(index === selected)));
    }
    drawMap(trial, sampleIndex, pins);
    drawTimeline(trial, time);
    const display = trial.display[lastAtOrBefore(trial.display, time)];
    $("display-frame").textContent = display
      ? "選択時刻の表示採用ログ " + frameId(display[1]) +
        " · 画像年齢 " + number((time - trial.captures[display[1]]) / 1000, 1) + " ms"
      : "選択時刻までの表示採用ログなし";
    showEvidence(trial, time, sampleIndex, trial.events[selected], override);

    const end = lastAtOrBefore(trial.network, time);
    const start = lastAtOrBefore(trial.network, time - 1_500_000);
    const near = new Map();
    for (let i = end; i > start && near.size < 6; i--) {
      const entry = trial.network[i];
      const category = entry[1] + ":" + entry[3];
      if (!near.has(category)) near.set(category, entry);
    }
    const context = [...near.values()].reverse().map((entry) => {
      const item = node("li");
      const button = node("button", seconds(entry[0]) + " · " + networkTitle(entry), "secondary");
      button.type = "button";
      button.setAttribute("aria-pressed", String(entry[2] === override));
      button.addEventListener("click", () => {
        pause();
        override = entry[2];
        render();
        $("evidence").scrollIntoView({ block: "nearest" });
        $("reset-frame").focus({ preventScroll: true });
      });
      item.append(button);
      return item;
    });
    $("context").replaceChildren(...(context.length ? context : [
      node("li", "直前1.5秒に表示対象のイベントはありません。", "note"),
    ]));
  }

  function pause() {
    playing = false;
    playbackToken++;
    $("play").textContent = "再生";
  }

  function seek(at, index = null) {
    pause();
    time = clamp(at, 0, trial.end);
    selected = index;
    override = null;
    render();
  }

  function play() {
    if (playing) return pause();
    time = time >= trial.end ? 0 : time;
    selected = override = null;
    playing = true;
    const token = ++playbackToken;
    $("play").textContent = "一時停止";
    const offset = time;
    const start = performance.now();
    previousRender = -Infinity;
    function advance(now) {
      if (token !== playbackToken) return;
      time = Math.round(clamp(offset + (now - start) * 1000, 0, trial.end));
      if (now - previousRender >= 50 || time === trial.end) {
        render();
        previousRender = now;
      }
      if (time < trial.end) requestAnimationFrame(advance);
      else pause();
    }
    requestAnimationFrame(advance);
  }

  function loadTrial(id) {
    trial = data.trials.find((entry) => entry.id === id) ?? data.trials[0];
    $("trial").value = trial.id;
    $("trial-description").textContent = "T2 / " + (trial.mode === "joint" ? "R（joint）" : trial.mode) +
      " · " + trial.description;
    $("scrub").max = trial.end;
    const completion = trial.terminal;
    const outcome = $("outcome");
    outcome.dataset.outcome = completion.kind;
    outcome.textContent = completion.kind === "timeout"
      ? "時間切れ · 観測窓 " + seconds(trial.window, 0)
      : motionLabels[completion.kind] + " " + seconds(trial.motion[completion.sample][0], 2);
    $("measurements").textContent = "60秒窓の実復号 " + trial.counts.decoded.toLocaleString("ja-JP") +
      " 枚 · 試行全体のIP送信試行量 " + trial.totalBytes.toLocaleString("ja-JP") + " bytes";
    $("ticks").replaceChildren(...[0, .25, .5, .75, 1].map((factor) =>
      node("span", Math.round(factor * trial.end / 1e6) + "s")));
    for (const [id, filename] of [
      ["world-log", "world.csv"], ["decode-log", "decode_events.csv"],
      ["command-log", "commands.csv"], ["applied-log", "udp_applied_commands.csv"],
    ]) $(id).href = trial.source + filename;

    const snapshot = trial.snapshot;
    const photo = $("snapshot");
    photo.hidden = !snapshot;
    $("jump-image").disabled = !snapshot;
    if (snapshot) {
      photo.src = snapshot.url;
      $("snapshot-note").textContent = frameId(snapshot.frame) + " · 表示採用 " + seconds(snapshot.time) +
        "。この試行の画像保存は1枚です。";
    } else {
      photo.removeAttribute("src");
      $("snapshot-note").textContent = "保存された受信画像なし";
    }

    function eventButton(event, index, onMap) {
      const at = trial.motion[event.sample][0];
      const label = motionLabels[event.kind];
      const button = node("button", label, onMap ? "pin" : "secondary");
      button.type = "button";
      button.dataset.kind = event.kind;
      button.setAttribute("aria-label", label + " " + seconds(at));
      if (!onMap) button.append(node("small", seconds(at)));
      button.addEventListener("click", () => seek(at, index));
      return button;
    }
    pins = trial.events.map((event, index) => eventButton(event, index, true));
    eventButtons = trial.events.map((event, index) => eventButton(event, index, false));
    $("map-pins").replaceChildren(...pins);
    $("events").replaceChildren(...eventButtons);
    seek(trial.motion[trial.events[trial.initial].sample][0], trial.initial);
  }

  $("trial").addEventListener("change", (event) => loadTrial(event.target.value));
  $("play").addEventListener("click", play);
  $("rewind").addEventListener("click", () => seek(0));
  $("scrub").addEventListener("input", (event) => seek(Number(event.target.value)));
  $("jump-image").addEventListener("click", () => seek(trial.snapshot.time));
  $("snapshot").addEventListener("error", () => {
    $("snapshot").hidden = true;
    $("jump-image").disabled = true;
    $("snapshot-note").textContent = "保存画像のファイルを読み込めません。元の試行フォルダーを確認してください。";
  });
  $("reset-frame").addEventListener("click", () => {
    override = null;
    render();
  });
  $("timeline").addEventListener("click", (event) => {
    const width = event.currentTarget.getBoundingClientRect().width;
    seek(Math.round(trial.end * event.offsetX / width));
  });
  new ResizeObserver(() => {
    drawMap(trial, Math.max(0, lastAtOrBefore(trial.motion, time)), pins);
    drawTimeline(trial, time);
  }).observe($("map"));
  loadTrial("outage_T2_joint");
}

main();
