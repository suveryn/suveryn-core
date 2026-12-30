// The brand check (stylelint.config.mjs) refuses what it should: `npm run lint:css` passing says nothing on its own.
import { readdirSync, readFileSync } from "node:fs";
import stylelint from "stylelint";
import { expect, test } from "vitest";

const refusals = async (css: string) => {
  const { results } = await stylelint.lint({ code: css, codeFilename: "src/styles/planted.css", configFile: "stylelint.config.mjs" });
  return results.flatMap((r) => [...r.warnings.map((w) => w.rule), ...r.invalidOptionWarnings.map((w) => w.text)]);
};

const COLOURS = [
  "color: #f00", "border: 1px solid red", "background: rgb(1 2 3)", "color: oklch(0.6 0.2 25)", "color: OKLCH(0.6 0.2 25)",
  "color: oklch(from var(--ink) 0.6 0.25 25)", "background: oklch(from var(--surface-alt) calc(l - 0.03) c h)",
  "color: oklab(0.6 0.2 0.1)", "color: color-mix(in oklch, var(--ink), transparent)", "color: light-dark(var(--ink), var(--bg))",
  "color: lab(from var(--teal) l a b)", "box-shadow: 0 0 0 1px #fff", "background: linear-gradient(var(--bg), white)", "--own: #123456",
  "background: url(\"data:image/svg+xml,%3Csvg fill='red'/%3E\")", "filter: hue-rotate(90deg)", "color: CanvasText", "background: Window", "border: 1px solid ActiveBorder",
  "fill: #000", "color: RGB(1 2 3)", "color: Color-Mix(in oklch, var(--ink), transparent)",
];
const CORNERS = ["border-radius: 13px", "border-radius: 8px", "border-radius: 999px", "border-top-left-radius: 5px", "border-radius: var(--space-2)",
  "border-end-end-radius: 1em", "border-radius: var(--radius-md) 13px", "border-radius: 5px / 10px",
  "BORDER-RADIUS: 13px"];
const REDEFINED = ["--radius-md: 13px", "--radius-md: var(--radius-lg)", "--teal: var(--accent)", "--space-2: 9px"];
const UNKNOWN = ["font-family: var(--font-mono)", "color: var(--tael)", "color: var(--tael, var(--ink))"];

test.each([...COLOURS, ...CORNERS, ...REDEFINED, ...UNKNOWN])("refused: %s", async (line) => {
  expect(await refusals(`.planted { ${line}; }`)).toHaveLength(1);
});

test.each([
  "color: var(--text)", "color: inherit", "color: currentColor", "background: transparent",
  "border: 1px solid oklch(from var(--ink) l c h / 0.12)", "border-radius: var(--radius-md) var(--radius-md) 0 0",
  "border-radius: var(--radius-notice)", "border-radius: 50%", "border-radius: 4px", "transition: background 0.12s",
])("allowed: %s", async (line) => {
  expect(await refusals(`.planted { ${line}; }`)).toEqual([]);
});

test("an exception says why, and goes when its line does", async () => {
  const off = "/* stylelint-disable-next-line color-no-hex";
  expect(await refusals(`.planted {\n${off} -- a reason */\ncolor: #fff; }`)).toEqual([]);
  expect(await refusals(`.planted {\n${off} */\ncolor: #fff; }`)).toHaveLength(1);
  expect(await refusals(`.planted {\n${off} -- a reason */\ncolor: var(--ink); }`)).toHaveLength(1);
});

test("every stylesheet but the generated tokens is checked", async () => {
  const files = readdirSync("src", { recursive: true, encoding: "utf8" }).filter((f) => f.endsWith(".css")).map((f) => `src/${f.replaceAll("\\", "/")}`);
  const { results } = await stylelint.lint({ files: "src/**/*.css", configFile: "stylelint.config.mjs" });
  const checked = results.filter((r) => !r.ignored).map((r) => files.find((f) => r.source?.replaceAll("\\", "/").endsWith(f)));
  expect(checked.sort()).toEqual(files.filter((f) => f !== "src/styles/tokens.css").sort());
  expect(readFileSync("src/styles/tokens.css", "utf8")).toContain("GENERATED");
});
