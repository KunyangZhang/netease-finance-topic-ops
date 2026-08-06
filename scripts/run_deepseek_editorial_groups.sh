#!/bin/sh
set -eu

config_file="${DEEPSEEK_ENV_FILE:-${XDG_CONFIG_HOME:-$HOME/.config}/netease-finance-topic-ops/deepseek.env}"
if [ -f "$config_file" ]; then
    # shellcheck disable=SC1090
    . "$config_file"
fi

if [ -z "${DEEPSEEK_API_KEY:-}" ]; then
    echo "DEEPSEEK_API_KEY is not configured in the environment or $config_file" >&2
    exit 2
fi

exec python3 "$(dirname "$0")/review_editorial_groups_with_deepseek.py" "$@"
