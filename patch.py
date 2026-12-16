"""
patch.py — Full in-place update for KingMail (Neon PostgreSQL backend).

Rewrites:
  requirements.txt
  Procfile
  .gitignore
  run.py
  api/index.py
  sl_manager/app.py
  sl_manager/templates/index.html

Usage:
  python patch.py            # apply
  python patch.py --dry-run  # show what would change
  python patch.py --restore  # restore from .bak files created on last run
"""

import os
import sys
import shutil
import argparse

FILES = {}

# ---------------------------------------------------------------------------
# requirements.txt
# ---------------------------------------------------------------------------
FILES["requirements.txt"] = """Flask>=2.0
requests>=2.28
python-dotenv>=1.0
gunicorn>=21.0
psycopg2-binary>=2.9
"""

# ---------------------------------------------------------------------------
# Procfile  (used by Railway/Render; Vercel ignores it)
# ---------------------------------------------------------------------------
FILES["Procfile"] = """web: gunicorn app:app --bind 0.0.0.0:$PORT
"""

# ---------------------------------------------------------------------------
# .gitignore
# ---------------------------------------------------------------------------
FILES[".gitignore"] = """.env
accounts.json
__pycache__/
*.pyc
*.egg-info/
.venv/
venv/
.vercel/
"""

# ---------------------------------------------------------------------------
# run.py  (dev only)
# ---------------------------------------------------------------------------
FILES["run.py"] = '''from dotenv import load_dotenv
load_dotenv()

from sl_manager.app import app, PORT

if __name__ == "__main__":
    # Development only. In production use:
    #   gunicorn app:app --bind 0.0.0.0:$PORT
    app.run(host="0.0.0.0", port=PORT)
'''

# ---------------------------------------------------------------------------
# api/index.py  (Vercel serverless entrypoint)
# ---------------------------------------------------------------------------
FILES["api/index.py"] = '''from sl_manager.app import app

# Vercel's Python runtime loads `app` as the WSGI callable.
'''

