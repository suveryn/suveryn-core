#!/usr/bin/env node
/**
 * Photographs every screen preview and setup screen (src/preview/, the README's "Screen previews") and
 * compares each with its baseline in src/preview/baseline/, so a screen that drifts from its design board
 * is seen in the pull request that moves it (the handbook's decision of 6 November 2026).
 *
 *   npm run previews:check     every preview against its baseline, the focus rings of FOCUS, the tooltip of TOOLTIP and the rows' of ROW_TOOLTIPS (below); exits 1 and
 *                              writes .previews/ on a difference
 *   npm run previews:update    takes new baselines (after a change to a screen that its board agrees with)
 *   node scripts/previews-shoot.mjs --only g01-start,b08-settings     a few
 *
 * Needs Playwright's Chromium (npx playwright install chromium). Starts vite itself on a free port. The
 * clock is fixed at 8 November 2026, 11:30 in Brussels, so dates and "vandaag" never change between runs; a step's
 * own timers still run. A difference is a pixel that differs clearly (pixelmatch, threshold 0.1) and more
 * of them than --tolerance (default 0.05 % of the image): anti-aliasing may differ a little between
 * Chromium builds, a moved button never.
 */
import { spawn } from "node:child_process";
import { existsSync, mkdirSync, readdirSync, readFileSync, rmSync, writeFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { fileURLToPath } from "node:url";
import { chromium } from "playwright";
import pixelmatch from "pixelmatch";
import { PNG } from "pngjs";

const ROOT = join(dirname(fileURLToPath(import.meta.url)), "..");
const BASELINE = join(ROOT, "src", "preview", "baseline");
const OUT = join(ROOT, ".previews");
const FIXED_TIME = new Date("2026-11-08T11:30:00+01:00");
const args = process.argv.slice(2);
const update = args.includes("--update");
const flag = (name) => (args.includes(name) ? args[args.indexOf(name) + 1] : undefined);
const only = (flag("--only") ?? "").split(",").filter(Boolean);
const tolerance = Number(flag("--tolerance") ?? 0.05) / 100;

/** Starts vite on a free port and resolves with its origin. */
function startVite() {
  return new Promise((resolve, reject) => {
    // NO_COLOR: on GitHub (CI set) vite colours its lines, and the escape codes would hide the address.
    // vite itself, not through npx: killing npx would leave vite running and the script waiting on its pipes.
    const vite = spawn(process.execPath, [join(ROOT, "node_modules/vite/bin/vite.js"), "--port", "0", "--strictPort"], {
      cwd: ROOT, stdio: ["ignore", "pipe", "pipe"], env: { ...process.env, NO_COLOR: "1", FORCE_COLOR: "0" },
    });
    let out = "";
    vite.stdout.on("data", (d) => {
      out += d.toString().replace(/\x1b\[[0-9;]*m/g, "");
      const m = out.match(/Local:\s+(http:\/\/[^\s/]+)/);
      if (m) resolve({ origin: m[1].replace("localhost", "127.0.0.1"), stop: () => vite.kill() });
    });
    vite.stderr.on("data", (d) => { out += d.toString(); });
    vite.on("exit", (code) => reject(new Error(`vite stopped (${code}):\n${out}`)));
    setTimeout(() => reject(new Error(`vite didn't start:\n${out}`)), 30_000);
  });
}

async function shoot(page, origin, s) {
  const width = s.width, height = width <= 480 ? 844 : 900;
  await page.setViewportSize({ width, height });
  await page.clock.setFixedTime(FIXED_TIME);
  await page.goto(`${origin}/${s.url}`);
  await page.mouse.click(width - 4, height - 4);  // a person's first click: keyboard focus rings stay off
  await page.waitForSelector("html[data-preview-ready]", { timeout: 30_000 });
  await page.waitForTimeout(300);
  const png = await page.screenshot({ animations: "disabled", caret: "hide" });
  // no button or link shows its tooltip through the browser's title, which the keyboard never sees (suveryn-tracker#308)
  const titled = await page.evaluate(() => [...document.querySelectorAll("button[title], a[title], [role=button][title]")].map((b) => String(b.className)));
  return { png, titled };
}

/** One focus ring, in its place (suveryn-tracker#305; docs/design/chat-ui.md, one focus look): in each of these
 *  previews the field is given the focus and Tab then moves it on. A field with a `frame` (the text box inside the
 *  search field or the composer) rings on that frame, never on itself; and at every stop, the focused control and a
 *  frame around it never both ring. A ring is a change in box-shadow or outline from the look before anything had
 *  the focus, so an elevation shadow never counts. */
const FOCUS = [
  { id: "b03-users", field: ".users-search input", frame: ".ui-search", tabs: 2 },  // the kit's search field
  { id: "g01-start", field: ".composer textarea", frame: ".composer", tabs: 4 },     // the composer, then its buttons
  { id: "g14-new-case", field: ".ui-input", tabs: 2 },                               // a kit text field
];

async function doubleRings(page, origin, s, c) {
  await page.setViewportSize({ width: s.width, height: 900 });
  await page.clock.setFixedTime(FIXED_TIME);
  await page.goto(`${origin}/${s.url}`);
  await page.mouse.click(s.width - 4, 896);  // as shoot(): a person's first click
  await page.waitForSelector("html[data-preview-ready]", { timeout: 30_000 });
  const ring = (frame) => page.evaluate((frame) => {
    const look = (el) => { const cs = getComputedStyle(el); return `${cs.boxShadow}|${cs.outlineStyle}|${cs.outlineColor}`; };
    window.__before ??= new Map([...document.querySelectorAll("body *")].map((el) => [el, look(el)]));
    const at = document.activeElement;
    if (!at || at === document.body) return null;
    const changed = (el) => window.__before.has(el) && window.__before.get(el) !== look(el);
    if (frame) return !changed(at) && changed(at.closest(frame)) ? null : `${at.className || at.tagName} rings instead of ${frame}`;
    const frames = [];
    for (let up = at.parentElement; up && up !== document.body; up = up.parentElement) if (changed(up)) frames.push(up.className || up.tagName);
    return changed(at) && frames.length ? `${at.className || at.tagName} inside ${frames[0]}` : null;
  }, frame);
  await ring();  // the look before anything has the focus
  const found = [];
  await page.locator(c.field).first().focus();
  for (let i = 0; i <= c.tabs; i++) {
    await page.waitForTimeout(150);
    const r = await ring(i === 0 ? c.frame : undefined);
    if (r) found.push(r);
    await page.keyboard.press("Tab");
  }
  return found;
}

/** A button's tooltip (suveryn-tracker#308; docs/design/chat-ui.md §1, "Tooltips"): in this preview, Tab moves to
 *  the first icon-only button, which must then show a tooltip saying its own name; Escape closes it and still
 *  reaches the screen; on hover it stays while the pointer is on it, and never takes a click. In every preview (shoot), no button or link
 *  carries the browser's `title`, which the keyboard never sees. */
const TOOLTIP = "g01-start";

/** A thing is said once on a screen (docs/design/chat-ui.md §1; suveryn-tracker#311): the texts that repeated what
 *  the chip, the button or the line beside them says, each on the preview that showed it. A line this short moves
 *  fewer pixels than the tolerance, so the screenshot alone wouldn't see it come back. `absent`: not in the page's
 *  text or a field's placeholder; `empty`: an element that holds no text. */
const SAID_ONCE = [
  { id: "g13-upload", absent: ["Antwoorden komen uit zijn documenten"] },                      // the question box says it
  { id: "g17-ask-about", absent: ["Kies er één bij"] },                                         // the Ask about chip says it
  { id: "g18-ask-about-conversation", absent: ["Op basis van", "Antwoorden gebruiken alleen", "Antwoorden komen alleen uit"] },  // the line under the question, the chip
  { id: "g80-settings-type", absent: ["Het type bepaalt welke playbooks"] },                   // the notice of what Save will do
  { id: "82-settings-french", absent: ["De taal waarin de samenvattingen"] },
  { id: "b83-references-not-found", absent: ["Geen van", "Een oudere staat"] },                // the table, the foot
  { id: "b07-usage", absent: ["ongeveer €"] },                                                  // the tile gives the amount
  { id: "g12-first-use", absent: ["Persoonlijk, buiten een dossier"] },                        // the line under the question box
  { id: "p04-paused", absent: ["Gepauzeerd: hervat"] },                                         // the chip says paused
  { id: "d01-choice", absent: ["Keep or delete"] },                                             // the title and the buttons
  { id: "p04-failed", absent: ["Probeer het"] },                                                // the Try again link (suveryn-tracker#312)
  { id: "b07-usage-unavailable", absent: ["Probeer het"] },
  { id: "81-failed", absent: ["Probeer het", "Stel uw vraag opnieuw"] },                        // Regenerate
  { id: "setup-0", absent: ["maakt u een beheerdersaccount aan", "bereiken tot"] },              // the list of steps, the notice's title (suveryn-tracker#316)
  { id: "setup-1", absent: ["zijn tijdens de installatie ingesteld", "Hoe ver deze appliance"] }, // the two headings
  { id: "setup-4", absent: ["Scan met de camera"] },                                            // the first step under the code
  { id: "setup-5", absent: ["Tot dan wordt er niets"] },                                        // the notice once Later is chosen
  { id: "g06-conversations", empty: ".overview-foot > span:first-child" },                     // the head gives the number
  { id: "g07-cases", empty: ".overview-foot > span:first-child" },
  { id: "g08-documents", empty: ".overview-foot > span:first-child" },
];

async function tooltipFaults(page, origin, s) {
  await page.setViewportSize({ width: s.width, height: 900 });
  await page.clock.setFixedTime(FIXED_TIME);
  await page.goto(`${origin}/${s.url}`);
  await page.mouse.click(s.width - 4, 896);  // as shoot(): a person's first click
  await page.waitForSelector("html[data-preview-ready]", { timeout: 30_000 });
  const found = [];
  let reached = false;
  for (let i = 0; i < 40 && !reached; i++) {
    await page.keyboard.press("Tab");
    await page.waitForTimeout(80);
    reached = await page.evaluate(() => !!document.activeElement?.classList.contains("ui-icon-button"));
  }
  if (!reached) return [...found, "no icon-only button reached with Tab"];
  await page.waitForTimeout(300);
  const shown = await page.evaluate(() => {
    const at = document.activeElement, tip = document.querySelector("[role=tooltip]");
    return { name: at.getAttribute("aria-label"), tip: tip?.textContent ?? null, tied: !!tip && at.getAttribute("aria-describedby") === tip.id };
  });
  if (shown.tip === null) found.push(`no tooltip on the focused icon button "${shown.name}"`);
  else if (shown.tip !== shown.name) found.push(`the tooltip says "${shown.tip}", the button is named "${shown.name}"`);
  else if (!shown.tied) found.push("the tooltip isn't tied to its button (aria-describedby)");
  // Escape closes it, and the screen still gets the key (it stops an answer, closes a dialog)
  await page.evaluate(() => { window.__escapes = 0; window.addEventListener("keydown", (e) => { if (e.key === "Escape") window.__escapes++; }); });
  await page.keyboard.press("Escape");
  await page.waitForTimeout(200);
  if (await page.evaluate(() => !!document.querySelector("[role=tooltip]"))) found.push("Escape doesn't close the tooltip");
  if (await page.evaluate(() => window.__escapes) !== 1) found.push("the tooltip kept Escape from the screen");
  // it stays while the pointer is on it (WCAG 2.2, 1.4.13)
  const button = page.locator(".ui-icon-button").first();
  await page.mouse.move(2, 2);
  await button.hover();
  const tip = page.locator("[role=tooltip]");
  try { await tip.waitFor({ timeout: 3000 }); } catch { return [...found, "no tooltip on hover"]; }
  const box = await tip.boundingBox();
  await page.mouse.move(box.x + box.width / 2, box.y + box.height / 2, { steps: 4 });
  await page.waitForTimeout(900);
  if (!(await tip.count())) found.push("the tooltip goes away when the pointer moves onto it");
  // and it never takes a click: what it covers is still pressed, and the press closes it
  const covered = await page.evaluate(({ x, y }) => {
    const tip = document.querySelector("[role=tooltip]");
    const below = document.elementsFromPoint(x, y).find((el) => !tip?.contains(el)) ?? document.body;
    window.__pressed = 0;
    below.addEventListener("pointerdown", () => { window.__pressed++; });
    return document.elementFromPoint(x, y) === below;
  }, { x: box.x + box.width / 2, y: box.y + box.height / 2 });
  await page.mouse.down();
  await page.mouse.up();
  await page.waitForTimeout(200);
  if (!covered || await page.evaluate(() => window.__pressed) !== 1) found.push("the tooltip takes the click meant for what it covers");
  if (await tip.count()) found.push("a press doesn't close the tooltip");
  return found;
}

/** A row in the column, a conversation in Recent, one under a case and a case, shows its title as a tooltip only
 *  while the title is cut off, by hover and by keyboard focus (suveryn-tracker#332): a title that fits is on the
 *  screen already, and its tooltip would cover the row above. On a preview with a pinned case. */
const ROW_TOOLTIPS = "g02-case-conversation";
const ROWS = [
  { name: "a conversation in Recent", row: ".side-recent", text: ".side-text" },
  { name: "a conversation under a case", row: ".side-sub", text: ".side-text" },
  { name: "a case", row: ".side-case .ui-expander-label", text: ".ui-expander-text" },
];

async function rowTooltipFaults(page, origin, s) {
  await page.setViewportSize({ width: s.width, height: 900 });
  await page.clock.setFixedTime(FIXED_TIME);
  const found = [];
  const fresh = async () => {
    await page.goto(`${origin}/${s.url}`);
    await page.mouse.click(s.width - 4, 896);
    await page.waitForSelector("html[data-preview-ready]", { timeout: 30_000 });
    await page.mouse.move(s.width - 4, 896);
  };
  const tip = page.locator("[role=tooltip]");
  const shows = async (how, row) => {
    if (how === "hover") await row.hover();
    else {  // a keyboard's focus: Tab until the row has it
      await row.evaluate((el) => el.setAttribute("data-tab-to", ""));
      for (let i = 0; i < 80 && !(await page.evaluate(() => document.activeElement?.hasAttribute("data-tab-to"))); i++) await page.keyboard.press("Tab");
      if (!(await page.evaluate(() => document.activeElement?.hasAttribute("data-tab-to")))) { found.push("Tab never reached a row"); return null; }
    }
    try { await tip.waitFor({ timeout: 2000 }); return true; } catch { return false; }
  };
  for (const r of ROWS) {
    for (const how of ["hover", "focus"]) {
      await fresh();
      const cut = await page.locator(`${r.row} ${r.text}`).evaluateAll((els) =>
        els.map((el) => el.scrollWidth > el.clientWidth || el.scrollHeight > el.clientHeight));
      if (!cut.length) { found.push(`no ${r.name} on this preview`); break; }
      let fits = cut.indexOf(false);
      if (fits < 0) { fits = 0; await page.locator(r.row).nth(0).locator(r.text).evaluate((el) => { el.textContent = "Kort"; }); }  // none fits here: one that does
      if (await shows(how, page.locator(r.row).nth(fits))) found.push(`${r.name} whose title fits shows a tooltip on ${how}`);
      await fresh();
      let off = cut.indexOf(true);
      if (off < 0) { off = 0; await page.locator(r.row).nth(0).locator(r.text).evaluate((el) => { el.style.maxWidth = "24px"; }); }
      if (!(await shows(how, page.locator(r.row).nth(off)))) found.push(`${r.name} whose title is cut off shows no tooltip on ${how}`);
    }
  }
  return found;
}

/** Pixels that differ between two PNG buffers, and the diff image; null when sizes differ. */
function compare(a, b) {
  const pa = PNG.sync.read(a), pb = PNG.sync.read(b);
  if (pa.width !== pb.width || pa.height !== pb.height) return { differing: Infinity, total: pa.width * pa.height, diff: null };
  const diff = new PNG({ width: pa.width, height: pa.height });
  const differing = pixelmatch(pa.data, pb.data, diff.data, pa.width, pa.height, { threshold: 0.1 });
  return { differing, total: pa.width * pa.height, diff: PNG.sync.write(diff) };
}

const { origin, stop } = await startVite();
const browser = await chromium.launch();
try {
  // the office's clock and language, wherever the script runs (a CI runner is in UTC)
  const settings = { timezoneId: "Europe/Brussels", locale: "nl-BE" };
  const index = await browser.newPage(settings);
  await index.goto(`${origin}/preview.html`);
  await index.waitForSelector("html[data-shots]");
  const every = JSON.parse(await index.getAttribute("html", "data-shots"));
  const shots = every.filter((s) => !only.length || only.includes(s.id));
  await index.close();
  mkdirSync(BASELINE, { recursive: true });
  rmSync(OUT, { recursive: true, force: true });
  const changed = [], missing = [], same = [], withTitle = [];
  for (const s of shots) {
    // Each screen in a browser of its own: what one preview stores (a collapsed sidebar, say) must not
    // reach the next, whose steps would then find nothing to click.
    const context = await browser.newContext(settings);
    const { png, titled } = await shoot(await context.newPage(), origin, s);
    await context.close();
    for (const t of titled) withTitle.push([s.id, t]);
    const file = join(BASELINE, `${s.id}.png`);
    if (update) { writeFileSync(file, png); same.push(s.id); continue; }
    if (!existsSync(file)) { missing.push(s.id); mkdirSync(OUT, { recursive: true }); writeFileSync(join(OUT, `${s.id}.png`), png); continue; }
    const { differing, total, diff } = compare(readFileSync(file), png);
    if (differing / total <= tolerance) { same.push(s.id); continue; }
    changed.push([s.id, differing, total]);
    mkdirSync(join(OUT, "diff"), { recursive: true });
    writeFileSync(join(OUT, `${s.id}.png`), png);
    if (diff) writeFileSync(join(OUT, "diff", `${s.id}.png`), diff);
  }
  if (update) {
    const stale = readdirSync(BASELINE).filter((f) => f.endsWith(".png") && !shots.some((s) => `${s.id}.png` === f) && !only.length);
    for (const f of stale) rmSync(join(BASELINE, f));
    console.log(`${same.length} baselines written to src/preview/baseline/${stale.length ? `, ${stale.length} stale ones removed` : ""}`);
  } else {
    console.log(`${same.length} unchanged`);
    for (const [id, d, t] of changed) console.log(`changed  ${id}: ${d === Infinity ? "another size" : `${((d / t) * 100).toFixed(2)} % of the pixels`} (.previews/${id}.png, .previews/diff/${id}.png)`);
    for (const id of missing) console.log(`missing  ${id}: no baseline (.previews/${id}.png); npm run previews:update takes it`);
    for (const [id, t] of withTitle) console.log(`tooltip  ${id}: a button or link has a title attribute: ${t}`);
    if (withTitle.length) process.exitCode = 1;
    const doubled = [];
    for (const c of FOCUS.filter((c) => !only.length || only.includes(c.id))) {
      const context = await browser.newContext(settings);
      for (const r of await doubleRings(await context.newPage(), origin, every.find((s) => s.id === c.id), c)) doubled.push([c.id, r]);
      await context.close();
    }
    for (const [id, r] of doubled) console.log(`focus ring  ${id}: ${r}`);
    if (doubled.length) process.exitCode = 1;
    // who can see a conversation is said in its sidebar row, for a screen reader, never only in a tooltip (suveryn-tracker#309)
    if (!only.length || only.includes("g01-start")) {
      const context = await browser.newContext(settings);
      const page = await context.newPage();
      await page.goto(`${origin}/${every.find((s) => s.id === "g01-start").url}`);
      await page.waitForSelector("html[data-preview-ready]", { timeout: 30_000 });
      const silent = await page.evaluate(() => [...document.querySelectorAll(".side-recent")]
        .filter((row) => !row.querySelector(".visually-hidden")?.textContent?.trim()).length);
      const rows = await page.evaluate(() => document.querySelectorAll(".side-recent").length);
      await context.close();
      if (!rows || silent) { console.log(`sidebar  g01-start: ${rows ? `${silent} of ${rows} rows don't say` : "no row says"} who can see the conversation`); process.exitCode = 1; }
    }
    for (const c of SAID_ONCE.filter((c) => !only.length || only.includes(c.id))) {
      const context = await browser.newContext(settings);
      const page = await context.newPage();
      await page.goto(`${origin}/${every.find((s) => s.id === c.id).url}`);
      await page.waitForSelector("html[data-preview-ready]", { timeout: 30_000 });
      const text = await page.evaluate(() => [document.body.innerText, ...[...document.querySelectorAll("[placeholder]")].map((e) => e.getAttribute("placeholder"))].join("\n"));  // a placeholder isn't in innerText
      const twice = (c.absent ?? []).filter((t) => text.includes(t));
      const full = c.empty ? await page.evaluate((sel) => { const e = document.querySelector(sel); return e ? e.textContent.trim() : null; }, c.empty) : "";
      await context.close();
      for (const t of twice) console.log(`said twice  ${c.id}: "${t}" is on the screen again`);
      if (full === null) console.log(`said twice  ${c.id}: nothing matches ${c.empty}, so it can't be checked`);
      else if (full) console.log(`said twice  ${c.id}: ${c.empty} says "${full}"`);
      if (twice.length || full !== "") process.exitCode = 1;
    }
    if (!only.length || only.includes(TOOLTIP)) {
      const context = await browser.newContext(settings);
      const faults = await tooltipFaults(await context.newPage(), origin, every.find((s) => s.id === TOOLTIP));
      await context.close();
      for (const f of faults) console.log(`tooltip  ${TOOLTIP}: ${f}`);
      if (faults.length) process.exitCode = 1;
    }
    if (!only.length || only.includes(ROW_TOOLTIPS)) {
      const context = await browser.newContext(settings);
      const faults = await rowTooltipFaults(await context.newPage(), origin, every.find((s) => s.id === ROW_TOOLTIPS));
      await context.close();
      for (const f of faults) console.log(`tooltip  ${ROW_TOOLTIPS}: ${f}`);
      if (faults.length) process.exitCode = 1;
    }
    if (changed.length || missing.length) {
      console.log("\nA changed screen is checked against its design board before the baseline moves: npm run previews:update, then commit src/preview/baseline/.");
      process.exitCode = 1;
    }
  }
} finally {
  await browser.close();
  stop();
}
