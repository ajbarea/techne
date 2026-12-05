// Mermaid renderer for docs_hooks/mermaid_svg.py: one Chrome for the whole build.
//
// The canonical copy is in techne (plugins/techne/skills/docs-site/templates/shared/);
// edit it there and run the docs-site sync, never in a site.
//
// argv[2] is a JSON file: {chrome, mermaidConfig, fontCss: [url, ...]}. Each stdin line is
// {"source": "...", "svgId": "..."}; each stdout line answers it, in order, with
// {"svg": "..."} or {"error": "...", "kind": "mermaid" | "unavailable"}.
// fontCss loads the site's text font before Mermaid measures a label, so a label is sized
// for the font the page paints it in.
import { readFileSync } from "node:fs";
import { createInterface } from "node:readline";
import { renderMermaid } from "@mermaid-js/mermaid-cli";
import puppeteer from "puppeteer";

const init = JSON.parse(readFileSync(process.argv[2], "utf-8"));
const customFontCSS = init.fontCss.map((href) => ({ cssUrl: new URL(href) }));
const say = (obj) => process.stdout.write(JSON.stringify(obj) + "\n");

let browser;
try {
  browser = await puppeteer.launch({
    executablePath: init.chrome,
    headless: true,
    // Chrome's sandbox needs user namespaces that CI runners and WSL often lack; the
    // diagram source is the repo's own, and Mermaid's strict security level still applies.
    args: ["--no-sandbox"],
  });
} catch (err) {
  say({ error: `Chrome would not start: ${err.message}`, kind: "unavailable" });
  process.exit(3);
}

const options = (svgId) => ({
  backgroundColor: "transparent",
  mermaidConfig: init.mermaidConfig,
  customFontCSS,
  fontEmbed: false,
  svgId,
});
// Only Mermaid's own rejections of a diagram are the diagram's fault. Anything else (a dead
// Chrome, a font or stylesheet that will not load, a protocol error) is the renderer's.
const DIAGRAM_ERROR =
  /Parse error|Parsing failed|Lexical error|UnknownDiagramError|No diagram type detected|Syntax error/;
const WARMUP_MS = 20000;

// One trivial diagram before saying ready, bounded in time: a font or stylesheet that fails
// or hangs shows up here once, as the renderer being unusable, not on every diagram.
try {
  let timer;
  const limit = new Promise((_, reject) => {
    timer = setTimeout(
      () => reject(new Error(`the site font did not load within ${WARMUP_MS / 1000} s (${init.fontCss[0] ?? "no web font"})`)),
      WARMUP_MS,
    );
  });
  await Promise.race([renderMermaid(browser, "graph LR\n  a --> b", "svg", options("warmup")), limit]);
  clearTimeout(timer);
} catch (err) {
  say({ error: `warm-up drawing failed: ${String(err?.message ?? err).split("\n")[0]}`, kind: "unavailable" });
  await browser.close().catch(() => {});
  process.exit(3);
}
say({ ready: true });

const lines = createInterface({ input: process.stdin, crlfDelay: Infinity });
for await (const line of lines) {
  if (!line.trim()) continue;
  const { source, svgId } = JSON.parse(line);
  try {
    const { data } = await renderMermaid(browser, source, "svg", options(svgId));
    say({ svg: new TextDecoder().decode(data) });
  } catch (err) {
    const text = String(err?.message ?? err);
    // A dead Chrome exits, so the build does not send it more diagrams.
    const dead = !browser.connected;
    const kind = !dead && DIAGRAM_ERROR.test(text) ? "mermaid" : "unavailable";
    say({ error: (dead ? "Chrome stopped: " : "") + text.split("\n").slice(0, 6).join("; "), kind });
    if (dead) process.exit(4);
  }
}
await browser.close();
