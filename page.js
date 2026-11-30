"use strict";

async function readBenchmark(url) {
  const response = await fetch(url, {cache: "no-cache"});
  if (!response.ok) throw new Error("Benchmark data unavailable");
  return response.json();
}

function addRow(body, values) {
  const row = body.insertRow();
  for (const value of values) row.insertCell().textContent = value;
}

function averageFps(windows) {
  let frames = 0;
  let seconds = 0;
  for (const window of windows) {
    frames += window.observed_completions;
    seconds += window.seconds;
  }
  return frames / seconds;
}

async function showProfiles() {
  const {runs} = await readBenchmark(document.querySelector("#profile-data").href);
  const body = document.querySelector("#profiles");
  let featured;
  for (const [key, label] of [
    ["performance", "Performance (default)"],
    ["fast", "Fast"],
    ["reduced-detail", "Fast · reduced detail"],
  ]) {
    const trials = runs.filter(run => run.profile === key);
    const accepted = trials.filter(run => run.accepted);
    const qualifying = accepted.length + " of " + trials.length;
    if (!accepted.length) {
      addRow(body, [label, "—", "—", "—", qualifying]);
      continue;
    }
    const tight = accepted.map(run => run.routes.seed_circle);
    const wide = accepted.map(run => run.routes.circle_camera);
    const fps = averageFps([...tight, ...wide]);
    addRow(body, [label, averageFps(tight).toFixed(2), averageFps(wide).toFixed(2), fps.toFixed(2), qualifying]);
    if (!featured || fps > featured.fps) {
      featured = {fps, label: "Development average · " + label, date: document.querySelector("#profile-date").dateTime, link: "#benchmark"};
    }
  }
  return featured;
}

async function showRecording() {
  const {milestones} = await readBenchmark("benchmarks.json");
  const latest = milestones[milestones.length - 1];
  for (const date of document.querySelectorAll("#date, #recording-date")) {
    date.dateTime = latest.date;
    date.textContent = new Date(latest.date + "T12:00:00Z").toLocaleDateString("en", {month:"long", day:"numeric", year:"numeric", timeZone:"UTC"});
  }
  document.querySelector("#recorded-fps").textContent = latest.average_fps.toFixed(2);
  const body = document.querySelector("#routes");
  for (const route of latest.routes) {
    addRow(body, [route.name, route.frames, route.fps.toFixed(2), route.p95_ms.toFixed(1) + " ms"]);
  }
  document.querySelector("#display").textContent = latest.display_note;
  document.querySelector("#comparison").textContent = latest.comparison_note || "";
  const target = Math.min(120, latest.average_fps + 10);
  document.querySelector("#milestone").textContent = latest.average_fps >= 120
    ? "The 120 FPS recorded movement target has been reached."
    : "The next recorded movement milestone is " + target.toFixed(2) + " FPS.";
  const label = latest.preset ? "Recorded average · " + latest.preset : "Recorded movement average";
  return {fps: latest.average_fps, date: latest.date, label, link: "#recorded-milestone"};
}

async function showBenchmark() {
  const [profiles, recording] = await Promise.all([
    showProfiles().catch(() => {
      const cell = document.querySelector("#profiles").insertRow().insertCell();
      cell.colSpan = 5;
      cell.textContent = "Development benchmark data unavailable.";
    }),
    showRecording().catch(() => {
      document.querySelector("#display").textContent = "Recorded benchmark data unavailable.";
    }),
  ]);
  const latest = profiles && (!recording || profiles.date >= recording.date) ? profiles : recording;
  if (!latest) return;
  document.querySelector("#fps").textContent = latest.fps.toFixed(1);
  document.querySelector("#preset").textContent = latest.label;
  document.querySelector("#bar").style.width = Math.min(100, latest.fps / 120 * 100) + "%";
  document.querySelector("#benchmark-link").href = latest.link;
}

showBenchmark();
