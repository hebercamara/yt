"""API HTTP (Flask). Roda como Cloud Function no Firebase (função `api`)
e também localmente via `python app.py` na raiz do projeto."""

import requests
from flask import Flask, jsonify, request
from youtube_transcript_api._errors import (
    CouldNotRetrieveTranscript,
    IpBlocked,
    NoTranscriptFound,
    RequestBlocked,
    TranscriptsDisabled,
    VideoUnavailable,
)

import yt_service

app = Flask(__name__)

BLOCKED_MSG = (
    "O YouTube bloqueou temporariamente as requisições desta rede (pediu para "
    "confirmar que não é um robô). Espere alguns minutos e tente de novo. "
    "Em servidores na nuvem isso é comum: lá é preciso um proxy (veja o README)."
)


def _video_id_from_request():
    data = request.get_json(silent=True) or {}
    return yt_service.extract_video_id(data.get("url", "")), data


def _bad_link():
    return jsonify(error="Não reconheci esse link ou ID de vídeo do YouTube."), 400


@app.post("/api/video")
def video_info():
    video_id, _ = _video_id_from_request()
    if not video_id:
        return _bad_link()
    try:
        return jsonify(yt_service.get_video_info(video_id))
    except yt_service.VideoNotFound as exc:
        return jsonify(error=str(exc) or "Vídeo indisponível (privado, removido ou ID errado)."), 404
    except yt_service.Blocked:
        return jsonify(error=BLOCKED_MSG), 503
    except requests.HTTPError as exc:
        status = exc.response.status_code if exc.response is not None else None
        if status == 429:
            return jsonify(error=BLOCKED_MSG), 503
        app.logger.exception("Erro HTTP ao buscar informações do vídeo")
        return jsonify(error=f"O YouTube respondeu com erro {status}."), 502
    except requests.RequestException:
        app.logger.exception("Falha de rede ao buscar informações do vídeo")
        return jsonify(error="Não consegui me conectar ao YouTube."), 502
    except RuntimeError as exc:
        return jsonify(error=str(exc)), 502


@app.post("/api/transcript")
def transcript():
    video_id, data = _video_id_from_request()
    if not video_id:
        return _bad_link()
    lang = (data.get("lang") or "").strip() or None
    try:
        return jsonify(yt_service.get_transcript(video_id, lang))
    except TranscriptsDisabled:
        return jsonify(error="As legendas estão desativadas para este vídeo."), 404
    except NoTranscriptFound:
        return jsonify(error="Não há transcrição nesse idioma para este vídeo."), 404
    except VideoUnavailable:
        return jsonify(error="Vídeo indisponível (privado, removido ou ID errado)."), 404
    except (RequestBlocked, IpBlocked):
        return jsonify(error=BLOCKED_MSG), 503
    except CouldNotRetrieveTranscript as exc:
        return jsonify(error=f"Não foi possível obter a transcrição: {exc.cause}"), 502
    except requests.RequestException:
        app.logger.exception("Falha de rede ao buscar a transcrição")
        return jsonify(error="Não consegui me conectar ao YouTube."), 502


# --- Firebase Cloud Functions ------------------------------------------------
# O Firebase Hosting redireciona /api/** para esta função (veja firebase.json).
try:
    from firebase_functions import https_fn, options
except ImportError:  # rodando localmente sem o SDK do Firebase
    https_fn = None

if https_fn:

    @https_fn.on_request(
        region="us-central1",
        memory=options.MemoryOption.MB_256,
        timeout_sec=60,
        max_instances=5,
    )
    def api(req: https_fn.Request) -> https_fn.Response:
        with app.request_context(req.environ):
            return app.full_dispatch_request()
