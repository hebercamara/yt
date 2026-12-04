"""Lógica de acesso ao YouTube: ID do vídeo, informações (título, descrição,
visualizações) e transcrição. Não depende do Flask nem do Firebase."""

import json
import os
import re

import requests
from youtube_transcript_api import YouTubeTranscriptApi
from youtube_transcript_api._errors import NoTranscriptFound
from youtube_transcript_api.proxies import GenericProxyConfig, WebshareProxyConfig

# Idiomas tentados, em ordem, quando o usuário não escolhe um.
PREFERRED_LANGUAGES = ["pt", "pt-BR", "pt-PT", "en"]

VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
URL_PATTERNS = [
    re.compile(r"(?:v=|/v/)([A-Za-z0-9_-]{11})"),
    re.compile(r"youtu\.be/([A-Za-z0-9_-]{11})"),
    re.compile(r"/(?:embed|shorts|live)/([A-Za-z0-9_-]{11})"),
]

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/131.0 Safari/537.36"
    ),
    "Accept-Language": "pt-BR,pt;q=0.9,en;q=0.8",
}
# Pula a tela de consentimento de cookies que o YouTube mostra na Europa.
COOKIES = {"SOCS": "CAI"}


class VideoNotFound(Exception):
    """Vídeo privado, removido, com restrição ou ID errado (mensagem opcional)."""


class Blocked(Exception):
    """O YouTube pediu verificação de robô / bloqueou o IP."""


# --- Configuração (variáveis de ambiente, todas opcionais) -------------------
#
# YOUTUBE_API_KEY            Chave da YouTube Data API v3. Se definida, as
#                            informações do vídeo vêm da API oficial (mais
#                            confiável, funciona em servidores na nuvem).
# YT_PROXY_URL               Proxy HTTP(S) genérico, ex.: http://user:pass@host:port
# WEBSHARE_PROXY_USERNAME /  Proxies residenciais da Webshare (recomendado pela
# WEBSHARE_PROXY_PASSWORD    youtube-transcript-api quando o YouTube bloqueia o IP).


def _proxy_config():
    user = os.environ.get("WEBSHARE_PROXY_USERNAME")
    password = os.environ.get("WEBSHARE_PROXY_PASSWORD")
    if user and password:
        return WebshareProxyConfig(proxy_username=user, proxy_password=password)
    url = os.environ.get("YT_PROXY_URL")
    if url:
        return GenericProxyConfig(http_url=url, https_url=url)
    return None


def _requests_proxies():
    cfg = _proxy_config()
    return cfg.to_requests_dict() if cfg else None


# --- ID do vídeo -------------------------------------------------------------


def extract_video_id(value: str) -> str | None:
    """Aceita um link do YouTube (vários formatos) ou o próprio ID do vídeo."""
    value = (value or "").strip()
    if VIDEO_ID_RE.match(value):
        return value
    for pattern in URL_PATTERNS:
        match = pattern.search(value)
        if match:
            return match.group(1)
    return None


# --- Informações do vídeo ----------------------------------------------------


def _parse_iso8601_duration(value: str) -> int | None:
    m = re.fullmatch(r"P(?:(\d+)D)?T?(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?", value or "")
    if not m:
        return None
    d, h, mi, s = (int(x or 0) for x in m.groups())
    return ((d * 24 + h) * 60 + mi) * 60 + s


def _info_from_data_api(video_id: str, api_key: str) -> dict:
    res = requests.get(
        "https://www.googleapis.com/youtube/v3/videos",
        params={"part": "snippet,statistics,contentDetails", "id": video_id, "key": api_key},
        timeout=15,
    )
    res.raise_for_status()
    items = res.json().get("items") or []
    if not items:
        raise VideoNotFound(video_id)
    item = items[0]
    snippet, stats = item["snippet"], item.get("statistics", {})
    thumbs = snippet.get("thumbnails", {})
    thumb = (thumbs.get("maxres") or thumbs.get("high") or thumbs.get("medium") or {}).get("url")
    return {
        "title": snippet.get("title"),
        "channel": snippet.get("channelTitle"),
        "description": snippet.get("description", ""),
        "view_count": int(stats["viewCount"]) if "viewCount" in stats else None,
        "like_count": int(stats["likeCount"]) if "likeCount" in stats else None,
        "published_at": snippet.get("publishedAt"),
        "duration_seconds": _parse_iso8601_duration(item.get("contentDetails", {}).get("duration")),
        "thumbnail": thumb,
        "source": "youtube_data_api",
    }


