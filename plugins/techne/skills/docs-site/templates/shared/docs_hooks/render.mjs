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
    // Chrome starts to download its components, and a build that ends meanwhile leaves the
    // download's folder in the temporary folder.
    args: ["--no-sandbox", "--disable-component-update"],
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
const WARMUP = "graph LR\n  a --> b";
const WARMUP_MS = 20000;

// The known-good diagram, bounded in time. Resolves true when it draws.
async function rendererWorks() {
  let timer;
  const limit = new Promise((_, reject) => {
    timer = setTimeout(
      () => reject(new Error(`the site font did not load within ${WARMUP_MS / 1000} s (${init.fontCss.join(", ") || "no web font"})`)),
      WARMUP_MS,
    );
  });
  try {
    await Promise.race([renderMermaid(browser, WARMUP, "svg", options("warmup")), limit]);
  } finally {
    clearTimeout(timer);
  }
}

// Drawn once before saying ready: a font or stylesheet that fails or hangs shows up here,
// once, as the renderer being unusable, rather than on every diagram.
try {
  await rendererWorks();
} catch (err) {
  say({ error: `warm-up drawing failed: ${String(err?.message ?? err).split("\n")[0]}`, kind: "unavailable" });
  await browser.close().catch(() => {});
  process.exit(3);
}
say({ ready: true });

// Some diagram types answer a syntax error with an SVG that draws the error instead of
// throwing; that SVG is a rejected diagram, never a drawing to publish.
// Only the root tag: a label in a valid diagram may contain the same words.
const ERROR_SVG = /^\s*(?:<\?xml[^>]*>\s*)?<svg\b[^>]*\baria-roledescription="error"/;
const errorText = (svg) =>
  [...svg.matchAll(/<text[^>]*>([^<]*)<\/text>/g)].map((m) => m[1].trim()).filter(Boolean).join(" ") ||
  "Mermaid drew its error picture";

const lines = createInterface({ input: process.stdin, crlfDelay: Infinity });
for await (const line of lines) {
  if (!line.trim()) continue;
  const { source, svgId } = JSON.parse(line);
  const draw = async () => {
    const { data } = await renderMermaid(browser, source, "svg", options(svgId));
    const svg = new TextDecoder().decode(data);
    return ERROR_SVG.test(svg) ? { error: errorText(svg), kind: "mermaid" } : { svg };
  };
  try {
    say(await draw());
  } catch (err) {
    const text = String(err?.message ?? err).split("\n").slice(0, 6).join("; ");
    // Whose fault, decided by experiment rather than by the message: if the known-good
    // diagram still draws, the renderer is fine, and the diagram is at fault when it fails
    // a second time too (once is a crashed page, not a bad diagram).
    let works = browser.connected;
    if (works) works = await rendererWorks().then(() => true, () => false);
    if (works) {
      say(await draw().catch((again) => ({
        error: String(again?.message ?? again).split("\n").slice(0, 6).join("; ") || text,
        kind: "mermaid",
      })));
    } else {
      say({ error: `the renderer stopped working: ${text}`, kind: "unavailable" });
      await browser.close().catch(() => {});
      process.exit(4);
    }
  }
}
await browser.close();
