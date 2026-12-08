#!/usr/bin/env python3
"""GoRamp - shift dashboard, served by Python (standard library only).

Run:
    export FR24_SANDBOX_TOKEN="your-sandbox-token"   # from fr24api.flightradar24.com > Key management
    python3 goramp.py
Then open http://127.0.0.1:8000

- Flights, notes and preferences are saved to goramp_state.json next to this file.
- The Radar page calls the Flightradar24 API *sandbox* (static sample data, no credits).
  The token stays on the server; the browser only talks to /api/radar.
"""
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

# ---------------------------------------------------------------- config
FR24_TOKEN = os.environ.get("FR24_SANDBOX_TOKEN") or "01a253e5-df6d-71d2-93ed-eada8a3131b0|rI8TeDhUps3RNlSHmYZzeSbGidBbRBlCteMFzEfa78237e84"  # sandbox key; env var overrides it
FR24_USE_SANDBOX = os.environ.get("FR24_USE_SANDBOX", "1") != "0"
FR24_BASE = "https://fr24api.flightradar24.com/api"
# A sandbox key returns static sample data from the normal URLs; older docs also mention a
# /sandbox path prefix. In sandbox mode we try the normal URL first, then the prefixed one.
FR24_BASES = [FR24_BASE, FR24_BASE + "/sandbox"] if FR24_USE_SANDBOX else [FR24_BASE]
# north,south,west,east - the sandbox returns static data whatever you pick
RADAR_BOUNDS = os.environ.get("RADAR_BOUNDS", "42.473,37.331,-10.014,-2.0")
HOST = os.environ.get("HOST", "127.0.0.1")
PORT = int(os.environ.get("PORT", "8000"))
STATE_FILE = Path(os.environ.get("GORAMP_STATE") or Path(__file__).with_name("goramp_state.json"))
RADAR_TTL = 30  # seconds

# ------------------------------------------------------- state + validation
def minutes(value):
    h, m = value.split(":")
    return int(h) * 60 + int(m)

def valid_time(v):
    return isinstance(v, str) and re.fullmatch(r"([01]\d|2[0-3]):[0-5]\d", v) is not None

def valid_flight(f):
    return (
        isinstance(f, dict)
        and isinstance(f.get("number"), str) and re.fullmatch(r"[A-Z0-9-]{2,12}", f["number"])
        and isinstance(f.get("gate"), str) and re.fullmatch(r"[A-Z0-9-]{1,8}", f["gate"])
        and valid_time(f.get("arrival")) and valid_time(f.get("departure"))
        and minutes(f["arrival"]) >= 30
        and minutes(f["departure"]) > minutes(f["arrival"])
    )

def valid_state(s):
    return (
        isinstance(s, dict)
        and isinstance(s.get("flights"), list) and all(valid_flight(f) for f in s["flights"])
        and isinstance(s.get("notes"), str) and len(s["notes"]) <= 10000
        and isinstance(s.get("reminders"), bool)
        and isinstance(s.get("acknowledged"), list)
        and all(isinstance(i, str) for i in s["acknowledged"])
    )

_lock = threading.Lock()

# ------------------------------------------------------------ radar proxy
_radar_cache = {"at": 0.0, "body": None}

def fetch_radar():
    if not FR24_TOKEN:
        return {"error": "No Flightradar24 token set. Export FR24_SANDBOX_TOKEN and restart the server."}
    now = time.time()
    if _radar_cache["body"] and now - _radar_cache["at"] < RADAR_TTL:
        return _radar_cache["body"]
    query = urllib.parse.urlencode({"bounds": RADAR_BOUNDS})
    headers = {
        "Accept": "application/json",
        "Accept-Version": "v1",
        "Authorization": f"Bearer {FR24_TOKEN.strip()}",
        "User-Agent": "GoRamp/1.0 (+python)",
    }
    body = None
    error = "Could not reach Flightradar24."
    for base in FR24_BASES:
        req = urllib.request.Request(f"{base}/live/flight-positions/full?{query}", headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=10) as res:
                body = json.load(res)
            break
        except urllib.error.HTTPError as exc:
            try:
                detail = exc.read().decode("utf-8", "replace")[:300]
            except Exception:
                detail = ""
            error = f"Flightradar24 returned HTTP {exc.code}. {detail}".strip()
            if exc.code != 404:
                return {"error": error}
        except (urllib.error.URLError, TimeoutError, ValueError):
            return {"error": "Could not reach Flightradar24."}
    if body is None:
        return {"error": error}
    _radar_cache.update(at=now, body=body)
    return body

