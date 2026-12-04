"""Listagem dos vídeos de uma playlist do YouTube (sem baixar nada)."""

import re
from urllib.parse import parse_qs, urlparse

import yt_dlp

import jobs
import media_service

PLAYLIST_ID_RE = re.compile(r"^(PL|OL|UU|FL|LL|RD|OLAK5uy_)[A-Za-z0-9_-]{8,}$")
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


def list_playlist(playlist_id: str) -> dict:
    opts = {"extract_flat": "in_playlist", "skip_download": True, "quiet": True, "no_warnings": True}
    if runtimes := media_service._js_runtimes():
        opts["js_runtimes"] = runtimes
    url = f"https://www.youtube.com/playlist?list={playlist_id}"
    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            info = ydl.extract_info(url, download=False)
    except yt_dlp.utils.DownloadError as exc:
        message = re.sub(r"^ERROR:\s*", "", str(exc))
        raise media_service.MediaError(f"Não consegui ler a playlist: {message}") from exc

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
    folder_name = jobs.safe_name(info.get("title"), playlist_id)
    return {
        "id": playlist_id,
        "title": info.get("title") or playlist_id,
        "channel": info.get("channel") or info.get("uploader"),
        "entries": entries,
        "folder_name": folder_name,
        "folder": str(jobs.default_download_dir() / folder_name),
    }