# ---------------------------------------------------------------------------
# sl_manager/app.py  (Neon PostgreSQL account store)
# ---------------------------------------------------------------------------
FILES["sl_manager/app.py"] = r'''import os
import secrets
import requests
import psycopg2
from psycopg2.extras import RealDictCursor
from dotenv import load_dotenv
from flask import (
    Flask, render_template, request, redirect, url_for,
    flash, jsonify, session
)

load_dotenv()

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET") or secrets.token_hex(32)

PORT = int(os.environ.get("PORT", "10000"))
BASE = "https://app.simplelogin.io/api"

# ---------------------------------------------------------------------------
# Neon PostgreSQL account store
# ---------------------------------------------------------------------------
DATABASE_URL = os.environ.get("DATABASE_URL")


def get_db():
    if not DATABASE_URL:
        raise RuntimeError("DATABASE_URL environment variable not set")
    return psycopg2.connect(DATABASE_URL, cursor_factory=RealDictCursor)


def init_db():
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS accounts (
                    name TEXT PRIMARY KEY,
                    key  TEXT NOT NULL
                )
                """
            )
        conn.commit()


def _load_accounts():
    try:
        with get_db() as conn:
            with conn.cursor() as cur:
                cur.execute("SELECT name, key FROM accounts ORDER BY name")
                return [dict(row) for row in cur.fetchall()]
    except Exception:
        return []


def _upsert_account(name, key):
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO accounts (name, key) VALUES (%s, %s)
                ON CONFLICT (name) DO UPDATE SET key = EXCLUDED.key
                """,
                (name, key),
            )
        conn.commit()


def _delete_account(name):
    with get_db() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM accounts WHERE name = %s", (name,))
        conn.commit()


def reload_accounts():
    global ACCOUNTS
    ACCOUNTS = _load_accounts()
    return ACCOUNTS


# Initialize the table and load accounts at import time.
try:
    init_db()
except Exception as _e:
    print(f"[KingMail] init_db skipped: {_e}")

ACCOUNTS = _load_accounts()


def active_account():
    if not ACCOUNTS:
        raise RuntimeError(
            "No accounts configured. Add one from the Accounts panel in the dashboard."
        )
    name = session.get("active_account")
    for acc in ACCOUNTS:
        if acc["name"] == name:
            return acc
    return ACCOUNTS[0]


def headers():
    return {
        "Authentication": active_account()["key"],
        "Content-Type": "application/json",
    }


# ---------------------------------------------------------------------------
# SimpleLogin API helpers
# ---------------------------------------------------------------------------
def _check(r, path):
    if r.status_code >= 400:
        try:
            detail = r.json()
        except Exception:
            detail = r.text
        raise RuntimeError(f"{r.status_code} {r.reason} on {path}: {detail}")


def api_get(path, params=None):
    r = requests.get(f"{BASE}{path}", headers=headers(), params=params, timeout=20)
    _check(r, path)
    return r.json()


def api_post(path, json_body=None):
    r = requests.post(f"{BASE}{path}", headers=headers(),
                      json=json_body or {}, timeout=20)
    _check(r, path)
    return r.json() if r.content else {}


def api_patch(path, json_body=None):
    r = requests.patch(f"{BASE}{path}", headers=headers(),
                       json=json_body or {}, timeout=20)
    _check(r, path)
    return r.json() if r.content else {}


def api_delete(path):
    r = requests.delete(f"{BASE}{path}", headers=headers(), timeout=20)
    _check(r, path)
    return r.json() if r.content else {}


def fetch_all_aliases():
    all_aliases, page_id = [], 0
    while True:
        data = api_get("/v2/aliases", params={"page_id": page_id})
        batch = data.get("aliases", [])
        if not batch:
            break
        all_aliases.extend(batch)
        page_id += 1
        if page_id > 100:
            break
    return all_aliases


# ---------------------------------------------------------------------------
# Account management routes
# ---------------------------------------------------------------------------
@app.route("/accounts/add", methods=["POST"])
def add_account():
    name = request.form.get("name", "").strip()
    key = request.form.get("key", "").strip()
    if not name or not key:
        flash("Error: account name and API key are required")
        return redirect(url_for("index"))
    try:
        _upsert_account(name, key)
        reload_accounts()
        session["active_account"] = name
        flash(f"Account saved: {name}")
    except Exception as e:
        flash(f"Error: {e}")
    return redirect(url_for("index"))


@app.route("/accounts/delete/<name>", methods=["POST"])
def delete_account(name):
    try:
        _delete_account(name)
        reload_accounts()
        if session.get("active_account") == name:
            session.pop("active_account", None)
        flash(f"Account deleted: {name}")
    except Exception as e:
        flash(f"Error: {e}")
    return redirect(url_for("index"))


@app.route("/switch/<name>", methods=["GET", "POST"])
def switch_account(name):
    if any(a["name"] == name for a in ACCOUNTS):
        session["active_account"] = name
        flash(f"Switched to account: {name}")
    else:
        flash(f"Error: unknown account: {name}")
    return redirect(url_for("index"))


# ---------------------------------------------------------------------------
# Dashboard
# ---------------------------------------------------------------------------
@app.route("/")
def index():
    error = None
    aliases, mailboxes = [], []
    try:
        aliases = fetch_all_aliases()
        mailboxes = api_get("/v2/mailboxes").get("mailboxes", [])
    except Exception as e:
        error = str(e)
    return render_template(
        "index.html",
        aliases=aliases,
        mailboxes=mailboxes,
        error=error,
        accounts=[a["name"] for a in ACCOUNTS],
        active=active_account()["name"] if ACCOUNTS else None,
    )


@app.route("/create-random", methods=["POST"])
def create_random():
    note = request.form.get("note", "").strip()
    try:
        api_post("/alias/random/new", {"note": note} if note else {})
        flash("Random alias created")
    except Exception as e:
        flash(f"Error: {e}")
    return redirect(url_for("index"))


@app.route("/create-custom", methods=["POST"])
def create_custom():
    prefix = request.form.get("prefix", "").strip()
    mailbox_id = request.form.get("mailbox_id", "").strip()
    note = request.form.get("note", "").strip()
    if not prefix or not mailbox_id:
        flash("Error: prefix and mailbox are required")
        return redirect(url_for("index"))
    try:
        opts = api_get("/v5/alias/options")
        suffixes = opts.get("suffixes", [])
        if not suffixes:
            raise RuntimeError("No suffix available")
        signed_suffix = suffixes[0].get("signed_suffix") or suffixes[0]
        body = {
            "alias_prefix": prefix,
            "signed_suffix": signed_suffix,
            "mailbox_ids": [int(mailbox_id)],
        }
        if note:
            body["note"] = note
        api_post("/v3/alias/custom/new", body)
        flash(f"Alias created: {prefix}")
    except Exception as e:
        flash(f"Error: {e}")
    return redirect(url_for("index"))


@app.route("/toggle/<int:alias_id>", methods=["POST"])
def toggle_alias(alias_id):
    try:
        api_post(f"/aliases/{alias_id}/toggle")
        flash("Alias toggled")
    except Exception as e:
        flash(f"Error: {e}")
    return redirect(url_for("index"))


@app.route("/update/<int:alias_id>", methods=["POST"])
def update_alias(alias_id):
    note = request.form.get("note", "").strip()
    if not note:
        flash("Nothing to update")
        return redirect(url_for("index"))
    try:
        api_patch(f"/aliases/{alias_id}", {"note": note})
        flash("Alias updated")
    except Exception as e:
        flash(f"Error: {e}")
    return redirect(url_for("index"))


@app.route("/delete/<int:alias_id>", methods=["POST"])
def delete_alias(alias_id):
    try:
        api_delete(f"/aliases/{alias_id}")
        flash("Alias deleted")
    except Exception as e:
        flash(f"Error: {e}")
    return redirect(url_for("index"))


@app.route("/activities/<int:alias_id>")
def alias_activities(alias_id):
    try:
        return jsonify(api_get(f"/aliases/{alias_id}/activities"))
    except Exception as e:
        return jsonify({"error": str(e)}), 500


@app.route("/contacts/<int:alias_id>")
def alias_contacts(alias_id):
    try:
        return jsonify(api_get(f"/aliases/{alias_id}/contacts"))
    except Exception as e:
        return jsonify({"error": str(e)}), 500


def main():
    app.run(host="0.0.0.0", port=PORT)


if __name__ == "__main__":
    main()
'''

