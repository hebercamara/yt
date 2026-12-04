"""Download do áudio de vídeos do YouTube (inteiro ou só um trecho), via yt-dlp.

Só para uso local: o ffmpeg vem do pacote `imageio-ffmpeg` e o runtime de
JavaScript que o yt-dlp usa para o YouTube vem do pacote `deno`, então nada
precisa ser instalado à parte (nem no Windows).
"""

import os
import re

import yt_dlp
from yt_dlp.utils import download_range_func

FORMATS = {
    # formato: (codec para o ffmpeg, qualidade)
    "mp3": ("mp3", "192"),
    "m4a": ("m4a", "192"),
    "wav": ("wav", None),
}


class AudioError(Exception):
    """Erro com mensagem que pode ser mostrada para o usuário."""


class InvalidInput(AudioError):
    """Parâmetros inválidos (formato, tempos)."""


class Cancelled(AudioError):
    """O download foi cancelado pelo usuário."""


def parse_time(value) -> float | None:
    """Aceita segundos (90, "90", "90.5") ou "m:ss" / "h:mm:ss". Vazio -> None."""
    if value is None:
        return None
    text = str(value).strip().replace(",", ".")
    if not text:
        return None
    if not re.fullmatch(r"\d+(?:\.\d+)?|(?:\d+:)?\d{1,2}:\d{1,2}(?:\.\d+)?", text):
        raise InvalidInput(f"Tempo inválido: “{value}”. Use, por exemplo, 1:23 ou 1:02:03.")
    seconds = 0.0
    for part in text.split(":"):
        seconds = seconds * 60 + float(part)
    return seconds


def _ffmpeg_path() -> str | None:
    try:
        import imageio_ffmpeg

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None  # usa o ffmpeg do sistema, se houver


def _js_runtimes() -> dict | None:
    try:
        import deno

        return {"deno": {"path": deno.find_deno_bin()}}
    except Exception:
        return None  # o yt-dlp procura deno/node no PATH


def download_audio(
    url: str,
    workdir: str,
    fmt: str = "mp3",
    start=None,
    end=None,
    on_progress=None,
    is_cancelled=None,
) -> str:
    """Baixa o áudio de `url` para `workdir` e devolve o caminho do arquivo final.

    on_progress(fração 0..1) é chamado durante o download, se informado.
    is_cancelled() é consultado durante o download; se devolver True, aborta.
    """
    if fmt not in FORMATS:
        raise InvalidInput(f"Formato não suportado: {fmt}.")
    start_s, end_s = parse_time(start), parse_time(end)
    if start_s is not None and end_s is not None and end_s <= start_s:
        raise InvalidInput("O fim do trecho precisa ser depois do início.")

    codec, quality = FORMATS[fmt]
    postprocessor = {"key": "FFmpegExtractAudio", "preferredcodec": codec}
    if quality:
        postprocessor["preferredquality"] = quality

    opts = {
        "format": "bestaudio/best",
        "outtmpl": os.path.join(workdir, "%(title).100B [%(id)s].%(ext)s"),
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
        "postprocessors": [postprocessor],
    }
    if ffmpeg := _ffmpeg_path():
        opts["ffmpeg_location"] = ffmpeg
    if runtimes := _js_runtimes():
        opts["js_runtimes"] = runtimes

    def hook(d):
        if is_cancelled and is_cancelled():
            raise Cancelled("Cancelado.")
        if on_progress and d.get("status") == "downloading":
            total = d.get("total_bytes") or d.get("total_bytes_estimate")
            if total:
                on_progress(min(d.get("downloaded_bytes", 0) / total, 1.0))

    opts["progress_hooks"] = [hook]
    if start_s is not None or end_s is not None:
        opts["download_ranges"] = download_range_func(None, [(start_s or 0, end_s or float("inf"))])

    try:
        with yt_dlp.YoutubeDL(opts) as ydl:
            ydl.download([url])
    except Cancelled:
        raise
    except yt_dlp.utils.DownloadError as exc:
        if is_cancelled and is_cancelled():
            raise Cancelled("Cancelado.") from exc
        message = re.sub(r"^ERROR:\s*", "", str(exc))
        message = re.sub(r"\x1b\[[0-9;]*m", "", message)  # tira cores do terminal
        raise AudioError(f"Falha ao baixar o áudio: {message}") from exc

    files = [f for f in os.listdir(workdir) if f.endswith("." + codec)]
    if not files:
        raise AudioError("O download terminou, mas o arquivo de áudio não foi gerado.")
    return os.path.join(workdir, files[0])
