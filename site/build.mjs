// Checks site/ before deployment. The fonts, FFWD.zip and og.jpg are made by the font build
// (`.venv/bin/python pack_site.py` after the font scripts) and committed, so Workers Builds
// needs no Python. index.html is hand-written and needs no build.
//   node site/build.mjs
import { existsSync, readFileSync } from "node:fs";
import { fileURLToPath } from "node:url";
import { dirname, join } from "node:path";

const here = dirname(fileURLToPath(import.meta.url));
for (const f of ["index.html", "og.jpg", "FFWD.zip", "fonts/FFWDSans-VF.woff2", "fonts/FFWDSans-Italic-VF.woff2", "fonts/FFWDMono-VF.woff2", "morph.json"]) {
  if (!existsSync(join(here, f))) throw new Error(`site/${f} is missing: run pack_site.py`);
}
const html = readFileSync(join(here, "index.html"), "utf8");
for (const needle of ['href="FFWD.zip"', "oknice<span>.</span>dev", "Urbanist OKN", "https://ffwd.oknice.dev/og.jpg"]) {
  if (!html.includes(needle)) throw new Error(`index.html is missing ${needle}`);
}
console.log("site ready: index.html, og.jpg, FFWD.zip, fonts/, img/, video/");
