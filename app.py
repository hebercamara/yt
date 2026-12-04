"""Pequeno servidor web para extrair a transcrição de vídeos do YouTube."""

import re

import requests
from flask import Flask, jsonify, render_template, request
from youtube_transcript_api import YouTubeTranscriptApi
from youtube_transcript_api._errors import (
    CouldNotRetrieveTranscript,
    IpBlocked,
    NoTranscriptFound,
    RequestBlocked,
    TranscriptsDisabled,
    VideoUnavailable,
)

app = Flask(__name__)
ytt = YouTubeTranscriptApi()

# Idiomas tentados, em ordem, quando o usuário não escolhe um.
PREFERRED_LANGUAGES = ["pt", "pt-BR", "pt-PT", "en"]

VIDEO_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")
URL_PATTERNS = [
    re.compile(r"(?:v=|/v/)([A-Za-z0-9_-]{11})"),
    re.compile(r"youtu\.be/([A-Za-z0-9_-]{11})"),
    re.compile(r"/(?:embed|shorts|live)/([A-Za-z0-9_-]{11})"),
]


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


def pick_transcript(transcript_list, lang: str | None):
    """Escolhe a transcrição: idioma pedido, senão manual em idioma preferido,
    senão automática em idioma preferido, senão a primeira disponível."""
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


@app.get("/")
def index():
    return render_template("index.html")


@app.post("/api/transcript")
def get_transcript():
    data = request.get_json(silent=True) or {}
    video_id = extract_video_id(data.get("url", ""))
    if not video_id:
        return jsonify(error="Não reconheci esse link ou ID de vídeo do YouTube."), 400

    lang = (data.get("lang") or "").strip() or None

    try:
        transcript_list = ytt.list(video_id)
        transcript = pick_transcript(transcript_list, lang)
        fetched = transcript.fetch()
    except TranscriptsDisabled:
        return jsonify(error="As legendas estão desativadas para este vídeo."), 404
    except NoTranscriptFound:
        return jsonify(error="Não há transcrição nesse idioma para este vídeo."), 404
    except VideoUnavailable:
        return jsonify(error="Vídeo indisponível (privado, removido ou ID errado)."), 404
    except (RequestBlocked, IpBlocked):
        return jsonify(
            error="O YouTube bloqueou a requisição a partir deste servidor/IP. "
            "Tente rodar localmente ou use um proxy."
        ), 503
    except CouldNotRetrieveTranscript as exc:
        return jsonify(error=f"Não foi possível obter a transcrição: {exc.cause}"), 502
    except requests.RequestException:
        app.logger.exception("Falha de rede ao acessar o YouTube")
        return jsonify(error="Não consegui me conectar ao YouTube. Verifique sua internet."), 502

    available = [
        {
            "code": t.language_code,
            "name": t.language,
            "generated": t.is_generated,
        }
        for t in transcript_list
    ]

    return jsonify(
        video_id=video_id,
        language=fetched.language,
        language_code=fetched.language_code,
        is_generated=fetched.is_generated,
        available=available,
        segments=[
            {"start": s.start, "duration": s.duration, "text": s.text}
            for s in fetched.snippets
        ],
    )


if __name__ == "__main__":
    app.run(debug=True, port=5000)
