"""Playlists: listar os vídeos e baixar o áudio de vários deles para uma pasta,
em segundo plano, com progresso por vídeo. Só para uso local."""

import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import yt_dlp
from yt_dlp.utils import sanitize_filename

import audio_service

PLAYLIST_ID_RE = re.compile(r"^(PL|OL|UU|FL|LL|RD|OLAK5uy_)[A-Za-z0-9_-]{8,}$")
VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
UNAVAILABLE_TITLES = {"[Private video]", "[Deleted video]", "[Vídeo privado]", "[Vídeo excluído]"}


def extract_playlist_id(value: str) -> str | None:
    """Aceita um link com `list=` ou o próprio ID da playlist."""
    value = (value or "").strip()
    if PLAYLIST_ID_RE.match(value):
        return value
    try:
        query = parse_qs(urlparse(value if "://" in value else "https://" + value).query)
    except ValueError:
        return None
    ids = query.get("list")
    return ids[0] if ids and re.fullmatch(r"[A-Za-z0-9_-]{10,}", ids[0]) else None


def default_download_dir() -> Path:
    """Pasta base dos downloads: AUDIO_DIR, se definida; senão Downloads/YouTube."""
    if env := os.environ.get("AUDIO_DIR"):
        return Path(env).expanduser()
    downloads = Path.home() / "Downloads"
    return (downloads if downloads.is_dir() else Path.home()) / "YouTube"


def safe_name(name: str, fallback: str = "playlist") -> str:
    # sanitize_filename troca caracteres proibidos; o Windows também não aceita
    # nomes terminados em ponto ou espaço.
    return sanitize_filename(name or "", restricted=False).strip().rstrip(" .")[:120] or fallback


def list_playlist(playlist_id: str) -> dict:
    """Lista os vídeos da playlist, sem baixar nada."""
    opts = {"extract_flat": "in_playlist", "skip_download": True, "quiet": True, "no_warnings": True}
    if runtimes := audio_service._js_runtimes():
        opts["js_runtimes"] = runtimes
    url = f"https://www.youtube.com/playlist?list={playlist_id}"
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except yt_dlp.utils.DownloadError as exc:
        message = re.sub(r"^ERROR:\s*", "", str(exc))
        raise audio_service.AudioError(f"Não consegui ler a playlist: {message}") from exc

    entries = []
    for i, e in enumerate(info.get("entries") or [], start=1):
        if not e or not e.get("id"):
            continue
        title = e.get("title") or e["id"]
        entries.append({
            "index": i,
            "id": e["id"],
            "title": title,
            "channel": e.get("channel") or e.get("uploader"),
            "duration": e.get("duration"),
            "available": title not in UNAVAILABLE_TITLES,
        })
    return {
        "id": playlist_id,
        "title": info.get("title") or playlist_id,
        "channel": info.get("channel") or info.get("uploader"),
        "entries": entries,
        "folder_name": safe_name(info.get("title"), playlist_id),
        "folder": str(default_download_dir() / safe_name(info.get("title"), playlist_id)),
    }


# --- Downloads em segundo plano ----------------------------------------------


class Job:
    def __init__(self, items: list[dict], fmt: str, folder: Path):
        self.id = uuid.uuid4().hex[:12]
        self.fmt = fmt
        self.folder = folder
        self.cancelled = False
        self.finished = False
        self.created = time.time()
        self.items = [
            {
                "id": it["id"],
                "title": it.get("title") or it["id"],
                "index": it.get("index"),
                "status": "pending",  # pending | downloading | done | skipped | error | cancelled
                "progress": 0.0,
                "error": None,
                "file": None,
            }
            for it in items
        ]

    def to_dict(self) -> dict:
        counts = {}
        for it in self.items:
            counts[it["status"]] = counts.get(it["status"], 0) + 1
        return {
            "id": self.id,
            "folder": str(self.folder),
            "format": self.fmt,
            "finished": self.finished,
            "cancelled": self.cancelled,
            "counts": counts,
            "items": self.items,
        }


JOBS: dict[str, Job] = {}


def _existing_file(folder: Path, video_id: str, fmt: str) -> Path | None:
    """Arquivo já baixado antes (permite retomar uma playlist sem baixar tudo de novo)."""
    if not folder.is_dir():
        return None
    for f in folder.iterdir():
        if f.suffix == "." + fmt and f"[{video_id}]" in f.name:
            return f
    return None


def _run(job: Job):
    job.folder.mkdir(parents=True, exist_ok=True)
    width = len(str(max((it["index"] or 0) for it in job.items))) if job.items else 1
    for item in job.items:
        if job.cancelled:
            item["status"] = "cancelled"
            continue
        existing = _existing_file(job.folder, item["id"], job.fmt)
        if existing:
            item.update(status="skipped", progress=1.0, file=existing.name)
            continue

        item["status"] = "downloading"
        workdir = tempfile.mkdtemp(prefix="yt-audio-")
        try:
            path = audio_service.download_audio(
                f"https://www.youtube.com/watch?v={item['id']}",
                workdir,
                job.fmt,
                on_progress=lambda p, item=item: item.update(progress=p),
                is_cancelled=lambda: job.cancelled,
            )
            name = os.path.basename(path)
            if item["index"]:
                name = f"{str(item['index']).zfill(width)} - {name}"
            shutil.move(path, job.folder / name)
            item.update(status="done", progress=1.0, file=name)
        except audio_service.Cancelled:
            item["status"] = "cancelled"
        except audio_service.AudioError as exc:
            item.update(status="error", error=str(exc))
        except Exception as exc:  # não deixa um vídeo derrubar a fila inteira
            item.update(status="error", error=f"Erro inesperado: {exc}")
        finally:
            shutil.rmtree(workdir, ignore_errors=True)
    job.finished = True


def start_job(items: list[dict], fmt: str, folder_name: str) -> Job:
    """Começa a baixar `items` ({id, title, index}) para Downloads/YouTube/<folder_name>."""
    if fmt not in audio_service.FORMATS:
        raise audio_service.InvalidInput(f"Formato não suportado: {fmt}.")
    items = [it for it in items if VIDEO_ID_RE.match(str(it.get("id", "")))]
    if not items:
        raise audio_service.InvalidInput("Selecione pelo menos um vídeo.")
    job = Job(items, fmt, default_download_dir() / safe_name(folder_name))
    JOBS[job.id] = job
    threading.Thread(target=_run, args=(job,), daemon=True).start()
    return job


def open_folder(path: Path):
    """Abre a pasta no explorador de arquivos do sistema."""
    path.mkdir(parents=True, exist_ok=True)
    if sys.platform.startswith("win"):
        os.startfile(path)  # noqa: S606
    elif sys.platform == "darwin":
        subprocess.Popen(["open", str(path)])
    else:
        subprocess.Popen(["xdg-open", str(path)])
