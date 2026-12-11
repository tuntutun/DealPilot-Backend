#!/bin/bash
# Install one release of the evaluation platform on the server, then switch to it.
# Usage (as root):  dealpilot-eval-release <commit> < release.tgz
# The tarball holds eval-platform/ and, when the OCR models change, app/src/main/assets/ppocr/
# from one Backend commit
# (see README「服务器部署」). Tests run on the new release before it goes live; a failed
# health check rolls back to the previous release.
set -euo pipefail
commit="${1:-}"
[[ "$commit" =~ ^[0-9a-f]{7,40}$ ]] || { echo "usage: $0 <commit> < release.tgz" >&2; exit 2; }

base=/opt/dealpilot-eval
rel="$base/releases/$commit"
index="${PIP_INDEX_URL:-https://pypi.tuna.tsinghua.edu.cn/simple/}"
mkdir -p "$base/releases"
tmp="$(mktemp -d "$base/releases/.incoming.XXXXXX")"
trap 'rm -rf "$tmp"' EXIT

tar -xzf - -C "$tmp"
[ -f "$tmp/eval-platform/app.py" ] || { echo "tarball has no eval-platform/app.py" >&2; exit 3; }

# Shared virtualenv per requirements.lock content.
lock="$(sha256sum "$tmp/eval-platform/requirements.lock" | cut -c1-16)"
venv="$base/venv-$lock"
if [ ! -x "$venv/bin/python" ]; then
  python3 -m venv "$venv.partial"
  "$venv.partial/bin/pip" install -q --disable-pip-version-check --index-url "$index" -r "$tmp/eval-platform/requirements.lock"
  mv "$venv.partial" "$venv"
fi
ln -sfn "$venv" "$tmp/venv"

# OCR assets: jars from Maven Central, models from the tarball's app/src/main/assets/ppocr.
# Both are cached between releases, so CI normally ships only eval-platform/ (the link
# from GitHub runners to this server is slow). setup_ocr.py re-verifies every SHA-256
# against ocr_runtime/SOURCE.json and only falls back to download / tarball copy for a
# file that is missing or does not match, so a stale cache cannot slip through. A release
# that changes the models must include app/src/main/assets/ppocr (CI does this itself).
for kind in lib models; do
  mkdir -p "$base/cache/ocr-$kind" "$tmp/eval-platform/ocr_runtime/$kind"
  cp -p "$base/cache/ocr-$kind"/* "$tmp/eval-platform/ocr_runtime/$kind/" 2>/dev/null || true
done
( cd "$tmp/eval-platform" && "$venv/bin/python" setup_ocr.py )
for kind in lib models; do
  cp -p "$tmp/eval-platform/ocr_runtime/$kind"/* "$base/cache/ocr-$kind/"
done
rm -rf "$tmp/app"

# Full test suite against temporary data before switching (no paid model calls).
( cd "$tmp/eval-platform" && env -u EVAL_AUTH -u EVAL_KEYS_FROM_ENV "$venv/bin/python" -m pytest -q -p no:cacheprovider tests )

chown -R root:root "$tmp"; chmod -R a+rX,go-w "$tmp"
rm -rf "$rel"; mv "$tmp" "$rel"; trap - EXIT

prev="$(readlink -f "$base/current" 2>/dev/null || true)"
ln -sfn "$rel" "$base/current.new" && mv -Tf "$base/current.new" "$base/current"
systemctl restart dealpilot-eval

ok=
for _ in $(seq 30); do
  if curl -fsS -H 'Host: 127.0.0.1:8794' http://127.0.0.1:8794/healthz >/dev/null 2>&1; then ok=1; break; fi
  sleep 1
done
if [ -z "$ok" ]; then
  echo "health check failed; recent log:" >&2
  journalctl -u dealpilot-eval -n 30 --no-pager >&2 || true
  if [ -n "$prev" ] && [ -d "$prev" ]; then
    ln -sfn "$prev" "$base/current.new" && mv -Tf "$base/current.new" "$base/current"
    systemctl restart dealpilot-eval
    echo "rolled back to $(basename "$prev")" >&2
  fi
  exit 1
fi

# Keep the five newest releases.
ls -1dt "$base"/releases/*/ 2>/dev/null | tail -n +6 | xargs -r rm -rf
echo "dealpilot-eval now at $commit"
