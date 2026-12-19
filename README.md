# FFWD

A type family for video streaming. Version 0.100 (first draft).

- **FFWD Sans**: a light, relaxed, Nordic sans for titles, menus, descriptions
  and subtitles, with italics.
- **FFWD Mono**: a monospace for timecodes, stats overlays, player controls and
  on-screen codes.

Both share a 700-unit cap height and squircle bowls, so they sit together on one
line. FFWD Sans runs from 300 to 900, FFWD Mono from 300 to 700.

FFWD Sans has one signature detail: the tops of the ascender stems (b d h k l t
and their relatives) are cut on a forward-rising slant, like the leading edge of
the ▶▶ mark. Only the stem tops are cut; caps, terminals and the italic k keep
their own shapes.

## Files

| Path | What |
| --- | --- |
| `fonts/variable/FFWDSans[wght].ttf` / `.woff2` | **FFWD Sans variable font**: weight 300–900, named Light / Regular / Medium / Bold / ExtraBold / Black |
| `fonts/variable/FFWDSans-Italic[wght].ttf` / `.woff2` | **FFWD Sans Italic variable font**: same axis, Light Italic to Black Italic |
| `fonts/variable/FFWDMono[wght].ttf` / `.woff2` | **FFWD Mono variable font**: weight 300–700, Light / Regular / Medium / Bold |
| `fonts/ttf/FFWD{Sans,Mono}-{Light,Regular,Medium,Bold}.ttf`, `FFWDSans-{ExtraBold,Black}.ttf` | Static, autohinted TrueType, for platforms without variable-font support |
| `fonts/ttf/FFWDSans-Italic.ttf`, `FFWDSans-{Light,Medium,Bold,ExtraBold,Black}Italic.ttf` | Static, autohinted italics |
| `fonts/woff2/…` | Static web fonts |
| `sans.py` | Source of every FFWD Sans glyph, its spacing and kerning, and the static Sans build |
| `sans_italic.py` | FFWD Sans Italic: loads its own copy of `sans.py` in italic mode, and the static italic build |
| `build.py` | Source of every FFWD Mono glyph, and the static Mono build |
| `vf.py` | Variable-font build for both families, from the same glyph source |
| `proof.py` | Sanity checks and PNG proof sheets for the Mono, in `proofs/` |
| `specimen/` | Specimen page for both typefaces (open it through a local server so the fonts load) |
| `site/` | The landing page at ffwd.oknice.dev, deployed from `wrangler.jsonc` like the other OK, nice! projects; see `site/README.md` |
| `pack_site.py` | Copies the web fonts into `site/fonts/`, packs the `site/FFWD.zip` download, draws `site/og.jpg` and writes `site/morph.json` |
| `morph_data.py` | Outlines of the site's morphing glyph: each keyframe (character, style, weight) from the static fonts, overlaps removed and flattened |
| `publish.sh` | Rebuilds every font and the site in one go; push to `main` to publish ffwd.oknice.dev |

## FFWD Sans

- **Drawn as filled shapes.** Glyphs are built from a small set of parts: squircle
  bands whose thickness can change around the curve, stems, diagonals, arches and
  dots. Each weight is the same drawing at a different stroke (50 / 76 / 96 / 122
  units).
- **Metrics.** 1000 UPM, cap height 700, x-height 512, ascender 742, descender
  −200, line height 1200 (950 / −250). Proportional widths.
- **Readability.** Open apertures on a, c, e and s, a single-storey g, tailed l,
  flagged 1 and a narrower zero than the O.
- **Spacing.** Side bearings come from the measured ink of each glyph and its
  spacing class (straight, round, diagonal and so on), scaled with weight.
- **Kerning.** Computed from the Regular outlines. For every pair with an open
  side (V, T, A, C, P, Q shapes and punctuation), the white between the two
  profiles is compared with a straight pair such as HH or nn and 45 % of the excess
  is closed. It is limited to −120 units and never brings ink closer than 40 units,
  nor within 24 units of a neighbour's stroke when the shapes are grown 40 units up
  and down, which keeps accents clear. Where two shapes would clash outright (closer
  than 24 units, such as `Tï`, the italic `fï` or `ąj`), the pair is opened up
  instead. Kerning is written as class kerning by base letter, plus
  exceptions where an accent changes the result.
