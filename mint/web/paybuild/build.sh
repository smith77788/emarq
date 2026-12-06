#!/usr/bin/env bash
# Bundle the Elements deposit form (React + @binopartner/pay-sdk) into web/pay_assets/.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
out="$here/../pay_assets"
mkdir -p "$out"
cd "$here"
[ -d node_modules ] || npm ci --no-audit --no-fund
npx esbuild entry.jsx --bundle --format=esm --minify --target=es2019,safari14 \
  --define:process.env.NODE_ENV='"production"' --jsx=automatic \
  --outfile="$out/pay-elements.js"
cp node_modules/@binopartner/pay-sdk/dist/elements.css "$out/pay-elements.css"
ls -la "$out"