def parse_player_response(html: str) -> dict | None:
    """Extrai o JSON `ytInitialPlayerResponse` embutido na página do vídeo."""
    marker = "ytInitialPlayerResponse = "
    start = html.find(marker)
    if start == -1:
        return None
    try:
        data, _ = json.JSONDecoder().raw_decode(html, start + len(marker))
    except json.JSONDecodeError:
        return None
    return data


def _info_from_watch_page(video_id: str) -> dict:
    res = requests.get(
        "https://www.youtube.com/watch",
        params={"v": video_id, "hl": "pt-BR"},
        headers=HEADERS,
        cookies=COOKIES,
        proxies=_requests_proxies(),
        timeout=15,
    )
    res.raise_for_status()
    player = parse_player_response(res.text)
    details = (player or {}).get("videoDetails")
    if not details:
        playability = (player or {}).get("playabilityStatus", {})
        status = playability.get("status")
        reason = (playability.get("reason") or "").lower()
        if "bot" in reason or "robô" in reason:
            raise Blocked(reason)
        if status == "LOGIN_REQUIRED":
            raise VideoNotFound("Este vídeo exige login (restrição de idade ou vídeo privado).")
        if status in ("ERROR", "UNPLAYABLE"):
            raise VideoNotFound()
        raise RuntimeError("Não consegui ler as informações da página do vídeo.")

    micro = player.get("microformat", {}).get("playerMicroformatRenderer", {})
    thumbs = details.get("thumbnail", {}).get("thumbnails") or []
    return {
        "title": details.get("title"),
        "channel": details.get("author"),
        "description": details.get("shortDescription", ""),
        "view_count": int(details["viewCount"]) if details.get("viewCount") else None,
        "like_count": None,  # não vem na página sem a API oficial
        "published_at": micro.get("publishDate"),
        "duration_seconds": int(details["lengthSeconds"]) if details.get("lengthSeconds") else None,
        "thumbnail": thumbs[-1]["url"] if thumbs else None,
        "source": "watch_page",
    }


def get_video_info(video_id: str) -> dict:
    api_key = os.environ.get("YOUTUBE_API_KEY")
    info = _info_from_data_api(video_id, api_key) if api_key else _info_from_watch_page(video_id)
    return {"video_id": video_id, **info}


# --- Transcrição -------------------------------------------------------------


def _pick_transcript(transcript_list, lang: str | None):
    """Idioma pedido; senão manual em idioma preferido; senão automática em
    idioma preferido; senão a primeira disponível."""
    if lang:
        return transcript_list.find_transcript([lang])
    try:
        return transcript_list.find_manually_created_transcript(PREFERRED_LANGUAGES)
    except NoTranscriptFound:
        pass
    try:
        return transcript_list.find_generated_transcript(PREFERRED_LANGUAGES)
    except NoTranscriptFound:
        pass
    return next(iter(transcript_list))


def get_transcript(video_id: str, lang: str | None = None) -> dict:
    ytt = YouTubeTranscriptApi(proxy_config=_proxy_config())
    transcript_list = ytt.list(video_id)
    fetched = _pick_transcript(transcript_list, lang).fetch()
    return {
        "video_id": video_id,
        "language": fetched.language,
        "language_code": fetched.language_code,
        "is_generated": fetched.is_generated,
        "available": [
            {"code": t.language_code, "name": t.language, "generated": t.is_generated}
            for t in transcript_list
        ],
        "segments": [
            {"start": s.start, "duration": s.duration, "text": s.text}
            for s in fetched.snippets
        ],
    }
