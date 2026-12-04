"""Fila de downloads em segundo plano (áudio ou vídeo, avulsos ou de playlist),
salvando em Downloads/YouTube. Só para uso local."""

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

from yt_dlp.utils import sanitize_filename

import media_service

VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")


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


def fmt_time_label(seconds: float) -> str:
    seconds = int(seconds)
    h, m, s = seconds // 3600, seconds % 3600 // 60, seconds % 60
    return f"{h}h{m:02d}m{s:02d}s" if h else f"{m}m{s:02d}s"


def unique_path(path: Path) -> Path:
    """Não sobrescreve: 'nome.mp3' -> 'nome (2).mp3' se já existir."""
    if not path.exists():
        return path
    n = 2
    while (candidate := path.with_name(f"{path.stem} ({n}){path.suffix}")).exists():
        n += 1
    return candidate


class Job:
    def __init__(self, items, fmt, quality, folder: Path, skip_existing: bool):
        self.id = uuid.uuid4().hex[:12]
        self.fmt = fmt
        self.quality = quality
        self.folder = folder
        self.skip_existing = skip_existing
        self.cancelled = False
        self.finished = False
        self.created = time.time()
        self.items = [
            {
                "id": it["id"],
                "title": it.get("title") or it["id"],
                "index": it.get("index"),
                "start": it.get("start"),
                "end": it.get("end"),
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
    """Arquivo já baixado antes (para retomar uma playlist sem baixar tudo de novo)."""
    if not folder.is_dir():
        return None
    for f in folder.iterdir():
        if f.suffix == "." + fmt and f"[{video_id}]" in f.name and "(corte " not in f.name:
            return f
    return None


def _final_name(item: dict, downloaded: str, width: int) -> str:
    stem, ext = os.path.splitext(downloaded)
    start = media_service.parse_time(item["start"])
    end = media_service.parse_time(item["end"])
    if start is not None or end is not None:
        end_label = fmt_time_label(end) if end is not None else "fim"
        stem += f" (corte {fmt_time_label(start or 0)}-{end_label})"
    if item["index"]:
        stem = f"{str(item['index']).zfill(width)} - {stem}"
    return stem + ext


def _run(job: Job):
    job.folder.mkdir(parents=True, exist_ok=True)
    width = max(2, len(str(max((it["index"] or 0) for it in job.items))))
    for item in job.items:
        if job.cancelled:
            item["status"] = "cancelled"
            continue
        if job.skip_existing and (existing := _existing_file(job.folder, item["id"], job.fmt)):
            item.update(status="skipped", progress=1.0, file=existing.name)
            continue

        item["status"] = "downloading"
        workdir = tempfile.mkdtemp(prefix="yt-media-")
        try:
            path = media_service.download_media(
                f"https://www.youtube.com/watch?v={item['id']}",
                workdir,
                job.fmt,
                start=item["start"],
                end=item["end"],
                quality=job.quality,
                on_progress=lambda p, item=item: item.update(progress=p),
                is_cancelled=lambda: job.cancelled,
            )
            dest = unique_path(job.folder / _final_name(item, os.path.basename(path), width))
            shutil.move(path, dest)
            item.update(status="done", progress=1.0, file=dest.name)
        except media_service.Cancelled:
            item["status"] = "cancelled"
        except media_service.MediaError as exc:
            item.update(status="error", error=str(exc))
        except Exception as exc:  # não deixa um vídeo derrubar a fila inteira
            item.update(status="error", error=f"Erro inesperado: {exc}")
        finally:
            shutil.rmtree(workdir, ignore_errors=True)
    job.finished = True


def start_job(items, fmt="mp3", quality="1080", folder_name=None, skip_existing=False) -> Job:
    """Começa a baixar `items` ({id, title?, index?, start?, end?}).

    Salva em Downloads/YouTube, ou em Downloads/YouTube/<folder_name> se informado.
    """
    if fmt not in media_service.FORMATS:
        raise media_service.InvalidInput(f"Formato não suportado: {fmt}.")
    if fmt in media_service.VIDEO_FORMATS and quality not in media_service.VIDEO_QUALITIES:
        raise media_service.InvalidInput(f"Qualidade não suportada: {quality}.")
    items = [it for it in items if VIDEO_ID_RE.match(str(it.get("id", "")))]
    if not items:
        raise media_service.InvalidInput("Selecione pelo menos um vídeo.")
    for it in items:  # valida os tempos antes de começar
        start = media_service.parse_time(it.get("start"))
        end = media_service.parse_time(it.get("end"))
        if start is not None and end is not None and end <= start:
            raise media_service.InvalidInput("O fim do trecho precisa ser depois do início.")

    base = default_download_dir()
    folder = base / safe_name(folder_name) if folder_name else base
    job = Job(items, fmt, quality, folder, skip_existing)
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
