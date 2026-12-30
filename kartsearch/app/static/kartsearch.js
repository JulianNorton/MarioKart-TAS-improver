"use strict";

const main = document.getElementById("main");
const parser = new DOMParser();
let pendingForm = null;

document.addEventListener("submit", async (event) => {
  const form = event.target;
  if (!form.matches("form[data-form]")) return;
  event.preventDefault();
  if (pendingForm) {
    pendingForm.querySelector(".form-feedback")?.focus();
    return;
  }

  const button = event.submitter || form.querySelector("button[type=submit]");
  const fields = new FormData(form);
  const body = form.enctype === "multipart/form-data" ? fields : new URLSearchParams(fields);
  form.querySelector(".form-feedback")?.remove();
  const feedback = document.createElement("div");
  feedback.className = "alert form-feedback";
  feedback.setAttribute("role", "status");
  feedback.tabIndex = -1;
  feedback.textContent = form.action.endsWith("/setup/choose")
    ? "Waiting for the Windows file chooser. Check behind other windows if needed."
    : "Working…";
  form.prepend(feedback);
  button.disabled = true;
  pendingForm = form;
  let navigating = false;

  try {
    const response = await fetch(form.action, {method: "POST", body});
    if (response.redirected && response.ok) {
      window.location.assign(response.url);
      navigating = true;
      return;
    }
    const content = await response.text();
    const reply = parser.parseFromString(content, "text/html");
    const message = reply.querySelector("[data-response-message]");
    const jsonError = response.headers.get("content-type")?.includes("application/json")
      ? JSON.parse(content).error?.text
      : null;
    if (message) feedback.replaceChildren(...message.childNodes);
    else feedback.textContent = jsonError || "The action could not be completed. Check the page and try again.";
    feedback.classList.toggle("destructive", !response.ok);
    const next = response.ok ? reply.querySelector("main > p > a") : null;
    if (next) feedback.append(next);
  } catch {
    feedback.classList.add("destructive");
    feedback.textContent = "The tool did not answer. Check whether the action took effect before trying again.";
  } finally {
    if (!navigating) {
      pendingForm = null;
      button.disabled = false;
      feedback.focus();
    }
  }
});

function startLiveUpdates() {
  const toggle = main.querySelector("[data-live-toggle]");
  if (!toggle) return;
  const message = main.querySelector("[data-live-message]");
  const regions = [...main.querySelectorAll("[data-live]")];
  let delay = Number(main.dataset.refresh) * 1000;
  let paused = false;
  let complete = false;
  let timer;
  let fetching = false;
  let updatedState = "";

  toggle.parentElement.hidden = false;

  function schedule(wait = delay) {
    clearTimeout(timer);
    if (!complete && !paused && !document.hidden) timer = setTimeout(update, wait);
  }

  function refreshMap(region) {
    const map = region.querySelector("[data-live-image]");
    if (!map) return;
    const url = new URL(map.getAttribute("src"), location.href);
    url.searchParams.set("updated", Date.now());
    const image = map.cloneNode();
    image.onload = () => {
      if (map.isConnected && !paused) map.replaceWith(image);
    };
    image.src = url.href;
  }

  async function update() {
    if (fetching || paused || complete || document.hidden) return;
    if (pendingForm) {
      schedule();
      return;
    }
    fetching = true;
    try {
      const response = await fetch(location.href, {cache: "no-store", signal: AbortSignal.timeout(12000)});
      if (!response.ok) throw new Error("Update failed");
      const reply = parser.parseFromString(await response.text(), "text/html");
      if (paused || pendingForm || document.hidden) return;
      const incoming = reply.querySelector("#main");
      if (!incoming) throw new Error("Page unavailable");
      let deferred = false;

      for (const region of regions) {
        const fresh = incoming.querySelector(`[data-live="${region.dataset.live}"]`);
        if (!fresh) continue;
        if (region.contains(document.activeElement)) {
          deferred = true;
          continue;
        }
        if (region.dataset.live === "map" && region.querySelector("[data-live-image]") && fresh.querySelector("[data-live-image]")) {
          refreshMap(region);
          continue;
        }
        const openDetails = new Set([...region.querySelectorAll("details[open] > summary")].map((summary) => summary.textContent));
        for (const summary of fresh.querySelectorAll("details > summary")) {
          if (openDetails.has(summary.textContent)) summary.parentElement.open = true;
        }
        if (region.innerHTML !== fresh.innerHTML) region.replaceChildren(...fresh.childNodes);
      }

      const state = main.querySelector("[data-search-state]")?.dataset.searchState ||
        main.querySelector("[data-live=job] .badge, [data-live=queue-status] .badge")?.textContent;
      if (!incoming.dataset.refresh && !deferred) {
        complete = true;
        message.textContent = state ? `Updates ended · ${state}` : "Updates ended";
        toggle.hidden = true;
      } else if (state !== updatedState || message.textContent === "Connection interrupted · retrying") {
        updatedState = state;
        message.textContent = state ? `Live updates · ${state}` : "Live updates";
      }
      delay = Number(incoming.dataset.refresh || delay / 1000) * 1000;
    } catch {
      if (!paused) message.textContent = "Connection interrupted · retrying";
    } finally {
      fetching = false;
      schedule();
    }
  }

  toggle.addEventListener("click", () => {
    paused = !paused;
    toggle.textContent = paused ? "Resume updates" : "Pause updates";
    message.textContent = paused ? "Updates paused" : "Live updates";
    updatedState = "";
    schedule(0);
  });
  document.addEventListener("visibilitychange", () => schedule(0));
  schedule();
}

