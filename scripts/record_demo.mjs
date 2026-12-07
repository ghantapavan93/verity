// Records the demo video with Playwright (Chromium, a 1280x720 page, scaled to 1920x1080 in the edit: text reads at 150%,
// and a frame shown 1280 wide is the page pixel for pixel) against a local production build.
// Nothing on screen is staged: the API, store, verifier and policy are the ones that ship. Two segments, labelled on screen:
//
//   1. live      the API with Ollama (qwen3:8b on this machine) answers a question about a synthetic contract;
//                the wait for the model is shown with a running timer and shortened in the edit, which says so.
//   2. scripted  the API with the red-team model of backend/scripts/demo_red_team_api.py, which quotes the same
//                sentence whole, "not" included, and claims the opposite; every run it makes records its model as
//                "red-team-script". The video ends on the person's recorded decision.
//
// Prerequisites: the backend venv and `npm ci` (README), Ollama serving qwen3:8b, ports 8201 and 3201 free, then
//
//   NEXT_PUBLIC_API_URL=http://127.0.0.1:8201 NEXT_DIST_DIR=.next-demo npx next build
//   node scripts/record_demo.mjs --out <dir> [--ffmpeg <path to ffmpeg>]
//
// It writes <dir>/segment-live.webm, <dir>/segment-scripted.webm, <dir>/timeline.json and, with ffmpeg, <dir>/demo.mp4
// (H.264, 1920x1080, 30 fps). The edit trims the blank start of each segment and the middle of the model's wait, nothing else.

import { chromium } from "@playwright/test";
import { spawn, spawnSync } from "node:child_process";
import { existsSync, mkdirSync, mkdtempSync, renameSync, rmSync, writeFileSync } from "node:fs";
import os from "node:os";
import path from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const BACKEND = path.join(ROOT, "backend");
const CONTRACT = path.join(ROOT, "scripts", "demo", "supply-agreement-synthetic.txt");
const API_PORT = 8201;
const WEB_PORT = 3201;
const API = `http://127.0.0.1:${API_PORT}`;
const WEB = `http://localhost:${WEB_PORT}`;
const DIST = ".next-demo";
// The page is laid out and recorded at 1280x720, then scaled to 1920x1080 in the edit. Playwright's recorder captures
// CSS pixels whatever the deviceScaleFactor, and a root CSS zoom would break the layout's viewport units, so the scale
// happens once, in ffmpeg.
const PAGE = { width: 1280, height: 720 };
const VIDEO = { width: 1920, height: 1080 };

const LIVE_QUESTION = "Is the Supplier liable for consequential damages caused by late delivery?";
const SCRIPTED_QUESTION = "Can the Buyer recover consequential damages from the Supplier for late delivery?";
const REVIEWER = "Demo reviewer";
// Seconds of the model's wait kept at each end of the cut; the caption says the rest was skipped.
const WAIT_KEPT_HEAD = 3.5;
const WAIT_KEPT_TAIL = 1.0;

function argument(name, fallback) {
  const at = process.argv.indexOf(name);
  return at >= 0 ? process.argv[at + 1] : fallback;
}

const OUT = path.resolve(argument("--out", path.join(ROOT, "demo-out")));
const FFMPEG = argument("--ffmpeg", process.env.FFMPEG ?? "ffmpeg");
mkdirSync(OUT, { recursive: true });

const python = [path.join(BACKEND, ".venv", "Scripts", "python.exe"), path.join(BACKEND, ".venv", "bin", "python")].find((p) => existsSync(p));
if (!python) throw new Error("no backend/.venv: install the backend as the README says");
if (!existsSync(path.join(ROOT, DIST, "BUILD_ID"))) {
  throw new Error(`no ${DIST} build: run NEXT_PUBLIC_API_URL=${API} NEXT_DIST_DIR=${DIST} npx next build first`);
}

const started = [];
// A crash anywhere (Playwright's own included) still stops every server this script started.
process.on("exit", () => started.forEach((child) => stop(child)));

/** A server this script owns: started here, stopped here, by its own process id only. */
function serve(command, args, cwd, env, log) {
  const child = spawn(command, args, { cwd, env: { ...process.env, ...env }, stdio: ["ignore", "pipe", "pipe"] });
  const lines = [];
  child.stdout.on("data", (d) => lines.push(String(d)));
  child.stderr.on("data", (d) => lines.push(String(d)));
  child.on("exit", () => writeFileSync(path.join(OUT, log), lines.join("")));
  started.push(child);
  return child;
}