# ---------------------------------------------------------------------------
# sl_manager/templates/index.html
# ---------------------------------------------------------------------------
FILES["sl_manager/templates/index.html"] = r'''<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>KingMail</title>
<style>
  :root { --bg:#0f1115; --card:#171a21; --card2:#1e222b; --border:#2a2f3a; --text:#e6e8ee; --muted:#8a93a6; --accent:#4f8cff; --ok:#2ecc71; --warn:#f39c12; --danger:#e74c3c; }
  *{box-sizing:border-box} body{margin:0;font-family:system-ui,sans-serif;background:var(--bg);color:var(--text)}
  .wrap{max-width:960px;margin:0 auto;padding:32px 20px 80px}
  header{display:flex;justify-content:space-between;align-items:center;margin-bottom:24px}
  .logo{font-size:22px;font-weight:700}.logo span{color:var(--accent)}
  .panel{background:var(--card);border:1px solid var(--border);border-radius:12px;padding:18px;margin-bottom:18px}
  .row{display:flex;gap:10px;flex-wrap:wrap;align-items:center}
  input,select{background:var(--card2);border:1px solid var(--border);color:var(--text);padding:9px 12px;border-radius:8px;font-size:13px;outline:none}
  input:focus,select:focus{border-color:var(--accent)}
  button{background:var(--accent);color:#fff;border:none;padding:9px 16px;border-radius:8px;font-size:13px;font-weight:600;cursor:pointer}
  button:hover{opacity:.85}
  button.ghost{background:transparent;border:1px solid var(--border);color:var(--text)}
  button.small{padding:5px 9px;font-size:11px;border-radius:6px}
  button.danger{background:transparent;border:1px solid var(--danger);color:var(--danger)}
  button.danger:hover{background:var(--danger);color:#fff}
  .flash{padding:11px 14px;border-radius:8px;margin-bottom:12px;font-size:13px;background:rgba(79,140,255,.12);border:1px solid rgba(79,140,255,.35)}
  .flash.err{background:rgba(231,76,60,.12);border-color:rgba(231,76,60,.4)}
  .alias{display:flex;justify-content:space-between;align-items:center;gap:8px;padding:12px;border:1px solid var(--border);border-radius:8px;background:var(--card2);margin-bottom:8px;flex-wrap:wrap}
  .email{font-family:ui-monospace,monospace;font-size:13px;word-break:break-all}
  .meta{color:var(--muted);font-size:11px;margin-top:3px}
  .badge{font-size:10px;padding:1px 7px;border-radius:99px;margin-left:6px}
  .badge.on{background:rgba(46,204,113,.15);color:var(--ok)}
  .badge.off{background:rgba(243,156,18,.15);color:var(--warn)}
  .actions{display:flex;gap:6px;flex-shrink:0;flex-wrap:wrap}
  .toast{position:fixed;bottom:24px;left:50%;transform:translateX(-50%) translateY(80px);background:var(--card2);border:1px solid var(--border);padding:9px 16px;border-radius:8px;font-size:12px;opacity:0;transition:.25s;pointer-events:none}
  .toast.show{opacity:1;transform:translateX(-50%) translateY(0)}
  .section-title{font-size:13px;font-weight:600;color:var(--muted);margin-bottom:10px;text-transform:uppercase;letter-spacing:.05em}
</style>
</head>
<body>
<div class="wrap">
  <header>
    <div class="logo">King<span>Mail</span></div>
    <div style="color:var(--muted);font-size:13px">{{ aliases|length }} aliases</div>
  </header>

  <!-- ACCOUNT SWITCHER START -->
  <div id="account-switcher" style="display:flex;align-items:center;justify-content:space-between;margin-bottom:12px;padding:0 4px">
    <div style="display:flex;align-items:center;gap:6px">
      <span style="font-size:12px;font-weight:600;color:var(--muted);text-transform:uppercase;letter-spacing:.05em">Account</span>
      <select id="acct-select"
              style="background:var(--card2);border:1px solid var(--border);color:var(--text);
                     padding:6px 10px;border-radius:6px;font-size:12px;min-width:140px">
        {% for name in accounts %}
          <option value="{{ name }}" {% if name == active %}selected{% endif %}>{{ name }}</option>
        {% endfor %}
      </select>
    </div>
    <div class="meta" style="font-size:11px;color:var(--muted)">
      Active: <strong>{{ active or 'none' }}</strong> · {{ aliases|length }} alias(es)
    </div>
  </div>
  <script>
    document.getElementById('acct-select').addEventListener('change', function () {
      window.location.href = '/switch/' + encodeURIComponent(this.value);
    });
  </script>
  <!-- ACCOUNT SWITCHER END -->

  {% for msg in get_flashed_messages() %}
    <div class="flash {{ 'err' if 'Error' in msg else '' }}">{{ msg }}</div>
  {% endfor %}
  {% if error %}<div class="flash err">{{ error }}</div>{% endif %}

  <!-- Accounts management -->
  <div class="panel">
    <div class="section-title">Accounts</div>
    <form action="{{ url_for('add_account') }}" method="post" class="row" style="margin-bottom:10px">
      <input name="name" placeholder="Account name" style="width:180px">
      <input name="key" placeholder="SimpleLogin API key" style="flex:1" type="password" autocomplete="off">
      <button type="submit">+ Add Account</button>
    </form>
    {% if accounts %}
      {% for name in accounts %}
      <div class="alias" style="margin-bottom:6px">
        <div class="email">{{ name }}{% if name == active %}<span class="badge on">active</span>{% endif %}</div>
        <div class="actions">
          {% if name != active %}
          <form action="{{ url_for('switch_account', name=name) }}" method="post" style="display:inline">
            <button class="ghost small" type="submit">Switch</button>
          </form>
          {% endif %}
          <form action="{{ url_for('delete_account', name=name) }}" method="post" style="display:inline"
                onsubmit="return confirm('Delete account {{ name }}?')">
            <button class="danger small" type="submit">Delete</button>
          </form>
        </div>
      </div>
      {% endfor %}
    {% else %}
      <div class="meta">No accounts yet. Add one above.</div>
    {% endif %}
  </div>

  <!-- Create Random -->
  <div class="panel">
    <div class="section-title">Create Random Alias</div>
    <form action="{{ url_for('create_random') }}" method="post" class="row">
      <input name="note" placeholder="Note (optional)" style="flex:1">
      <button type="submit">+ Random</button>
    </form>
  </div>

  <!-- Create Custom -->
  {% if mailboxes %}
  <div class="panel">
    <div class="section-title">Create Custom Alias</div>
    <form action="{{ url_for('create_custom') }}" method="post" class="row">
      <input name="prefix" placeholder="prefix" style="width:140px">
      <select name="mailbox_id" style="width:200px">
        {% for m in mailboxes %}
        <option value="{{ m.id }}">{{ m.email }}</option>
        {% endfor %}
      </select>
      <input name="note" placeholder="Note (optional)" style="flex:1">
      <button type="submit">+ Custom</button>
    </form>
  </div>
  {% endif %}

  <!-- Alias List -->
  {% if aliases %}
  <div class="panel">
    <div class="section-title">Your Aliases</div>
    {% for a in aliases %}
    <div class="alias">
      <div style="min-width:0">
        <div class="email">
          {{ a.email }}
          {% if a.enabled %}<span class="badge on">active</span>{% else %}<span class="badge off">disabled</span>{% endif %}
        </div>
        <div class="meta">
          {{ a.note or 'no note' }}
          {% if a.created_at %} · {{ a.created_at[:10] }}{% endif %}
          {% if a.nb_forward %} · {{ a.nb_forward }} forwarded{% endif %}
        </div>
      </div>
      <div class="actions">
        <button class="ghost small" onclick="copyText('{{ a.email }}')">Copy</button>
        <button class="ghost small js-edit"
                data-id="{{ a.id }}"
                data-note="{{ a.note or '' }}"
                data-name="{{ a.name or '' }}">Edit</button>
        <form action="{{ url_for('toggle_alias', alias_id=a.id) }}" method="post" style="display:inline">
          <button class="ghost small" type="submit">{{ 'Disable' if a.enabled else 'Enable' }}</button>
        </form>
        <form action="{{ url_for('delete_alias', alias_id=a.id) }}" method="post" style="display:inline"
              onsubmit="return confirm('Delete {{ a.email }}?')">
          <button class="danger small" type="submit">Delete</button>
        </form>
      </div>
    </div>
    {% endfor %}
  </div>
  {% else %}
  <div class="panel" style="text-align:center;color:var(--muted);padding:40px">No aliases yet.</div>
  {% endif %}
</div>

<div class="toast" id="toast"></div>

<script>
  function copyText(t) {
    navigator.clipboard.writeText(t)
      .then(() => toast('Copied: ' + t))
      .catch(() => toast('Copy failed'));
  }

  let timer;
  function toast(m) {
    const el = document.getElementById('toast');
    if (!el) return;
    el.textContent = m;
    el.classList.add('show');
    clearTimeout(timer);
    timer = setTimeout(() => el.classList.remove('show'), 2000);
  }

  document.addEventListener('click', function (e) {
    const btn = e.target.closest('.js-edit');
    if (!btn) return;
    e.preventDefault();

    const id = btn.dataset.id;
    const newNote = prompt('Note:', btn.dataset.note || '');
    if (newNote === null) return;

    const f = document.createElement('form');
    f.method = 'POST';
    f.action = '/update/' + id;
    for (const [k, v] of [['note', newNote]]) {
      const i = document.createElement('input');
      i.type = 'hidden';
      i.name = k;
      i.value = v;
      f.appendChild(i);
    }
    document.body.appendChild(f);
    f.submit();
  });
</script>
</body>
</html>
'''


