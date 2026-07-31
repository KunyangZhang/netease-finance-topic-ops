#!/bin/sh
set -eu

config_file="${DEEPSEEK_ENV_FILE:-${XDG_CONFIG_HOME:-$HOME/.config}/netease-finance-topic-ops/deepseek.env}"
if [ -f "$config_file" ]; then
  # shellcheck disable=SC1090
  . "$config_file"
fi
exec python3 "$(dirname "$0")/refine_topics_with_deepseek.py" "$@"