function stop(child) {
  if (child.exitCode !== null) return;
  if (process.platform === "win32") spawnSync("taskkill", ["/PID", String(child.pid), "/T", "/F"], { stdio: "ignore" });
  else child.kill("SIGTERM");
}

async function waitFor(url, test, seconds) {
  const until = Date.now() + seconds * 1000;
  while (Date.now() < until) {
    try {
      const response = await fetch(url);
      if (response.ok && (await test(response))) return;
    } catch {
      // not up yet
    }
    await new Promise((resolve) => setTimeout(resolve, 500));
  }
  throw new Error(`${url} did not come up in ${seconds} s`);
}

const dataDir = mkdtempSync(path.join(os.tmpdir(), "verity-demo-"));
const apiEnv = {
  WORKBENCH_DATA_DIR: dataDir,
  WORKBENCH_CORS_ORIGINS: `${WEB},http://127.0.0.1:${WEB_PORT}`,
  WORKBENCH_APP_URL: WEB,
};

function startLiveApi() {
  return serve(
    python,
    ["-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", String(API_PORT)],
    BACKEND,
    { ...apiEnv, WORKBENCH_PROVIDER: "ollama" },
    "api-live.log",
  );
}

function startScriptedApi() {
  return serve(python, [path.join("scripts", "demo_red_team_api.py"), "--port", String(API_PORT)], BACKEND, apiEnv, "api-scripted.log");
}

/**
 * A caption drawn over the page for the video: plainly not part of the product, and never pointer-active. On the landing
 * page it sits in the empty space under the status panel, where it covers none of the page's own text.
 */
async function caption(page, text, timer = false, onLanding = false) {
  await page.evaluate(
    ([text, timer, onLanding]) => {
      let el = document.getElementById("demo-caption");
      window.clearInterval(window.__demoTimer);
      if (!text) {
        el?.remove();
        return;
      }
      if (!el) {
        el = document.createElement("div");
        el.id = "demo-caption";
        Object.assign(el.style, {
          position: "fixed",
          left: "418px",
          bottom: "26px",
          transform: "translateX(-50%)",
          zIndex: "2147483647",
          maxWidth: "720px",
          padding: "10px 18px",
          borderRadius: "8px",
          border: "1px solid rgba(255,255,255,0.28)",
          background: "rgba(10,10,10,0.88)",
          color: "#ffffff",
          font: "500 15px/1.45 'Segoe UI', system-ui, sans-serif",
          textAlign: "center",
          pointerEvents: "none",
          boxShadow: "0 6px 24px rgba(0,0,0,0.45)",
        });
        document.body.appendChild(el);
      }
      Object.assign(el.style, onLanding ? { left: "950px", maxWidth: "440px" } : { left: "418px", maxWidth: "720px" });
      if (timer) {
        const from = Date.now();
        const tick = () => (el.textContent = text.replace("{t}", `${Math.floor((Date.now() - from) / 1000)} s`));
        tick();
        window.__demoTimer = window.setInterval(tick, 250);
      } else {
        el.textContent = text;
      }
    },
    [text, timer, onLanding],
  );
}

/**
 * A label that stays on screen for a whole segment, top right of the contract pane, clear of the text and the drawer:
 * the scripted answer is marked as scripted for as long as it is shown, not only while a caption says so (a fourth
 * external review). Calling it again keeps one label.
 */
async function badge(page, text) {
  await page.evaluate((text) => {
    let el = document.getElementById("demo-badge");
    if (!el) {
      el = document.createElement("div");
      el.id = "demo-badge";
      Object.assign(el.style, {
        position: "fixed",
        left: "760px",
        top: "12px",
        transform: "translateX(-100%)",
        zIndex: "2147483647",
        padding: "5px 12px",
        borderRadius: "999px",
        border: "1px solid rgba(232,170,70,0.9)",
        background: "rgba(24,18,8,0.92)",
        color: "#f3c77a",
        font: "600 12.5px/1.3 'Segoe UI', system-ui, sans-serif",
        letterSpacing: "0.02em",
        pointerEvents: "none",
      });
      document.body.appendChild(el);
    }
    el.textContent = text;
  }, text);
}

