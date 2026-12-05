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
say({ ready: true });

const lines = createInterface({ input: process.stdin, crlfDelay: Infinity });
for await (const line of lines) {
  if (!line.trim()) continue;
  const { source, svgId } = JSON.parse(line);
  try {
    const { data } = await renderMermaid(browser, source, "svg", {
      backgroundColor: "transparent",
      mermaidConfig: init.mermaidConfig,
      customFontCSS,
      fontEmbed: false,
      svgId,
    });
    say({ svg: new TextDecoder().decode(data) });
  } catch (err) {
    const text = String(err?.message ?? err);
    // A dead Chrome is the renderer failing, not the diagram: say so and exit, so the
    // build starts a fresh renderer (or falls back) instead of blaming every diagram.
    const dead = !browser.connected;
    const kind =
      dead || /Failed to load stylesheet|Target closed|Protocol error|Connection closed|Session closed/.test(text)
        ? "unavailable"
        : "mermaid";
    say({ error: (dead ? "Chrome stopped: " : "") + text.split("\n").slice(0, 6).join("; "), kind });
    if (dead) process.exit(4);
  }
}
await browser.close();
