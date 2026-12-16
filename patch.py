"""
patch_favicon.py — Minimal patch: adds favicon only.

Adds:
  sl_manager/static/favicon.svg
  <link rel="icon"> in sl_manager/templates/index.html
  /favicon.ico route in sl_manager/app.py

Usage:
  python patch_favicon.py
"""

import os
import re

FAVICON_PATH = os.path.join("sl_manager", "static", "favicon.svg")
TEMPLATE_PATH = os.path.join("sl_manager", "templates", "index.html")
APP_PATH = os.path.join("sl_manager", "app.py")

FAVICON_SVG = '''<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">
  <rect width="64" height="64" rx="14" fill="#0f1115"/>
  <text x="32" y="44" font-family="system-ui, sans-serif" font-size="34"
        font-weight="700" text-anchor="middle" fill="#4f8cff">K</text>
</svg>
'''

LINK_TAG = '    <link rel="icon" type="image/svg+xml" href="{{ url_for(\'static\', filename=\'favicon.svg\') }}">\n'

FAVICON_ROUTE = '''

@app.route("/favicon.ico")
def favicon():
    return send_from_directory(
        os.path.join(app.root_path, "static"),
        "favicon.svg",
        mimetype="image/svg+xml",
    )
'''


def write_static():
    os.makedirs(os.path.dirname(FAVICON_PATH), exist_ok=True)
    with open(FAVICON_PATH, "w", encoding="utf-8") as f:
        f.write(FAVICON_SVG)
    print(f"  wrote: {FAVICON_PATH}")


def patch_template():
    with open(TEMPLATE_PATH, "r", encoding="utf-8") as f:
        html = f.read()

    if "favicon.svg" in html:
        print("  template already has favicon link")
        return

    # Insert after <title>...</title>
    m = re.search(r"(<title>.*?</title>\s*\n)", html)
    if not m:
        print("  WARN: <title> not found; appending link to <head>")
        html = html.replace("</head>", LINK_TAG + "</head>", 1)
    else:
        html = html[:m.end()] + LINK_TAG + html[m.end():]

    with open(TEMPLATE_PATH, "w", encoding="utf-8") as f:
        f.write(html)
    print(f"  patched: {TEMPLATE_PATH}")


def patch_app():
    with open(APP_PATH, "r", encoding="utf-8") as f:
        src = f.read()

    if "def favicon(" in src:
        print("  app already has /favicon.ico route")
        return

    # Ensure send_from_directory is imported
    if "send_from_directory" not in src:
        src = re.sub(
            r"from flask import \(([^)]*)\)",
            lambda m: f"from flask import ({m.group(1).rstrip()}, send_from_directory\n)",
            src,
            count=1,
            flags=re.DOTALL,
        )
        if "send_from_directory" not in src:  # fallback: non-parenthesized import
            src = re.sub(
                r"^from flask import (.+)$",
                r"from flask import \1, send_from_directory",
                src,
                count=1,
                flags=re.MULTILINE,
            )

    # Insert route right before the first @app.route
    idx = src.find("@app.route")
    if idx == -1:
        print("  WARN: no @app.route found; appending route at end")
        src = src.rstrip() + FAVICON_ROUTE + "\n"
    else:
        src = src[:idx] + FAVICON_ROUTE.lstrip("\n") + "\n\n" + src[idx:]

    with open(APP_PATH, "w", encoding="utf-8") as f:
        f.write(src)
    print(f"  patched: {APP_PATH}")


def main():
    if not os.path.isfile(TEMPLATE_PATH) or not os.path.isfile(APP_PATH):
        raise SystemExit("Run from KingMail project root (sl_manager/ not found).")

    print("Adding favicon...")
    write_static()
    patch_template()
    patch_app()
    print("\nDone. Restart: python run.py  (or redeploy on Vercel)")


if __name__ == "__main__":
    main()