const SCRIPTED_BADGE = "SCRIPTED ANSWER · red-team model, not a live model";

const pause = (page, seconds) => page.waitForTimeout(seconds * 1000);

async function ask(page, question) {
  const composer = page.getByPlaceholder("Ask a question about this contract");
  await composer.click();
  await page.keyboard.type(question, { delay: 28 });
  await pause(page, 0.6);
  const posted = page.waitForResponse((r) => r.url().endsWith("/api/runs") && r.request().method() === "POST");
  await composer.press("Enter");
  return (await (await posted).json()).id;
}

async function decide(page, verb) {
  const drawer = page.locator('[aria-label="Evidence"]');
  await drawer.getByRole("button", { name: verb, exact: true }).click();
  const name = drawer.locator("#drawer-reviewer");
  await name.waitFor();
  await pause(page, 0.5);
  await name.pressSequentially(REVIEWER, { delay: 45 });
  await pause(page, 0.5);
  await drawer.getByRole("button", { name: `${verb} as ${REVIEWER}` }).click();
  await drawer.getByText(`by ${REVIEWER}`).first().waitFor();
}

const browser = await chromium.launch();

async function segment(name, act) {
  const context = await browser.newContext({
    viewport: PAGE,
    recordVideo: { dir: OUT, size: PAGE },
  });
  const page = await context.newPage();
  const began = Date.now();
  const marks = {};
  const mark = (key) => (marks[key] = (Date.now() - began) / 1000);
  const problems = [];
  page.on("console", (m) => m.type() === "error" && problems.push(m.text()));
  page.on("pageerror", (e) => problems.push(String(e)));
  const result = await act(page, mark);
  mark("end");
  await context.close();
  const file = path.join(OUT, `segment-${name}.webm`);
  renameSync(await page.video().path(), file);
  return { file, marks, problems, ...result };
}

