# FFWD landing page

One self-contained page (`index.html`, no outside requests) that shows the fonts at work: a
fast-forward hero, a type tester, subtitles, title art, a streaming app and more.

| File | What it is |
|---|---|
| `index.html` | The page. Hand-written HTML, CSS and JS. |
| `fonts/` | The three variable WOFF2 fonts the page uses, copied by `pack_site.py`. |
| `FFWD.zip` | The download: variable, static TTF and static WOFF2. Packed by `pack_site.py`. |
| `og.jpg` | Social preview (1200×630), drawn in FFWD Sans by `pack_site.py`. |
| `img/` | Photos for the posters, billboard and phone screens. Sources in `img/CREDITS.md`. |
| `build.mjs` | Sanity-checks the page and the files above. |

After changing the fonts: run the font scripts, then `.venv/bin/python pack_site.py`, and bump
the `?v=` on the `@font-face` URLs in `index.html` so browsers fetch the new files.

Preview: `python3 -m http.server 4178 --directory site`, then open http://localhost:4178.

Deploy: pushing to `main` deploys through Cloudflare Workers Builds (config in `wrangler.jsonc`,
build command `node site/build.mjs`). Check afterwards:
`curl -fsSI https://ffwd.oknice.dev/FFWD.zip | head -1`.