# ------------------------------------------------------------------ server
PAGE = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>GoRamp — Shift Dashboard</title>
<style>
  :root {
    --blue:#2457e7; --ink:#182236; --muted:#627086;
    --line:#e0e5ef; --bg:#f4f6fa; --white:#fff;
  }
  * { box-sizing:border-box }
  body {
    margin:0; background:var(--bg); color:var(--ink);
    font:15px/1.5 system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif;
  }
  button,input,textarea { font:inherit }
  button,a,input,textarea { -webkit-tap-highlight-color:transparent }
  button,a { touch-action:manipulation }
  button { cursor:pointer }
  button:focus-visible,a:focus-visible,input:focus-visible,textarea:focus-visible {
    outline:3px solid #89a7ff; outline-offset:3px;
  }
  a { color:var(--blue) }
  header {
    background:var(--white); border-bottom:1px solid var(--line);
    padding:18px max(20px,calc((100vw - 1120px)/2));
  }
  .topbar,.row,.section-heading {
    display:flex; align-items:center; justify-content:space-between; gap:16px;
  }
  .brand { font-size:25px; font-weight:800; text-decoration:none; color:var(--ink) }
  .brand span { color:var(--blue) }
  .clock { display:flex; align-items:center; gap:10px; color:var(--muted); font-size:13px }
  .clock input { width:auto; padding:7px 10px }
  nav { display:flex; gap:6px; flex-wrap:wrap; margin-top:18px }
  nav a {
    text-decoration:none; color:var(--muted); font-weight:600;
    border-radius:9px; padding:9px 14px;
  }
  nav a[aria-current="page"] { background:#edf2ff; color:var(--blue) }
  main { max-width:1120px; margin:auto; padding:32px 20px 60px }
  h1 { font-size:30px; letter-spacing:-1px; margin:8px 0 }
  h2 { font-size:19px; margin:0 0 12px }
  h3 { font-size:16px; margin:0 }
  p { margin:8px 0 16px }
  .muted,small { color:var(--muted) }
  .eyebrow { font-size:11px; font-weight:800; letter-spacing:1.5px; color:var(--blue) }
  .subtitle { margin-bottom:28px; color:var(--muted) }
  .grid { display:grid; grid-template-columns:repeat(3,minmax(0,1fr)); gap:18px }
  .panel,.card {
    background:var(--white); border:1px solid var(--line); border-radius:16px; padding:24px;
  }
  .card { display:block; color:inherit; text-decoration:none }
  a.card:hover { border-color:#91aaf5; box-shadow:0 6px 20px #18223608 }
  .flight-number { font-size:23px; font-weight:750 }
  .badge {
    display:inline-block; border-radius:20px; background:#edf2ff; color:var(--blue);
    padding:4px 10px; font-size:12px; font-weight:650;
  }
  .badge.warn { background:#fff2d9; color:#80530b }
  .badge.success { background:#e5f6ed; color:#196b43 }
  .times { display:flex; justify-content:space-between; align-items:center; margin:25px 0 }
  .times strong { font-size:23px; display:block }
  .metrics { display:flex; gap:20px; border-top:1px solid var(--line); padding-top:16px }
  .metrics small,.metrics strong { display:block }
  .button {
    display:inline-flex; justify-content:center; align-items:center; gap:8px;
    border:1px solid transparent; border-radius:9px; background:var(--blue);
    color:white; font-weight:650; padding:11px 17px; text-decoration:none;
  }
  .button.secondary { color:var(--ink); background:white; border-color:var(--line) }
  .button:disabled { opacity:.45; cursor:default }
  .actions { display:flex; flex-wrap:wrap; gap:10px; margin-top:24px }
  .section-heading { margin:24px 0 18px }
  .section-heading h2 { margin:0 }
  .detail { max-width:720px }
  .detail-row { padding:16px 0; border-bottom:1px solid var(--line) }
  .detail-row:last-child { border:0 }
  .stack { display:grid; gap:18px }
  .field-grid { display:grid; grid-template-columns:1fr 1fr; gap:18px }
  label { display:grid; gap:7px; font-weight:600 }
  input,textarea {
    width:100%; border:1px solid #cbd3e1; background:white; border-radius:8px;
    padding:12px; color:var(--ink);
  }
  textarea { min-height:220px; resize:vertical }
  .info { background:#eef3ff; border-radius:10px; padding:16px; font-size:14px }
  .error { color:#af2833; min-height:24px; margin-top:12px }
  .big { font-size:60px; font-weight:750; letter-spacing:-3px; margin:12px 0 }
  .table-wrap { overflow-x:auto }
  table { width:100%; border-collapse:collapse; white-space:nowrap }
  th,td { padding:14px 16px; text-align:left; border-bottom:1px solid var(--line) }
  th { color:var(--muted); font-size:12px }
  .tour {
    border:1px solid #c7d5ff; background:#edf2ff; border-radius:12px;
    padding:18px; margin-bottom:28px;
  }
  .tour p { margin:6px 0 0 }
  .tour .actions { margin-top:12px }
  .checkbox { display:flex; align-items:center; gap:12px }
  .checkbox input { width:20px; height:20px }
  #notice {
    position:fixed; bottom:24px; left:50%; transform:translateX(-50%);
    background:var(--ink); color:white; border-radius:10px;
    padding:12px 20px; box-shadow:0 8px 30px #0002; max-width:90vw;
  }
  #notice:empty { display:none }
  footer { margin-top:32px; color:var(--muted); font-size:12px }
  @media(max-width:800px) {
    .grid { grid-template-columns:1fr }
    .topbar { align-items:flex-start; flex-wrap:wrap }
    .field-grid { grid-template-columns:1fr }
    h1 { font-size:26px }
    nav a { padding:8px 10px; font-size:14px }
    .section-heading { align-items:flex-start; flex-wrap:wrap }
    .panel,.card { padding:20px }
    .detail-row { align-items:flex-start; flex-wrap:wrap }
  }
</style>
</head>
<body>
<header>
  <div class="topbar">
    <a class="brand" href="#overview">Go<span>Ramp</span></a>
    <label class="clock">
      Demo time
      <input id="clock" type="time" value="09:00" aria-label="Demo time">
    </label>
  </div>
  <nav aria-label="Main navigation"></nav>
</header>

<main id="app"></main>
<div id="notice" role="status" aria-live="polite"></div>

<script>
"use strict";

const initialFlights = [
  { number:"GR204", gate:"B12", arrival:"09:30", departure:"10:15" },
  { number:"GR318", gate:"B08", arrival:"11:00", departure:"11:45" },
  { number:"GR452", gate:"B14", arrival:"12:30", departure:"13:20" }
];

const defaults = {
  flights: initialFlights,
  notes: "GR204 · Gate B12\nConfirm belt loader before 09:10 prep.\n\nGR318 · Gate B08\nCheck headset at handover.",
  reminders: true,
  acknowledged: []
};

function minutes(value) {
  const [hours, mins] = value.split(":").map(Number);
  return hours * 60 + mins;
}
function validTime(value) {
  return typeof value === "string" && /^([01]\d|2[0-3]):[0-5]\d$/.test(value);
}
function validFlight(f) {
  return f && typeof f.number === "string" && /^[A-Z0-9-]{2,12}$/.test(f.number)
    && typeof f.gate === "string" && /^[A-Z0-9-]{1,8}$/.test(f.gate)
    && validTime(f.arrival) && validTime(f.departure)
    && minutes(f.arrival) >= 30
    && minutes(f.departure) > minutes(f.arrival);
}
async function loadState() {
  try {
    const res = await fetch("/api/state");
    const saved = await res.json();
    if (!saved || !Array.isArray(saved.flights) || !saved.flights.every(validFlight)) {
      return structuredClone(defaults);
    }
    return {
      flights: saved.flights,
      notes: typeof saved.notes === "string" ? saved.notes : defaults.notes,
      reminders: typeof saved.reminders === "boolean" ? saved.reminders : true,
      acknowledged: Array.isArray(saved.acknowledged)
        ? saved.acknowledged.filter(id => typeof id === "string") : []
    };
  } catch {
    return structuredClone(defaults);
  }
}

let state = structuredClone(defaults);
let demoTime = "09:00";
let tourStep = -1;
let noticeTimer;

const app = document.getElementById("app");
const clock = document.getElementById("clock");

function escapeHTML(value) {
  return String(value).replace(/[&<>"']/g, char => ({
    "&":"&amp;", "<":"&lt;", ">":"&gt;", '"':"&quot;", "'":"&#39;"
  }[char]));
}
const e = escapeHTML;

function timeLabel(total) {
  total = ((total % 1440) + 1440) % 1440;
  return `${String(Math.floor(total / 60)).padStart(2,"0")}:${String(total % 60).padStart(2,"0")}`;
}
function prep(flight) { return minutes(flight.arrival) - 20; }
function sortedFlights() {
  return [...state.flights].sort((a,b) => minutes(a.arrival) - minutes(b.arrival));
}
function flightLink(flight) {
  return "#flight/" + encodeURIComponent(flight.number);
}
function notify(message) {
  clearTimeout(noticeTimer);
  document.getElementById("notice").textContent = message;
  noticeTimer = setTimeout(() => {
    document.getElementById("notice").textContent = "";
  }, 4500);
}
function saveState() {
  fetch("/api/state", {
    method: "POST",
    headers: {"Content-Type": "application/json"},
    body: JSON.stringify(state)
  }).then(res => {
    if (!res.ok) notify("Server rejected the changes. They will last for this session only.");
  }).catch(() => notify("Could not reach the GoRamp server. Changes will last for this session only."));
  return true;
}
function go(route) {
  if (location.hash === "#" + route) render();
  else location.hash = route;
}
function title(heading, description) {
  return `<div class="eyebrow">PERSONAL SHIFT WORKSPACE</div>
    <h1>${e(heading)}</h1><p class="subtitle">${e(description)}</p>`;
}
function status(flight) {
  const now = minutes(demoTime);
  if (now >= minutes(flight.departure)) return ["Departed","success"];
  if (now >= minutes(flight.arrival)) return ["On stand","warn"];
  if (now >= prep(flight)) return ["Prep now","warn"];
  return ["Upcoming",""];
}
function flightCard(flight) {
  const [label, type] = status(flight);
  return `<a class="card" href="${flightLink(flight)}">
    <div class="row">
      <span class="flight-number">${e(flight.number)}</span>
      <span class="badge ${type}">${label}</span>
    </div>
    <p class="muted">Gate ${e(flight.gate)}</p>
    <div class="times">
      <div><small>Arrival</small><strong>${e(flight.arrival)}</strong></div>
      <span class="muted" aria-hidden="true">→</span>
      <div><small>Departure</small><strong>${e(flight.departure)}</strong></div>
    </div>
    <div class="metrics">
      <div><small>Prep starts</small><strong>${timeLabel(prep(flight))}</strong></div>
      <div><small>Reminders</small><strong>30 / 20 / 10 min</strong></div>
    </div>
  </a>`;
}

function overview() {
  return title("Shift overview", `Sample shift · 07:00–15:00 · Demo time ${demoTime}`)
    + `<div class="section-heading">
      <h2>${state.flights.length} flights · Ordered by arrival</h2>
      <a class="button" href="#add">+ Add flight</a>
    </div>
    <div class="grid">${sortedFlights().map(flightCard).join("")}</div>
    <div class="actions">
      <a class="button secondary" href="#downtime">View downtime</a>
      <button class="button secondary" data-action="start-tour">Start walkthrough</button>
    </div>`;
}

function details(number) {
  const flight = state.flights.find(item => item.number === number);
  if (!flight) {
    return title("Flight not found", "This flight is not in your current schedule.")
      + `<a href="#overview">Return to overview</a>`;
  }
  const rows = [
    ["Gate", flight.gate],
    ["Arrival", flight.arrival],
    ["Departure", flight.departure],
    ["Recommended prep", "20 minutes"],
    ["Prep starts", timeLabel(prep(flight))]
  ];
  return title(flight.number, "Flight details · Same-day sample schedule")
    + `<div class="detail stack">
      <section class="panel">
        ${rows.map(([label,value]) => `<div class="row detail-row">
          <span class="muted">${e(label)}</span><strong>${e(value)}</strong>
        </div>`).join("")}
      </section>
      <section class="panel">
        <h2>Reminders</h2>
        ${[30,20,10].map(offset => `<div class="row detail-row">
          <strong>${timeLabel(minutes(flight.arrival)-offset)}</strong>
          <span>${offset} minutes before arrival</span>
        </div>`).join("")}
      </section>
      <div class="actions">
        <a class="button" href="#overview">Back to overview</a>
        <a class="button secondary" href="#alerts">Check alerts</a>
      </div>
    </div>`;
}

function addPage() {
  return title("Add flight", "Enter the flight details you already receive during your shift.")
    + `<form id="flight-form" class="panel detail">
      <div class="field-grid">
        <label>Flight number
          <input name="number" placeholder="GR560" required maxlength="12"
            pattern="[A-Za-z0-9-]{2,12}" autocomplete="off">
        </label>
        <label>Gate
          <input name="gate" placeholder="B10" required maxlength="8"
            pattern="[A-Za-z0-9-]{1,8}" autocomplete="off">
        </label>
        <label>Arrival
          <input name="arrival" type="time" min="00:30" value="14:00" required>
        </label>
        <label>Departure
          <input name="departure" type="time" value="14:45" required>
        </label>
      </div>
      <p class="info" style="margin-top:22px">
        Prep starts 20 minutes before arrival. Reminders appear 30, 20,
        and 10 minutes before arrival. This demo supports same-day flights
        with arrivals at or after 00:30; overnight flights are not supported.
      </p>
      <small>Use sample information only. Do not enter confidential airline or employee data.</small>
      <div id="form-error" class="error" role="alert"></div>
      <div class="actions">
        <button class="button" type="submit">Save flight</button>
        <a class="button secondary" href="#overview">Cancel</a>
      </div>
    </form>`;
}

function alertsPage() {
  const now = minutes(demoTime);
  if (!state.reminders) {
    return title("Alerts", "In-app reminders are currently turned off.")
      + `<a class="button" href="#settings">Open settings</a>`;
  }
  const reminders = sortedFlights().flatMap(flight => [30,20,10].map(offset => {
    const at = minutes(flight.arrival) - offset;
    const id = `${flight.number}|${flight.arrival}|${offset}`;
    return {flight,offset,at,id};
  })).sort((a,b) => a.at-b.at);

  return title("Alerts", `Reminders calculated at demo time ${demoTime}. Adjust the clock above to test.`)
    + `<div class="stack">${reminders.map(item => {
      const {flight,offset,at,id} = item;
      const read = state.acknowledged.includes(id);
      const past = now >= minutes(flight.arrival);
      const due = at <= now && !past;
      const label = read ? "Acknowledged" : past ? "Past" : due ? "Due" : "Upcoming";
      return `<article class="panel">
        <div class="row">
          <h3><a href="${flightLink(flight)}">${e(flight.number)}</a> · Gate ${e(flight.gate)}</h3>
          <span class="badge ${due && !read ? "warn" : read ? "success" : ""}">${label}</span>
        </div>
        <p class="muted">${offset}-minute reminder · ${timeLabel(at)} · Arrival ${e(flight.arrival)}</p>
        <div class="row">
          <strong>${at > now ? `${at-now} min until reminder` : past ? "Arrival time has passed" : "Reminder time reached"}</strong>
          ${!read && due ? `<button class="button secondary" data-ack="${e(id)}">Acknowledge</button>` : ""}
        </div>
      </article>`;
    }).join("") || `<p>No scheduled reminders.</p>`}</div>`;
}

function downtimePage() {
  const flights = sortedFlights();
  const now = minutes(demoTime);
  // Treat prep through departure as a busy interval; merge any overlaps.
  const intervals = flights.map(f => [prep(f),minutes(f.departure)])
    .sort((a,b) => a[0]-b[0]);
  const merged = [];
  for (const interval of intervals) {
    const previous = merged[merged.length-1];
    if (previous && interval[0] <= previous[1]) {
      previous[1] = Math.max(previous[1],interval[1]);
    } else merged.push([...interval]);
  }
  const active = merged.find(([start,end]) => now >= start && now < end);
  const next = merged.find(([start]) => start > now);
  const gap = active ? 0 : next ? next[0]-now : null;
  const explanation = active
    ? `Prep or turnaround is in progress. The current busy period ends at ${timeLabel(active[1])}.`
    : next
      ? `Your next prep period starts at ${timeLabel(next[0])}.`
      : "There are no remaining scheduled flights. No downtime estimate is available.";

  return title("Downtime", "Planning estimates based on a 20-minute preparation period.")
    + `<section class="panel">
      <span class="muted">Available now · Demo time ${e(demoTime)}</span>
      <div class="big">${gap === null ? "—" : `${gap} min`}</div>
      <p>${e(explanation)}</p>
      <small>Prep and turnaround are excluded. This is not guaranteed break time.</small>
    </section>
    <div class="section-heading"><h2>Flight schedule</h2></div>
    <div class="panel table-wrap">
      <table>
        <thead><tr><th>Flight</th><th>Gate</th><th>Prep</th><th>Arrival</th><th>Departure</th></tr></thead>
        <tbody>${flights.map(f => `<tr>
          <td><a href="${flightLink(f)}">${e(f.number)}</a></td>
          <td>${e(f.gate)}</td><td>${timeLabel(prep(f))}</td>
          <td>${e(f.arrival)}</td><td>${e(f.departure)}</td>
        </tr>`).join("")}</tbody>
      </table>
    </div>`;
}

function notesPage() {
  return title("Notes", "Personal shift tasks · Saved on the GoRamp server")
    + `<form id="notes-form" class="panel detail">
      <label>Shift notes
        <textarea name="notes" maxlength="10000">${e(state.notes)}</textarea>
      </label>
      <p class="muted">Do not store confidential or sensitive information here.</p>
      <button class="button" type="submit">Save notes</button>
    </form>`;
}

function settingsPage() {
  return title("Settings", "Personal preferences for this standalone demonstration.")
    + `<form id="settings-form" class="panel detail stack">
      <label class="checkbox">
        <input name="reminders" type="checkbox" ${state.reminders ? "checked" : ""}>
        Enable in-app reminders
      </label>
      <p class="info">
        Reminder timing: 30, 20, and 10 minutes before arrival.
        These are in-app demo reminders, not background or device notifications.
      </p>
      <p class="muted">
        Flights, notes, and preferences are saved by the GoRamp Python server
        (goramp_state.json). The Radar page uses Flightradar24 sandbox data,
        which is static sample data. There is no account authentication.
      </p>
      <div><button class="button" type="submit">Save settings</button></div>
    </form>`;
}

function radarPage() {
  return title("Radar", "Aircraft near the ramp · Flightradar24 sandbox")
    + `<section class="panel">
      <div class="row">
        <span class="badge warn">Sandbox · static sample data</span>
        <button class="button secondary" data-action="radar-refresh">Refresh</button>
      </div>
      <div id="radar-body" class="table-wrap" style="margin-top:16px">Loading…</div>
    </section>`;
}

async function loadRadar() {
  let html;
  try {
    const res = await fetch("/api/radar");
    const data = await res.json();
    if (data.error) {
      html = `<p class="info">${e(data.error)}</p>`;
    } else if (!data.data || !data.data.length) {
      html = `<p class="muted">No aircraft returned.</p>`;
    } else {
      const val = v => (v === null || v === undefined || v === "") ? "—" : e(v);
      html = `<table>
        <thead><tr><th>Flight</th><th>Callsign</th><th>Type</th><th>Reg</th>
          <th>Route</th><th>Alt (ft)</th><th>Speed (kt)</th><th>Heading</th></tr></thead>
        <tbody>${data.data.map(a => `<tr>
          <td>${val(a.flight)}</td><td>${val(a.callsign)}</td>
          <td>${val(a.type)}</td><td>${val(a.reg)}</td>
          <td>${val(a.orig_iata || a.orig_icao)} → ${val(a.dest_iata || a.dest_icao)}</td>
          <td>${val(a.alt)}</td><td>${val(a.gspeed)}</td><td>${val(a.track)}°</td>
        </tr>`).join("")}</tbody>
      </table>`;
    }
  } catch {
    html = `<p class="info">Could not load radar data.</p>`;
  }
  const body = document.getElementById("radar-body");
  if (body) body.innerHTML = html;
}

function tourSteps() {
  const first = sortedFlights()[0];
  return [
    ["overview","Review your shift","Open flight cards to inspect scheduled arrivals and preparation times."],
    ["add","Add a flight","Enter a unique flight number, gate, arrival, and departure; then select Save flight."],
    [first ? "flight/"+encodeURIComponent(first.number) : "overview",
      "View flight details","Check the gate, timing, prep start, and all three reminders."],
    ["alerts","Check alerts","Adjust the demo clock to a reminder time, then acknowledge a due reminder."],
    ["downtime","Review downtime","See the available gap before prep. Overlapping busy periods are combined."],
    ["notes","Save your notes","Record a sample shift task and select Save notes."],
    ["settings","Manage preferences","Turn in-app reminders on or off, save, and return to Overview."]
  ];
}
function tourBanner() {
  if (tourStep < 0) return "";
  const steps = tourSteps();
  const [,heading,description] = steps[tourStep];
  return `<aside class="tour" aria-label="Guided walkthrough">
    <strong>Step ${tourStep+1} of ${steps.length}: ${e(heading)}</strong>
    <p>${e(description)}</p>
    <div class="actions">
      <button class="button secondary" data-action="tour-back" ${tourStep===0 ? "disabled" : ""}>Previous</button>
      <button class="button" data-action="tour-next">${tourStep===steps.length-1 ? "Finish" : "Next step"}</button>
      <button class="button secondary" data-action="tour-exit">Exit walkthrough</button>
    </div>
  </aside>`;
}

function render() {
  const route = location.hash.slice(1) || "overview";
  const section = route.startsWith("flight/") ? "overview" : route;
  const navigation = [
    ["overview","Overview"], ["alerts","Alerts"], ["downtime","Downtime"],
    ["radar","Radar"], ["notes","Notes"], ["settings","Settings"]
  ];
  document.querySelector("nav").innerHTML = navigation.map(([key,label]) =>
    `<a href="#${key}" ${section===key ? 'aria-current="page"' : ""}>${label}</a>`
  ).join("");

  let content;
  if (route.startsWith("flight/")) {
    try { content = details(decodeURIComponent(route.slice(7))); }
    catch { content = title("Invalid address","Use the navigation to return to your schedule."); }
  } else {
    const pages = {
      overview, add:addPage, alerts:alertsPage, downtime:downtimePage,
      radar:radarPage, notes:notesPage, settings:settingsPage
    };
    content = (pages[route] || overview)();
  }
  app.innerHTML = tourBanner() + content
    + `<footer>GoRamp Python demo · Sample data · All times refer to the same demo day.</footer>`;
  if (route === "radar") loadRadar();
}

clock.addEventListener("change", () => {
  if (!validTime(clock.value)) {
    clock.value = demoTime;
    return;
  }
  demoTime = clock.value;
  render();
});

app.addEventListener("submit", event => {
  event.preventDefault();
  const form = event.target;
  const fields = new FormData(form);

  if (form.id === "flight-form") {
    const flight = {
      number:String(fields.get("number")).trim().toUpperCase(),
      gate:String(fields.get("gate")).trim().toUpperCase(),
      arrival:String(fields.get("arrival")),
      departure:String(fields.get("departure"))
    };
    const error = document.getElementById("form-error");
    if (!validFlight(flight)) {
      error.textContent = "Use a valid flight number and gate. Departure must be after arrival on the same day; arrival must be at or after 00:30.";
      return;
    }
    if (state.flights.some(f => f.number === flight.number)) {
      error.textContent = "That flight number already exists. Use a unique number.";
      return;
    }
    state.flights.push(flight);
    const stored = saveState();
    go("overview");
    if (stored) notify(`${flight.number} saved. Alerts and downtime updated.`);
  }

  if (form.id === "notes-form") {
    state.notes = String(fields.get("notes"));
    if (saveState()) notify("Notes saved.");
  }

  if (form.id === "settings-form") {
    state.reminders = fields.has("reminders");
    const stored = saveState();
    render();
    if (stored) notify("Preferences saved.");
  }
});

app.addEventListener("click", event => {
  const button = event.target.closest("button");
  if (!button) return;

  if (button.dataset.ack) {
    state.acknowledged.push(button.dataset.ack);
    const stored = saveState();
    render();
    if (stored) notify("Reminder acknowledged.");
    return;
  }

  const action = button.dataset.action;
  if (action === "radar-refresh") { loadRadar(); return; }
  if (action === "start-tour") tourStep = 0;
  else if (action === "tour-exit") tourStep = -1;
  else if (action === "tour-back" && tourStep > 0) tourStep--;
  else if (action === "tour-next") {
    tourStep++;
    if (tourStep >= tourSteps().length) {
      tourStep = -1;
      notify("Walkthrough complete. You can continue exploring.");
    }
  } else return;

  go(tourStep < 0 ? "overview" : tourSteps()[tourStep][0]);
});

window.addEventListener("hashchange", () => {
  render();
  window.scrollTo(0,0);
});
loadState().then(s => { state = s; render(); });
</script>
</body>
</html>
"""

class Handler(BaseHTTPRequestHandler):
    def _send(self, status, body, ctype="application/json"):
        raw = body if isinstance(body, bytes) else body.encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", ctype + "; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(raw)

    def do_GET(self):
        path = self.path.split("?")[0]
        if path == "/":
            self._send(200, PAGE, "text/html")
        elif path == "/api/state":
            with _lock:
                try:
                    data = STATE_FILE.read_text(encoding="utf-8")
                except FileNotFoundError:
                    data = "null"
            self._send(200, data)
        elif path == "/api/radar":
            self._send(200, json.dumps(fetch_radar()))
        else:
            self._send(404, json.dumps({"error": "not found"}))

    def do_POST(self):
        if self.path.split("?")[0] != "/api/state":
            return self._send(404, json.dumps({"error": "not found"}))
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if length > 200_000:
                raise ValueError
            state = json.loads(self.rfile.read(length))
        except ValueError:
            return self._send(400, json.dumps({"error": "bad request"}))
        if not valid_state(state):
            return self._send(400, json.dumps({"error": "invalid state"}))
        with _lock:
            STATE_FILE.write_text(json.dumps(state, indent=2), encoding="utf-8")
        self._send(200, json.dumps({"ok": True}))

    def log_message(self, *args):
        pass


if __name__ == "__main__":
    mode = "sandbox" if FR24_USE_SANDBOX else "LIVE (uses credits)"
    print(f"GoRamp on http://{HOST}:{PORT} · Flightradar24 {mode} · token {'set' if FR24_TOKEN else 'NOT set'}")
    ThreadingHTTPServer((HOST, PORT), Handler).serve_forever()
