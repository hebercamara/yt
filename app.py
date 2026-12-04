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
import playlist_service  # noqa: E402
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


# --- Playlists ---------------------------------------------------------------


@app.post("/api/playlist")
def playlist():
    data = request.get_json(silent=True) or {}
    playlist_id = playlist_service.extract_playlist_id(data.get("url", ""))
    if not playlist_id:
        return jsonify(error="Não encontrei uma playlist nesse link (ele precisa ter “list=”)."), 400
    try:
        return jsonify(playlist_service.list_playlist(playlist_id))
    except audio_service.AudioError as exc:
        return jsonify(error=str(exc)), 502


@app.post("/api/playlist/download")
def playlist_download():
    data = request.get_json(silent=True) or {}
    try:
        job = playlist_service.start_job(
            data.get("items") or [], data.get("format") or "mp3", data.get("folder_name") or "playlist"
        )
    except audio_service.InvalidInput as exc:
        return jsonify(error=str(exc)), 400
    return jsonify(job.to_dict())


@app.get("/api/jobs/<job_id>")
def job_status(job_id):
    job = playlist_service.JOBS.get(job_id)
    return jsonify(job.to_dict()) if job else (jsonify(error="Download não encontrado."), 404)


@app.post("/api/jobs/<job_id>/cancel")
def job_cancel(job_id):
    job = playlist_service.JOBS.get(job_id)
    if not job:
        return jsonify(error="Download não encontrado."), 404
    job.cancelled = True
    return jsonify(job.to_dict())


@app.post("/api/jobs/<job_id>/open-folder")
def job_open_folder(job_id):
    job = playlist_service.JOBS.get(job_id)
    if not job:
        return jsonify(error="Download não encontrado."), 404
    try:
        playlist_service.open_folder(job.folder)
    except Exception as exc:
        return jsonify(error=f"Não consegui abrir a pasta: {exc}"), 500
    return jsonify(ok=True)


if __name__ == "__main__":
    app.run(debug=True, port=int(os.environ.get("PORT", 5000)))