- **Figure kerning.** Proportional figures (`pnum`) are kerned the same way, against
  each other, punctuation and letters (`74`, `7.`, `T4`, `“4”`). Figure-to-figure
  pairs close only 30 % of the excess and keep at least 64 units of white, so
  numbers stay even. Tabular figures, the default, are never kerned, so they keep
  their fixed width.
- **Italic.** Every glyph is slanted 9° about half the x-height after spacing, so the
  spacing stays balanced. Four letters are redrawn as true italics: a single-storey
  `a` (and `æ`), an `e` that is a little narrower with its bar rising into the
  shoulder and a more open tail, an `f` that runs from a hook at the ascender to a
  tail below the baseline (spaced on its crossbar, so hook and tail reach over
  their neighbours), and a looped `k` whose leg runs out of the loop's foot.
  Accented forms (é ę ķ ặ ế …) follow, and so do Cyrillic а and е. Cyrillic
  lowercase takes its written italic forms: и й ӣ as `u`, п as `n`, т as `m`,
  д as a ∂ (б turned round), ш as a turned `m`, and ц щ with their tails.
  Kerning is measured again from the slanted
  shapes.
  The italic is named and style-linked with the upright (Italic, Bold Italic; Light
  and Medium italics in their own legacy families) and has `post.italicAngle` −9
  and a matching caret slope. Both Sans variable fonts carry an `ital` axis in STAT
  (Roman 0 ↔ Italic 1), so apps group them as one family.
- **Figures** are tabular by default: centred on one width (584 at Regular), so
  running clocks, counters, scores and columns never jitter, also in apps that
  can't turn OpenType features on (an OBS text source, a chat overlay).
  Proportional figures (`pnum`, or `font-variant-numeric: proportional-nums` in
  CSS) are the same drawings spaced from their ink like letters and kerned, for
  years, prices and codes like `S01E04` or `1080p` in running text; `tnum`
  switches back.
- **Built for compressed video.** Tested by rendering every letter and figure
  over moving footage, encoding it as a 480p, 1 Mbit/s H.264 stream and reading
  it back: the i and j dots keep about a quarter of the x-height of white over
  the stem (a sixth at Black) so they don't smear into an l, and the l has a
  long tail that tells it from I. For overlays and chat use 700 or heavier; at
  480p, 800 and 900 read best.
- **ExtraBold and Black** are not just thicker strokes. Above Bold the horizontals
  and curves thin relative to the stems, joins are notched deeper, letters and
  figures widen, sidebearings tighten more slowly, dots and accents grow less than
  the stems, and small or crowded forms (ª º № ° ≈ ẞ ő Õ and the stacked
  Vietnamese accents) get their own adjustments so their counters stay open.

## FFWD Mono

- **Skeleton + pen.** Each glyph is a centre-line drawing (lines and squircle arcs)
  expanded with a round pen by Skia. Weights are the same drawing with a different
  stroke width (56 / 84 / 104 / 126 units), so they stay consistent by construction.
- **Metrics.** 1000 UPM, 600-unit advance for every glyph, cap height 700,
  x-height 528, ascender 760, descender −210, line height 1220 (960 / −260).
- **Squircle bowls** (superellipse tension 0.62 vs 0.55 for a circle) and **round
  terminals** everywhere.
