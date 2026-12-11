#!/usr/bin/env bash
# Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
# Build the folder that deploys the portal as ONE rcloud app, without secrets (same shape as the hub's deploy/webp/build.sh):
#
#   deploy/build.sh OUT_DIR                  # OUT_DIR is required and must be an absolute path; use a directory only you can write to
#   cp <your env file> OUT_DIR/.env          # the real values; see .env.deploy.example for the names; mode 600
#   rcloud --tenant <tenant> app deploy --zip OUT_DIR --name onboarding
#
# Why a build folder: the engine finds units by looking for a Dockerfile at the root and one folder down. The sources go one level down
# (src-portal/), the Dockerfile that is the primary unit sits at its top, the others have names the engine does not discover, and rcloud.yml names the
# compose file. Only tracked files are copied, never a .env, never data/, never the tests.
set -euo pipefail
here="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
if [[ $# -ne 1 || -z "$1" ]]; then echo "usage: build.sh OUT_DIR   (OUT_DIR is required)" >&2; exit 2; fi
out="${1%/}"
[[ "$out" == /* && "$out" != "/" ]] || { echo "build.sh: OUT_DIR must be an absolute path other than /" >&2; exit 2; }
[[ ! -L "$out" ]] || { echo "build.sh: $out is a symbolic link: refusing to use it" >&2; exit 2; }
parent="$(dirname "$out")"
[[ -d "$parent" && ! -L "$parent" ]] || { echo "build.sh: $parent must be a real directory" >&2; exit 2; }
cd "$here"
git rev-parse --git-dir >/dev/null 2>&1 || { echo "build.sh: run it from a checkout" >&2; exit 2; }

marker=".portal-build"
if [[ -e "$out" ]]; then
  [[ -d "$out" ]] || { echo "build.sh: $out exists and is not a directory" >&2; exit 2; }
  if [[ -n "$(ls -A "$out")" && ! -f "$out/$marker" ]]; then
    echo "build.sh: $out is not empty and was not made by this script (no $marker inside): refusing to delete it" >&2; exit 2
  fi
fi
keep_env=""
if [[ -f "$out/.env" ]]; then keep_env="$(mktemp)"; cat "$out/.env" > "$keep_env"; fi
rm -rf "$out"
mkdir -p "$out/src-portal"
printf 'made by deploy/build.sh; safe to delete and rebuild\n' > "$out/$marker"

# tracked files of the app only: not tests, not data, not keycloak definitions, not the docs, and no .env at any depth
git ls-files backend frontend deploy | grep -vE '^backend/(tests|scripts)/|^backend/\.venv/|^frontend/(node_modules|dist)/|^deploy/(build\.sh|\.env\.deploy\.example|docker-compose\.yml)$|(^|/)\.env(\.|$)' \
  | tar -cf - -T - | tar -xf - -C "$out/src-portal"
cp deploy/docker-compose.yml "$out/docker-compose.yml"
cp deploy/.env.deploy.example "$out/.env.example"
# the primary unit's Dockerfile at the top of src-portal (the gateway: it builds the frontend); the API's one keeps a name the engine does not discover
cp deploy/Dockerfile.web "$out/src-portal/Dockerfile"
python3 - "$out/docker-compose.yml" <<'PY'
import sys
p = sys.argv[1]; s = open(p).read()
for old, new in (("build: { context: .., dockerfile: deploy/Dockerfile.web }", "build: { context: ./src-portal, dockerfile: Dockerfile }"),
                 ("build: { context: .., dockerfile: deploy/Dockerfile.backend }", "build: { context: ./src-portal, dockerfile: deploy/Dockerfile.backend }")):
    if old not in s:
        sys.exit("build.sh: expected pattern not found in docker-compose.yml: " + old)
    s = s.replace(old, new)
open(p, "w").write(s)
PY
printf 'compose: docker-compose.yml\nunits:\n  src-portal:\n    primary: true\nready:\n  path: /api/health\n  timeout: 120\n' > "$out/rcloud.yml"
if [[ -n "$keep_env" ]]; then umask 077; cat "$keep_env" > "$out/.env"; rm -f "$keep_env"; chmod 600 "$out/.env"; echo "kept the existing $out/.env (mode 600)"; fi
echo "built $out"
grep -nE 'context:' "$out/docker-compose.yml" | sed 's/^/  /'
[[ -f "$out/.env" ]] || echo "next: cp <your env file> $out/.env && chmod 600 $out/.env"
