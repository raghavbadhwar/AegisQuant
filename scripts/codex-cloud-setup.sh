#!/usr/bin/env bash
set -euo pipefail

# Run from any directory; keep task dependencies beside this checkout.
repo_root=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)
cd "$repo_root"
export UV_PROJECT_ENVIRONMENT="$repo_root/.venv"

case "${1:-}" in
    "") ;;
    --offline) export UV_OFFLINE=1 ;;
    *) echo "Usage: bash scripts/codex-cloud-setup.sh [--offline]" >&2; exit 2 ;;
esac
if (( $# > 1 )); then
    echo "Usage: bash scripts/codex-cloud-setup.sh [--offline]" >&2
    exit 2
fi

if command -v uv >/dev/null; then
    uv_bin=uv
else
    # The Cloud image usually supplies uv. Bootstrap a private copy on other
    # images so package installation leaves the system interpreter untouched.
    uv_version=0.13.9
    tool_dir="${XDG_CACHE_HOME:-$HOME/.cache}/aegisquant/uv-$uv_version"
    uv_bin="$tool_dir/bin/uv"
    if [[ ! -x "$uv_bin" ]]; then
        if [[ ${UV_OFFLINE:-0} == 1 ]]; then
            echo "No cached uv. Run setup once with network access." >&2
            exit 1
        fi
        python3 -m venv "$tool_dir"
        "$tool_dir/bin/python" -m pip --disable-pip-version-check --no-input install "uv==$uv_version"
    fi
fi

"$uv_bin" sync --locked --python 3.12 --group dev --extra lab --extra dashboard --extra terminal
bash scripts/codex-cloud-smoke.sh
