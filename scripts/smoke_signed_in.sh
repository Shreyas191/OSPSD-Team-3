#!/usr/bin/env bash
# The signed-in smoke check (#113, docs/rollout.md section 3), run by each deploy script
# before it moves traffic:
#
#   scripts/smoke_signed_in.sh <env> <project> --api <API URL> [--agent <URL>] [--web <URL>]
#
# It reads the smoke user's session from Secret Manager (smoke-session-<env>, readable only by
# the deployer) into the environment of scripts/smoke_check.py, never onto the command line or
# into the log. Until that secret has a version, it prints a warning and lets the deploy go on.
# Any other error reading it (a lost permission, say) fails, so the check can't stop running
# without anyone noticing. A failed step exits 1, which stops the deploy before traffic moves.
set -euo pipefail

env="${1:?environment: test or demo}"
project="${2:?project}"
shift 2

errors="$(mktemp)"
trap 'rm -f "${errors}"' EXIT
if ! session="$(gcloud secrets versions access latest --secret="smoke-session-${env}" \
    --project="${project}" 2>"${errors}")"; then
  if grep -q 'NOT_FOUND' "${errors}"; then
    echo "warning: no smoke session in smoke-session-${env}; skipped the signed-in smoke check"
    exit 0
  fi
  echo "error: couldn't read smoke-session-${env}, so the signed-in smoke check can't run:" >&2
  sed 's/^/  /' "${errors}" >&2  # gcloud's message only; the secret was not read
  echo "If smoke-session-${env} or the deployer's access to it doesn't exist yet, apply infra/smoke.tf (docs/rollout.md, section 3)." >&2
  exit 1
fi
if [ -z "${session}" ]; then
  echo "warning: smoke-session-${env} is empty; skipped the signed-in smoke check"
  exit 0
fi
echo "== Signed-in smoke check (as the smoke user)"
SMOKE_SESSION="${session}" uv run --no-project --with httpx python scripts/smoke_check.py "$@"