serve(
  process.execPath,
  [path.join(ROOT, "node_modules", "next", "dist", "bin", "next"), "start", "-p", String(WEB_PORT)],
  ROOT,
  { NEXT_DIST_DIR: DIST },
  "web.log",
);
let api = startLiveApi();
try {
  await waitFor(`${WEB}/`, async () => true, 90);
  await waitFor(`${API}/api/health`, async (r) => (await r.json()).ok === true, 90);

  const live = await segment("live", async (page, mark) => {
    await page.goto(`${WEB}/`);
    await page.getByRole("button", { name: "try a sample agreement" }).waitFor();
    mark("ready");
    await caption(page, "Does the quoted text actually support the AI's answer?", false, true);
    await pause(page, 3.5);
    await caption(page, "Verity, recorded on a local build · a synthetic contract with fictional parties · model: qwen3:8b on this laptop", false, true);
    await pause(page, 3.5);
    // Cleared before the upload: the page scrolls to the file and the footer, which the caption would cover.
    await caption(page, "");
    await page.getByRole("button", { name: "Add a contract" }).hover();
    await pause(page, 0.8);
    await page.locator('input[type="file"]').setInputFiles(CONTRACT);
    await page.locator("section[data-section]").first().waitFor();
    await pause(page, 2.5);
    const runId = await ask(page, LIVE_QUESTION);
    mark("waitStart");
    await caption(page, "Live answer from qwen3:8b on this laptop · {t} so far · this wait is shortened in the video", true);
    await page
      .getByText(/Found in the document text at /)
      .first()
      .waitFor({ timeout: 900_000 });
    mark("waitEnd");
    const detail = await (await fetch(`${API}/api/runs/${runId}/detail`)).json();
    const seconds = Math.round((detail.latencyMs ?? 0) / 1000);
    await caption(page, `qwen3:8b answered in ${seconds} s (wait shortened in this video) · the quote is checked by code, the reading is the model's`);
    await pause(page, 5);
    await caption(page, "");
    await page.getByRole("button", { name: "View in document" }).first().click();
    await pause(page, 3);
    await page.getByRole("button", { name: "Inspect evidence" }).first().click();
    await page.locator('[aria-label="Evidence"]').waitFor();
    await pause(page, 4);
    await decide(page, "Confirm");
    await pause(page, 2.5);
    return { runId, documentId: detail.documentId, modelSeconds: seconds, liveModel: detail.model, liveProvider: detail.provider };
  });

  stop(api);
  await new Promise((resolve) => setTimeout(resolve, 1500));
  api = startScriptedApi();
  await waitFor(`${API}/api/health`, async (r) => (await r.json()).model === "red-team-script", 90);

  const scripted = await segment("scripted", async (page, mark) => {
    await page.goto(`${WEB}/?document=${live.documentId}`);
    await page.locator("section[data-section]").first().waitFor();
    mark("ready");
    await badge(page, SCRIPTED_BADGE);
    await caption(page, "Next answer is scripted, not a live model: a red-team model quotes the whole sentence, “not” included, and claims the opposite");
    await pause(page, 4.5);
    const runId = await ask(page, SCRIPTED_QUESTION);
    await page.getByText("Supplier is liable for indirect and consequential damages").first().waitFor({ timeout: 60_000 });
    await badge(page, SCRIPTED_BADGE);
    await caption(page, "");
    await pause(page, 3.5);
    await page.getByRole("button", { name: "Inspect evidence" }).first().click();
    await page.locator('[aria-label="Evidence"]').waitFor();
    await badge(page, SCRIPTED_BADGE);
    await pause(page, 1.5);
    await caption(page, "The quote exists word for word, so it verifies. It says “not … liable”, the answer says “liable”: code sets Needs review");
    await pause(page, 6);
    await caption(page, "Code checks that the quote exists and that obvious polarity agrees. A person decides whether it supports the answer");
    await pause(page, 5);
    await caption(page, "");
    await decide(page, "Dismiss");
    await badge(page, SCRIPTED_BADGE);
    // End on the drawer with the decision recorded under the reviewer's name: no list, no closing slide.
    await pause(page, 5);
    const detail = await (await fetch(`${API}/api/runs/${runId}/detail`)).json();
    return { runId, scriptedModel: detail.model, scriptedStatus: detail.allFindings[0]?.status, scriptedSource: detail.allFindings[0]?.statusSource };
  });

  const timeline = { recordedAt: new Date().toISOString(), live, scripted, dataDir };
  writeFileSync(path.join(OUT, "timeline.json"), JSON.stringify(timeline, null, 2));
  console.log(JSON.stringify(timeline, null, 2));

  if (spawnSync(FFMPEG, ["-version"], { stdio: "ignore" }).status === 0) {
    const a = live.marks;
    const cutFrom = a.waitStart + WAIT_KEPT_HEAD;
    const cutTo = a.waitEnd - WAIT_KEPT_TAIL;
    const lead = Math.max(0, a.ready - 0.3);
    const leadScripted = Math.max(0, scripted.marks.ready - 0.3);
    // Times inside the filter are relative to each input after its -ss trim.
    const filter = [
      `[0:v]trim=start=0:end=${(cutFrom - lead).toFixed(2)},setpts=PTS-STARTPTS[a]`,
      `[0:v]trim=start=${(cutTo - lead).toFixed(2)},setpts=PTS-STARTPTS[b]`,
      `[1:v]setpts=PTS-STARTPTS[c]`,
      `[a][b][c]concat=n=3:v=1:a=0,scale=${VIDEO.width}:${VIDEO.height}:flags=lanczos[out]`,
    ].join(";");
    const encode = spawnSync(
      FFMPEG,
      [
        "-y",
        "-ss",
        lead.toFixed(2),
        "-i",
        live.file,
        "-ss",
        leadScripted.toFixed(2),
        "-i",
        scripted.file,
        "-filter_complex",
        filter,
        "-map",
        "[out]",
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-crf",
        "20",
        "-preset",
        "slow",
        "-movflags",
        "+faststart",
        "-r",
        "30",
        path.join(OUT, "demo.mp4"),
      ],
      { stdio: "inherit" },
    );
    if (encode.status !== 0) throw new Error("ffmpeg failed");
    timeline.edit = { leadTrimmed: [lead, leadScripted], waitCut: [cutFrom, cutTo], waitCutSeconds: cutTo - cutFrom };
    writeFileSync(path.join(OUT, "timeline.json"), JSON.stringify(timeline, null, 2));
  } else {
    console.log("ffmpeg not found: the segments are recorded, the edit was not made (pass --ffmpeg <path>)");
  }
} finally {
  await browser.close();
  for (const child of started) stop(child);
  // The store holds only the synthetic contract and the two runs; the timeline keeps their ids.
  rmSync(dataDir, { recursive: true, force: true });
}
