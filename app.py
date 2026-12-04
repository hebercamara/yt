"""Servidor local de desenvolvimento: serve a página de public/ e a API de functions/.

    python app.py   ->   http://localhost:5000
"""

import os
import sys

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(ROOT, "functions"))

# Carrega variáveis de functions/.env (ex.: YOUTUBE_API_KEY), se existir.
env_file = os.path.join(ROOT, "functions", ".env")
if os.path.exists(env_file):
    with open(env_file, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))

from flask import send_from_directory  # noqa: E402

from main import app  # noqa: E402

PUBLIC = os.path.join(ROOT, "public")


@app.get("/")
def index():
    return send_from_directory(PUBLIC, "index.html")


if __name__ == "__main__":
    app.run(debug=True, port=int(os.environ.get("PORT", 5000)))