function showComparisonChart() {
  const chart = main.querySelector("[data-chart]");
  if (!chart) return;
  const canvas = chart.querySelector("canvas");
  const context = canvas.getContext("2d");
  if (!context) return;
  const picker = chart.querySelector("select");
  const rows = [...main.querySelectorAll("[data-compare-rows] tbody tr")];
  const points = rows.map((row) => ({
    lap: row.cells[0].textContent,
    tenth: Number(row.cells[1].textContent),
    gap: Number.parseFloat(row.cells[2].textContent),
  }));
  chart.hidden = false;

  function draw() {
    const visible = points.filter((point) => picker.value === "all" || point.lap === picker.value);
    rows.forEach((row, i) => { row.hidden = picker.value !== "all" && points[i].lap !== picker.value; });
    const {width, height} = canvas.getBoundingClientRect();
    if (!width || !height || !visible.length) return;
    const scale = window.devicePixelRatio || 1;
    canvas.width = Math.round(width * scale);
    canvas.height = Math.round(height * scale);
    context.scale(scale, scale);
    const theme = getComputedStyle(canvas);
    const em = parseFloat(theme.fontSize);
    context.font = `${theme.fontSize} ${theme.fontFamily}`;
    context.textBaseline = "middle";
    const range = Math.max(0.1, ...visible.map(({gap}) => Number.isFinite(gap) ? Math.abs(gap) : 0));
    const ticks = [range, 0, -range].map((gap) => ({gap, label: `${gap > 0 ? "+" : ""}${gap.toFixed(2)} s`}));
    const left = Math.max(...ticks.map(({label}) => context.measureText(label).width)) + em * 1.15;
    const right = width - em * 1.25, top = em * 1.35, bottom = height - em * 1.85;
    if (right <= left || bottom <= top) return;
    const x = (index) => left + ((index + 1) * (right - left)) / visible.length;
    const y = (gap) => top + ((range - gap) * (bottom - top)) / (2 * range);

    context.fillStyle = theme.getPropertyValue("--muted-foreground").trim();
    context.textAlign = "right";
    for (const {gap, label} of ticks) {
      context.strokeStyle = theme.getPropertyValue(gap === 0 ? "--input" : "--border").trim();
      context.lineWidth = em * 0.075;
      context.beginPath();
      context.moveTo(left, y(gap));
      context.lineTo(right, y(gap));
      context.stroke();
      context.fillText(label, left - em * 0.45, y(gap));
    }

    context.textAlign = "center";
    visible.forEach((point, index) => {
      if (point.tenth === 10 && picker.value === "all") context.fillText(`Lap ${point.lap}`, x(index) - em * 0.5, height - em * 0.65);
      if (picker.value !== "all" && (point.tenth % 2 === 0 || point.tenth === 1)) {
        context.fillText(point.tenth, x(index), height - em * 0.65);
      }
    });
    context.beginPath();
    context.moveTo(left, y(0));
    let previousKnown = picker.value === "all";
    visible.forEach(({gap}, index) => {
      if (!Number.isFinite(gap)) {
        previousKnown = false;
        return;
      }
      if (previousKnown) context.lineTo(x(index), y(gap));
      else context.moveTo(x(index), y(gap));
      previousKnown = true;
    });
    context.strokeStyle = theme.getPropertyValue("--primary").trim();
    context.lineWidth = em * 0.175;
    context.lineJoin = "round";
    context.stroke();
  }

  picker.addEventListener("change", draw);
  new ResizeObserver(draw).observe(canvas);
  document.fonts.ready.then(draw);
}

function playSavedVideo(id) {
  const video = document.getElementById(id);
  if (!video) return;
  video.scrollIntoView({block: "center"});
  video.play();
}

document.addEventListener("click", (event) => {
  const button = event.target.closest("[data-play-video]");
  if (!button) return;
  playSavedVideo(button.dataset.playVideo);
});

const asked = new URLSearchParams(location.search).get("play");
if (asked === "with" || asked === "without") playSavedVideo(`video-${asked}`);

startLiveUpdates();
showComparisonChart();
