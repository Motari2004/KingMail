import os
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
