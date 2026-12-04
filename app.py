"""Servidor local: serve a página de public/, a API de functions/ e os downloads
de áudio/vídeo (que só funcionam localmente).

    python app.py      ->   http://localhost:5000   (no navegador)
    python desktop.py  ->   mesma coisa, numa janela de aplicativo
"""

import os
import sys

FROZEN = getattr(sys, "frozen", False)  # rodando como app empacotado (PyInstaller)
ROOT = getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))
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

from urllib.parse import urlparse  # noqa: E402

from flask import jsonify, request, send_from_directory  # noqa: E402

import jobs  # noqa: E402
import media_service  # noqa: E402
import playlist_service  # noqa: E402
import yt_service  # noqa: E402
from main import app  # noqa: E402
from version import VERSION  # noqa: E402

PUBLIC = os.path.join(ROOT, "public")

LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


@app.before_request
def only_this_computer():
    """O servidor só atende o próprio computador. Recusa outro Host (protege
    contra "DNS rebinding") e chamadas vindas de outros sites (Origin)."""
    host = urlparse(f"http://{request.host}").hostname
    if host not in LOCAL_HOSTS:
        return jsonify(error="Acesso permitido só a partir deste computador."), 403
    origin = request.headers.get("Origin")
    if origin and urlparse(origin).hostname not in LOCAL_HOSTS:
        return jsonify(error="Requisição de outro site recusada."), 403
    return None


@app.get("/")
def index():
    return send_from_directory(PUBLIC, "index.html")


@app.get("/favicon.png")
def favicon():
    return send_from_directory(PUBLIC, "favicon.png")


LAST_HEARTBEAT = None  # usado pelo app quando roda no navegador (plano B)


@app.post("/api/heartbeat")
def heartbeat():
    global LAST_HEARTBEAT
    import time

    LAST_HEARTBEAT = time.time()
    return jsonify(ok=True)


@app.get("/api/app-info")
def app_info():
    import yt_dlp.version

    return jsonify(
        version=VERSION,
        yt_dlp=yt_dlp.version.__version__,
        frozen=FROZEN,
        download_dir=str(jobs.default_download_dir()),
    )


def _invalid(exc):
    return jsonify(error=str(exc)), 400


# --- Downloads (áudio ou vídeo) ------------------------------------------------


@app.post("/api/download")
def download():
    """Baixa um vídeo (ou um trecho dele) para Downloads/YouTube, em segundo plano."""
    data = request.get_json(silent=True) or {}
    video_id = yt_service.extract_video_id(data.get("url", ""))
    if not video_id:
        return jsonify(error="Não reconheci esse link ou ID de vídeo do YouTube."), 400
    try:
        job = jobs.start_job(
            [{"id": video_id, "title": data.get("title"), "start": data.get("start"), "end": data.get("end")}],
            fmt=data.get("format") or "mp3",
            quality=str(data.get("quality") or "1080"),
        )
    except media_service.InvalidInput as exc:
        return _invalid(exc)
    return jsonify(job.to_dict())


@app.post("/api/playlist")
def playlist():
    data = request.get_json(silent=True) or {}
    playlist_id = playlist_service.extract_playlist_id(data.get("url", ""))
    if not playlist_id:
        return jsonify(error="Não encontrei uma playlist nesse link (ele precisa ter “list=”)."), 400
    try:
        return jsonify(playlist_service.list_playlist(playlist_id))
    except media_service.MediaError as exc:
        return jsonify(error=str(exc)), 502


@app.post("/api/playlist/download")
def playlist_download():
    data = request.get_json(silent=True) or {}
    try:
        job = jobs.start_job(
            data.get("items") or [],
            fmt=data.get("format") or "mp3",
            quality=str(data.get("quality") or "1080"),
            folder_name=data.get("folder_name") or "playlist",
            skip_existing=True,
        )
    except media_service.InvalidInput as exc:
        return _invalid(exc)
    return jsonify(job.to_dict())


@app.get("/api/jobs/<job_id>")
def job_status(job_id):
    job = jobs.JOBS.get(job_id)
    return jsonify(job.to_dict()) if job else (jsonify(error="Download não encontrado."), 404)


@app.post("/api/jobs/<job_id>/cancel")
def job_cancel(job_id):
    job = jobs.JOBS.get(job_id)
    if not job:
        return jsonify(error="Download não encontrado."), 404
    job.cancelled = True
    return jsonify(job.to_dict())


@app.post("/api/jobs/<job_id>/open-folder")
def job_open_folder(job_id):
    job = jobs.JOBS.get(job_id)
    if not job:
        return jsonify(error="Download não encontrado."), 404
    try:
        jobs.open_folder(job.folder)
    except Exception as exc:
        return jsonify(error=f"Não consegui abrir a pasta: {exc}"), 500
    return jsonify(ok=True)


@app.post("/api/save-text")
def save_text():
    """Salva um texto (ex.: a transcrição) em Downloads/YouTube."""
    data = request.get_json(silent=True) or {}
    text = data.get("text")
    if not isinstance(text, str) or not text:
        return jsonify(error="Nada para salvar."), 400
    name = jobs.safe_name(os.path.splitext(data.get("filename") or "")[0], "transcricao") + ".txt"
    folder = jobs.default_download_dir()
    folder.mkdir(parents=True, exist_ok=True)
    path = jobs.unique_path(folder / name)
    path.write_text(text, encoding="utf-8")
    return jsonify(path=str(path))


@app.post("/api/open-downloads")
def open_downloads():
    try:
        jobs.open_folder(jobs.default_download_dir())
    except Exception as exc:
        return jsonify(error=f"Não consegui abrir a pasta: {exc}"), 500
    return jsonify(ok=True)


# --- Atualização do app -------------------------------------------------------


@app.get("/api/update/check")
def update_check():
    import updater

    return jsonify(updater.check())


@app.post("/api/update/apply")
def update_apply():
    import updater

    try:
        return jsonify(updater.start_apply())
    except updater.UpdateError as exc:
        return jsonify(error=str(exc)), 400


@app.get("/api/update/status")
def update_status():
    import updater

    return jsonify(updater.state)


if __name__ == "__main__":
    # Só escuta em 127.0.0.1 (não fica visível na rede). Debug só se pedido.
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", 5000)), debug=os.environ.get("FLASK_DEBUG") == "1")
