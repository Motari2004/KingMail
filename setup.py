import os
import sys
from setuptools import setup, find_packages

PROJECT = "simplelogin-manager"

# ---------------------------------------------------------------------------
# 1. If executed directly (python setup.py), scaffold the project
# ---------------------------------------------------------------------------
def scaffold():
    files = {}

    files["requirements.txt"] = """Flask>=2.0
simplelogin-client>=0.1.0
"""

    files["run.py"] = '''from sl_manager.app import app

if __name__ == "__main__":
    app.run(debug=True, port=5000)
'''

    files["sl_manager/__init__.py"] = ""

    files["sl_manager/app.py"] = '''import os
from flask import Flask, render_template, request, redirect, url_for, flash
from simplelogin import SimpleLoginClient

app = Flask(__name__)
app.secret_key = os.environ.get("FLASK_SECRET", "dev-secret-change-me")

API_KEY = os.environ.get("SIMPLELOGIN_API_KEY", "")

def get_client():
    if not API_KEY:
        raise RuntimeError("SIMPLELOGIN_API_KEY environment variable not set")
    return SimpleLoginClient(API_KEY)

@app.route("/")
def index():
    client = get_client()
    aliases = client.list_aliases() or []
    return render_template("index.html", aliases=aliases)

@app.route("/create-random", methods=["POST"])
def create_random():
    client = get_client()
    note = request.form.get("note", "").strip() or "Created from web UI"
    alias = client.create_random_alias(note=note)
    if alias:
        flash(f"Created alias: {alias['email']}")
    else:
        flash("Creation failed, please check API Key or quota")
    return redirect(url_for("index"))

def main():
    app.run(host="127.0.0.1", port=5000)

if __name__ == "__main__":
    main()
'''

    files["sl_manager/templates/index.html"] = '''<!doctype html>
<html lang="en">
<head>
    <meta charset="utf-8">
    <title>SimpleLogin Manager</title>
    <style>
        body { font-family: system-ui, sans-serif; max-width: 720px; margin: 40px auto; padding: 0 16px; }
        .alias { padding: 8px; border-bottom: 1px solid #eee; }
        .flash { background: #e8f5e9; padding: 8px; margin-bottom: 16px; border-radius: 4px; }
        form { margin-bottom: 24px; }
        input, button { padding: 8px; font-size: 14px; }
    </style>
</head>
<body>
    <h1>SimpleLogin Aliases</h1>
    {% with messages = get_flashed_messages() %}
      {% if messages %}
        {% for msg in messages %}<div class="flash">{{ msg }}</div>{% endfor %}
      {% endif %}
    {% endwith %}
    <form action="{{ url_for('create_random') }}" method="post">
        <input type="text" name="note" placeholder="Note (optional)" />
        <button type="submit">Create Random Alias</button>
    </form>
    {% if aliases %}
        {% for a in aliases %}<div class="alias">{{ a.email }}</div>{% endfor %}
    {% else %}
        <p>No aliases yet.</p>
    {% endif %}
</body>
</html>
'''

    # Create directories and write files
    for path, content in files.items():
        directory = os.path.dirname(path)
        if directory:
            os.makedirs(directory, exist_ok=True)
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)
        print(f"  created: {path}")
    print(f"\\nProject scaffolded in: {os.getcwd()}")


if __name__ == "__main__" and len(sys.argv) == 1:
    print("Scaffolding project structure...")
    scaffold()
    sys.exit(0)


# ---------------------------------------------------------------------------
# 2. Normal setup.py for pip install -e .
# ---------------------------------------------------------------------------
setup(
    name=PROJECT,
    version="0.1.0",
    packages=find_packages(),
    include_package_data=True,
    package_data={"sl_manager": ["templates/*.html"]},
    install_requires=["Flask>=2.0", "simplelogin-client>=0.1.0"],
    entry_points={
        "console_scripts": [
            "sl-manager = sl_manager.app:main",
        ],
    },
    python_requires=">=3.8",
)