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

import shutil  # noqa: E402
import tempfile  # noqa: E402
import unicodedata  # noqa: E402
from urllib.parse import quote  # noqa: E402

from flask import Response, jsonify, request, send_from_directory  # noqa: E402

import audio_service  # noqa: E402
import yt_service  # noqa: E402
from main import app  # noqa: E402

PUBLIC = os.path.join(ROOT, "public")


@app.get("/")
def index():
    return send_from_directory(PUBLIC, "index.html")


def _fmt_time(seconds: float) -> str:
    seconds = int(seconds)
    h, m, s = seconds // 3600, seconds % 3600 // 60, seconds % 60
    return f"{h}h{m:02d}m{s:02d}s" if h else f"{m}m{s:02d}s"


def _send_and_cleanup(path: str, download_name: str, workdir: str) -> Response:
    """Envia o arquivo em partes e apaga a pasta temporária ao terminar
    (ou se o navegador desistir no meio)."""

    def stream():
        try:
            with open(path, "rb") as f:
                while chunk := f.read(1024 * 1024):
                    yield chunk
        finally:
            shutil.rmtree(workdir, ignore_errors=True)

    ascii_name = unicodedata.normalize("NFKD", download_name).encode("ascii", "ignore").decode()
    ascii_name = ascii_name.replace('"', "").replace("\\", "") or "audio"
    return Response(
        stream(),
        mimetype="application/octet-stream",
        headers={
            "Content-Length": str(os.path.getsize(path)),
            "Content-Disposition": (
                f'attachment; filename="{ascii_name}"; '
                f"filename*=UTF-8''{quote(download_name)}"
            ),
        },
    )


@app.post("/api/audio")
def audio():
    """Baixa o áudio (inteiro ou um trecho) e devolve o arquivo. Só local."""
    data = request.get_json(silent=True) or {}
    video_id = yt_service.extract_video_id(data.get("url", ""))
    if not video_id:
        return jsonify(error="Não reconheci esse link ou ID de vídeo do YouTube."), 400

    fmt = data.get("format") or "mp3"
    workdir = tempfile.mkdtemp(prefix="yt-audio-")
    try:
        path = audio_service.download_audio(
            f"https://www.youtube.com/watch?v={video_id}",
            workdir,
            fmt,
            data.get("start"),
            data.get("end"),
        )
        name, ext = os.path.splitext(os.path.basename(path))
        start = audio_service.parse_time(data.get("start"))
        end = audio_service.parse_time(data.get("end"))
        if start is not None or end is not None:
            end_label = _fmt_time(end) if end is not None else "fim"
            name += f" (corte {_fmt_time(start or 0)}-{end_label})"
        return _send_and_cleanup(path, name + ext, workdir)
    except audio_service.InvalidInput as exc:
        shutil.rmtree(workdir, ignore_errors=True)
        return jsonify(error=str(exc)), 400
    except audio_service.AudioError as exc:
        shutil.rmtree(workdir, ignore_errors=True)
        return jsonify(error=str(exc)), 502
    except Exception:
        shutil.rmtree(workdir, ignore_errors=True)
        app.logger.exception("Erro inesperado ao baixar áudio")
        return jsonify(error="Erro inesperado ao baixar o áudio (veja o terminal)."), 500


if __name__ == "__main__":
    app.run(debug=True, port=int(os.environ.get("PORT", 5000)))
