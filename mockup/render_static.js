// Pre-renders the mockup's cards to plain HTML, so the page shows without running scripts.
// Usage: node mockup/render_static.js <wrapped.html> <wrapped_static.html>
// The template's script builds the cards into #story; we run it in a sandbox with a stub
// document, capture the markup, and write it back into the same page.
const fs = require("fs");
const vm = require("vm");

const [, , inPath, outPath] = process.argv;
if (!inPath || !outPath) {
  console.error("usage: node render_static.js <in.html> <out.html>");
  process.exit(1);
}

const html = fs.readFileSync(inPath, "utf8");
const match = html.match(/<script>([\s\S]*?)<\/script>/);
if (!match) throw new Error(`no <script> block found in ${inPath}`);

let markup = null;
const sandbox = {
  document: { getElementById: () => ({ set innerHTML(v) { markup = v; } }) },
  console,
};
vm.createContext(sandbox);
vm.runInContext(match[1], sandbox, { filename: inPath });
if (markup === null) throw new Error("the script did not write #story");

const start = html.indexOf('<main class="story" id="story">');
const end = html.indexOf("</main>", start);
if (start < 0 || end < 0) throw new Error("could not find the #story container in the page");
const out = html.slice(0, start) +
  '<main class="story" id="story">' + markup +
  html.slice(end);
fs.writeFileSync(outPath, out);