# ---------------------------------------------------------------------------
# Runner
# ---------------------------------------------------------------------------
def backup(path):
    if os.path.isfile(path):
        shutil.copy2(path, path + ".bak")


def restore():
    restored = 0
    for path in FILES:
        bak = path + ".bak"
        if os.path.isfile(bak):
            shutil.copy2(bak, path)
            print(f"  restored: {path}")
            restored += 1
    if not restored:
        print("No .bak files found.")
    else:
        print(f"\nRestored {restored} file(s).")


def apply(dry_run=False):
    changed, unchanged = [], []
    for path, content in FILES.items():
        directory = os.path.dirname(path)
        if directory:
            os.makedirs(directory, exist_ok=True)

        current = None
        if os.path.isfile(path):
            with open(path, "r", encoding="utf-8") as f:
                current = f.read()

        if current == content:
            unchanged.append(path)
            continue

        changed.append(path)
        if dry_run:
            print(f"  would update: {path}")
        else:
            backup(path)
            with open(path, "w", encoding="utf-8") as f:
                f.write(content)
            print(f"  updated: {path}")

    print()
    if dry_run:
        print(f"Dry run: {len(changed)} would change, {len(unchanged)} already up to date.")
    else:
        print(f"Done. {len(changed)} updated, {len(unchanged)} already up to date.")
        if changed:
            print("\nNext steps:")
            print("  1. pip install -r requirements.txt")
            print("  2. Add DATABASE_URL (Neon) and FLASK_SECRET to env / Vercel")
            print("  3. python run.py                       (dev)")
            print("  4. gunicorn app:app --bind 0.0.0.0:$PORT   (Railway/Render)")
            print("  5. Vercel: deploy repo as-is (api/index.py is the entrypoint)")
            print("  6. Add accounts via the dashboard Accounts panel.")


def main():
    ap = argparse.ArgumentParser(description="Full in-place update for KingMail.")
    ap.add_argument("--dry-run", action="store_true", help="show changes without writing")
    ap.add_argument("--restore", action="store_true", help="restore from .bak files")
    args = ap.parse_args()

    if args.restore:
        restore()
        return

    print("Patching KingMail project (Neon PostgreSQL backend)...")
    apply(dry_run=args.dry_run)


if __name__ == "__main__":
    main()