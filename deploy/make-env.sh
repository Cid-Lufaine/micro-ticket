#!/usr/bin/env bash
# Creates .env from .env.example, replacing every change-me with a random 40-character value
# (letters and digits only: the passwords go inside URLs). Does nothing if .env already exists.
# Usage (Linux, Mac or Git Bash): bash deploy/make-env.sh
set -euo pipefail
cd "$(dirname "$0")/.."
if [ -f .env ]; then
  echo ".env already exists: left untouched."
  exit 0
fi
random() { LC_ALL=C tr -dc 'A-Za-z0-9' </dev/urandom | head -c 40; }
while IFS= read -r line || [ -n "$line" ]; do
  if [[ "$line" =~ ^([A-Z_]+)=change-me ]]; then
    printf '%s=%s\n' "${BASH_REMATCH[1]}" "$(random)"
  else
    printf '%s\n' "$line"
  fi
done < .env.example > .env
echo ".env created with random secrets."
