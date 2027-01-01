import { loadWasm, SileroVAD, Speaker, startMicrophone } from "../../sdk/index.js";
import { createBooth } from "./booth.mjs";

const $ = selector => document.querySelector(selector);
const log = $("#log"), input = $("input"), status = $("#status"), mic = $("#mic");
const alert = $("[role=alert]");
const prompts = {
  title: ["Type a show title", "Side Streets", "The Night Shift"],
  intro: ["Type an intro or record one", "Today we explore a hidden river."],
  review: ["Keep or retry?", "Keep", "Retry"],
  done: ["Session complete"]
};
let runtime, agent, node, take, recording, speaker, busy;

function message(text, mine = false) {
  const bubble = document.createElement("p");
  bubble.textContent = text;
  if (mine) bubble.className = "mine";
  log.append(bubble);
  log.scrollTop = log.scrollHeight;
}

function render() {
  const locked = busy || recording || node === "done";
  for (const item of document.querySelectorAll("li")) {
    if (item.id === node) item.setAttribute("aria-current", "step");
    else item.removeAttribute("aria-current");
  }
  const [placeholder, ...choices] = prompts[node];
  input.placeholder = placeholder;
  input.disabled = $("#send").disabled = Boolean(locked);
  $("#reset").disabled = Boolean(busy);
  $("#choices").replaceChildren();
  if (!locked) {
    for (const text of choices) {
      const button = document.createElement("button");
      button.textContent = text;
      button.onclick = () => turn(text);
      $("#choices").append(button);
    }
  }
  mic.disabled = node !== "intro" || busy;
  mic.textContent = recording ? "Cancel" : "Record intro";
  $("#play").disabled = busy || !take;
  status.classList.toggle("live", Boolean(recording));
  status.textContent = recording ? "Opening mic" : take ? "Voice take" : "Standby";
}

async function turn(value) {
  busy = true;
  alert.textContent = "";
  render();
  try {
    const result = await agent.turn(value);
    if (typeof value === "string") {
      message(value, true);
    } else {
      take = value;
      message(`Voice take · ${(value.pcm.length / value.rate).toFixed(1)} seconds`, true);
    }
    message(result.reply);
    node = result.node;
    if (node === "intro") clearTake();
    input.value = "";
  } catch (error) {
    alert.textContent = error.message;
  } finally {
    busy = false;
    render();
  }
}

$("form").onsubmit = event => {
  event.preventDefault();
  if (input.value.trim()) turn(input.value.trim());
};

const levels = Array(56).fill(0);
function meter() {
  const ctx = $("canvas").getContext("2d");
  ctx.clearRect(0, 0, 560, 144);
  ctx.fillStyle = "#ff916e";
  levels.forEach((peak, i) => {
    const height = Math.max(4, Math.min(144, peak / 100));
    ctx.fillRect(i * 10, 72 - height / 2, 6, height);
  });
}

function clearTake() {
  speaker?.interrupt();
  take = null;
  levels.fill(0);
  meter();
  $("#time").textContent = "00:00";
}

function stopRecording() {
  if (!recording) return;
  clearTimeout(recording.timer);
  recording.controller.abort(); // startMicrophone stops the audio tracks.
  recording.vad.close();
  recording = null;
  clearTake();
  render();
}

mic.onclick = async () => {
  if (recording) return stopRecording();
  alert.textContent = "";
  const controller = new AbortController();
  const { signal } = controller;
  const onError = error => {
    if (signal.aborted) return;
    stopRecording();
    alert.textContent = `${error.message} You can still type an intro.`;
  };
  try {
    const vad = new SileroVAD(runtime, {
      silenceMs: 800,
      onStart() { status.textContent = "Speaking"; }
    });
    recording = { vad, controller };
    render();
    let frames = 0;
    await startMicrophone(frame => {
      if (signal.aborted) return;
      levels.shift();
      levels.push(Math.max(...frame.pcm));
      meter();
      $("#time").textContent = "00:" + String(Math.floor(++frames / 50)).padStart(2, "0");
      const clip = vad.push(frame);
      if (!clip) return;
      stopRecording();
      $("#time").textContent = "00:" + String(Math.round(clip.pcm.length / clip.rate)).padStart(2, "0");
      return turn(clip);
    }, { signal, onError });
    if (signal.aborted) return;
    status.textContent = "Listening";
    recording.timer = setTimeout(() => onError(new Error("No complete phrase in 20 seconds.")), 20000);
  } catch (error) {
    onError(error);
  }
};

$("#play").onclick = async () => {
  $("#play").disabled = true;
  try {
    speaker ??= new Speaker();
    await speaker.play(take);
  } catch (error) {
    if (error.name !== "AbortError") alert.textContent = error.message;
  } finally {
    $("#play").disabled = !take;
  }
};

function restart() {
  stopRecording();
  clearTake();
  agent?.close();
  agent = createBooth(runtime);
  node = "title";
  input.value = alert.textContent = log.textContent = "";
  message("Let's record a podcast intro. What's your show called?");
  render();
}

$("#reset").onclick = restart;
window.addEventListener("pagehide", () => {
  stopRecording();
  speaker?.close();
  speaker = null;
  agent?.close();
});
window.addEventListener("pageshow", event => {
  if (event.persisted && runtime) restart();
});

try {
  runtime = await loadWasm("../../wasm/bloodstream.wasm");
  restart();
} catch (error) {
  status.textContent = "Unavailable";
  alert.textContent = `${error.message} Run sh wasm/build.sh from the repository root and reload.`;
}
