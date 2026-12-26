# Source before running any D-One skill:  source ./env.sh
# Holds NO secrets. Inject Odoo / Netlify tokens in the environment, never in files.

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" && pwd)"
export DSM_ROOT="$ROOT"
export DSM_BOX="${DSM_BOX:-$ROOT}"

# Prefer a local venv when present; otherwise fall back to system python3.
if [ -x "$ROOT/venv/bin/python" ]; then
  export PY="$ROOT/venv/bin/python"
elif [ -x "$ROOT/.venv/bin/python" ]; then
  export PY="$ROOT/.venv/bin/python"
else
  export PY="$(command -v python3)"
fi

export ODOO_URL="${ODOO_URL:-https://d-one.odoo.com}"
export ODOO_DB="${ODOO_DB:-d-one}"
export ODOO_LOGIN="${ODOO_LOGIN:-${ODOO_USER:-}}"
export ODOO_USER="${ODOO_USER:-${ODOO_LOGIN:-}}"
# Scripts accept ODOO_KEY, ODOO_API_KEY, or ODOO_API_KEY_2 (login must match the key's user).
if [ -z "${ODOO_KEY:-}" ]; then
  if [ -n "${ODOO_API_KEY:-}" ]; then
    export ODOO_KEY="$ODOO_API_KEY"
  elif [ -n "${ODOO_API_KEY_2:-}" ]; then
    export ODOO_KEY="$ODOO_API_KEY_2"
  fi
fi

export DSM_OUT="${DSM_OUT:-$ROOT/out}"
mkdir -p "$DSM_OUT"

# Approval gates (leave unset; set to 1 only for the single command Darren approved):
#   DSM_ODOO_WRITE_APPROVED=1   any Odoo write (call-out create/plan, import_to_odoo, create_products, link_po apply)
#   DSM_PUBLISH_APPROVED=1      any proposal publish (needs NETLIFY_TOKEN until proposals.d-one.co.za hosting is live)
unset DSM_ODOO_WRITE_APPROVED DSM_PUBLISH_APPROVED