- **Disambiguation:** slab-footed `i`, tailed `l`, flagged `1`
  and a signature **play-button zero**. For compressed video, B and D have square
  corners at the stem (so B isn't 8), D has a straight right side (so it isn't
  O), the 7's stroke lands well left of centre (so it isn't T) and the 2's hook
  hangs low (so it isn't Z).

## Variable fonts

`vf.py` draws every glyph at each master's stroke with an identical point
structure, so each point moves linearly with the weight. Sans masters are
Light, Regular, Bold and Black, Mono masters Light, Regular and Bold; `avar` maps
the named weights to their strokes so instances match the static fonts. Overlapping contours are kept (OVERLAP_SIMPLE set), as is normal
for variable fonts. Structural choices are made on the Regular master and replayed
on the others, and the build warns if a master would have chosen differently.
FFWD Sans advance widths change with weight, through HVAR.

## OpenType features

| Feature | Sans | Mono | Effect |
| --- | --- | --- | --- |
| `calt` (on by default) | ✓ | ✓ | Colon between figures centres on figure height (`00:42:17`, `16:9`) |
| `calt` | | ✓ | `x` between two numbers of 2+ digits becomes a figure-height × (`1920x1080`); `0x1F` is untouched |
| `kern` | ✓ | | Pair kerning |
| `pnum` / `tnum` | ✓ | | Proportional figures / back to tabular (the default) |
| `ccmp`, `mark` | ✓ | | Combining accents (U+0300–0312, 0326–0328) attach to any letter; capital forms after capitals, dotless i and j under an accent |
| `ss01`, `zero` | ✓ | ✓ | Slashed zero |
| `ss02` | | ✓ | Dotted zero |

## Coverage

- **Sans:** Basic Latin, Latin-1 Supplement, all of Latin Extended-A (Nordic,
  Baltic, Central European, Esperanto, Maltese, Sami, Dutch Ĳ ĳ, Catalan Ŀ ŀ),
  Romanian Ș ș Ț ț, Azerbaijani Ə ə, Welsh Ẁ ẁ Ẃ ẃ Ẅ ẅ Ỳ ỳ, capital ẞ, Guarani Ẽ ẽ
  Ỹ ỹ, Ǽ ǽ Ǿ ǿ, ʻ ʼ, combining accents, Windows-1252 extras, arrows and the
  minus sign: the whole of Google Fonts' GF Latin Core set. Also GF Latin Plus
  (currency signs, superiors and inferiors, ⅓ ⅔, maths, arrows, geometric
  shapes), GF Latin Vietnamese (Ơ ơ Ư ư and stacked accents), GF Greek Core
  (monotonic, with tonos) and GF Cyrillic Core (Russian, Ukrainian, Belarusian,
  Serbian, Macedonian, Bulgarian, Kazakh and more). Greek and Cyrillic letters
  that look like Latin ones share their glyphs; lowercase Cyrillic follows the
  capitals' shapes. The marks streams and overlays use: ✓ ✔ ✕ ✗ ✘ ♥ ★ ⏱.
  App icons, drawn to match the text in every weight: ☆ 🔈 🔉 🔊 🔇 👍 👎 ⚙ 🔍 🔎 ☰ ⋮ ⋯ ⌂ ⓘ ⛶ ⧉ 📺 🔔 👁 ⏻ ↺ ↻ 💬 ⤓.
  Most of these are emoji by default: they render from FFWD when it is the
  font in use, not from the system's colour emoji.
- **Mono:** every character of FFWD Sans, plus media controls (U+23E9–23FA,
  ▶ ◀ ▲ ▼), ● ○ ■ □, light and rounded box drawing, and the full
  block-elements range (U+2580–259F) for progress bars. Combining accents are
  zero-width and sit over the preceding cell.

## Build

```bash
python3 -m venv .venv && .venv/bin/pip install fonttools brotli skia-pathops pillow ttfautohint-py
```

```bash
.venv/bin/python build.py && .venv/bin/python sans.py && .venv/bin/python sans_italic.py && .venv/bin/python vf.py
```

`build.py Regular Bold`, `sans.py Regular Bold` and `sans_italic.py Regular Bold`
build only the named static weights; `vf.py sans`, `vf.py sans-italic` or
`vf.py mono` builds one variable font.

CSS for the variable fonts:

```css
@font-face {
  font-family: "FFWD Sans";
  src: url("FFWDSans[wght].woff2") format("woff2");
  font-weight: 300 900;
}
@font-face {
  font-family: "FFWD Sans";
  src: url("FFWDSans-Italic[wght].woff2") format("woff2");
  font-weight: 300 900;
  font-style: italic;
}
@font-face {
  font-family: "FFWD Mono";
  src: url("FFWDMono[wght].woff2") format("woff2");
  font-weight: 300 700;
}
```

## Not done yet

- Not tested on TV / set-top platforms (Tizen, webOS, Roku, tvOS) or with burned-in
  subtitle pipelines.
- The variable fonts are unhinted (ttfautohint doesn't support variable fonts); the
  static fonts are autohinted.
- No italic for FFWD Mono, and Mono stops at 700: with a round pen in a 600-unit
  cell, heavier strokes close the counters of e, a and the Cyrillic and Greek
  letters.
- Licence: none set, and the fonts carry no copyright notice. Decide before
  distributing.

## License

Copyright 2026 OK, Nice! The fonts are licensed under the SIL Open Font License,
Version 1.1: see `OFL.txt`. Use them freely, commercially or not, and bundle them with
your software; you may not sell the fonts by themselves.
