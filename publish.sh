#!/bin/sh
# Rebuilds every font and the site, ready to commit. Pushing to main then deploys
# ffwd.oknice.dev through Cloudflare Workers Builds.
#   ./publish.sh            build, pack and check
#   ./publish.sh --push     ...then commit everything and push to main
set -eu
cd "$(dirname "$0")"
PY=.venv/bin/python
# fonts record their build date: pin it to the last commit of the font sources, so unchanged sources give identical files
export SOURCE_DATE_EPOCH="$(git log -1 --format=%ct -- build.py sans.py sans_italic.py vf.py)"

$PY build.py          # FFWD Mono, static
$PY sans.py           # FFWD Sans, static
$PY sans_italic.py    # FFWD Sans Italic, static
$PY vf.py             # all three variable fonts
$PY pack_site.py      # web fonts + cache stamps, FFWD.zip, og.jpg
node site/build.mjs   # the same check Workers Builds runs

if [ "${1:-}" = "--push" ]; then
  git add -A
  git commit -m "Rebuild fonts and site" || echo "nothing to commit"
  git push origin main
else
  git status --short
  echo "Review the changes, then commit and push to main to publish."
fi
