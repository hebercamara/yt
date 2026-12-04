"""Download de áudio ou vídeo do YouTube (inteiro ou só um trecho), via yt-dlp.

Só para uso local: o ffmpeg vem do pacote `imageio-ffmpeg` e o runtime de
JavaScript que o yt-dlp usa para o YouTube vem do pacote `deno`, então nada
precisa ser instalado à parte (nem no Windows).
"""

import os
import re
import sys

import yt_dlp
from yt_dlp.utils import download_range_func

# Áudio: formato -> (codec para o ffmpeg, qualidade em kbps)
AUDIO_FORMATS = {
    "mp3": ("mp3", "192"),
    "m4a": ("m4a", "192"),
    "wav": ("wav", None),
}
VIDEO_FORMATS = {"mp4"}
FORMATS = set(AUDIO_FORMATS) | VIDEO_FORMATS

# Vídeo: qualidade -> ordenação de formatos do yt-dlp.
# Os números preferem H.264 + AAC (abre em qualquer editor/celular); o YouTube
# só oferece H.264 até 1080p. "max" pega a maior resolução (até 4K/8K), que
# costuma vir em VP9 ou AV1.
VIDEO_QUALITIES = {
    "1080": ["res:1080", "+codec:avc:m4a"],
    "720": ["res:720", "+codec:avc:m4a"],
    "480": ["res:480", "+codec:avc:m4a"],
    "360": ["res:360", "+codec:avc:m4a"],
    "max": ["res", "fps", "+codec:avc:m4a"],
}


class MediaError(Exception):
    """Erro com mensagem que pode ser mostrada para o usuário."""


class InvalidInput(MediaError):
    """Parâmetros inválidos (formato, tempos)."""


class Cancelled(MediaError):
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
    # No app empacotado, o deno fica em <app>/_internal/bin/ (o pacote `deno`
    # também procura ali, mas deixamos explícito).
    if bundle := getattr(sys, "_MEIPASS", None):
        exe = os.path.join(bundle, "bin", "deno.exe" if os.name == "nt" else "deno")
        if os.path.isfile(exe):
            return {"deno": {"path": exe}}
    try:
        import deno

        return {"deno": {"path": deno.find_deno_bin()}}
    except Exception:
        return None  # o yt-dlp procura deno/node no PATH


def download_media(
    url: str,
    workdir: str,
    fmt: str = "mp3",
    start=None,
    end=None,
    on_progress=None,
    is_cancelled=None,
    quality: str = "1080",
) -> str:
    """Baixa áudio (mp3/m4a/wav) ou vídeo (mp4) de `url` para `workdir` e
    devolve o caminho do arquivo final. `quality` só vale para vídeo.

    on_progress(fração 0..1) é chamado durante o download, se informado.
    is_cancelled() é consultado durante o download; se devolver True, aborta.
    """
    if fmt not in FORMATS:
        raise InvalidInput(f"Formato não suportado: {fmt}.")
    start_s, end_s = parse_time(start), parse_time(end)
    if start_s is not None and end_s is not None and end_s <= start_s:
        raise InvalidInput("O fim do trecho precisa ser depois do início.")

    opts = {
        "outtmpl": os.path.join(workdir, "%(title).100B [%(id)s].%(ext)s"),
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "noprogress": True,
    }
    if fmt in AUDIO_FORMATS:
        ext, kbps = AUDIO_FORMATS[fmt]
        postprocessor = {"key": "FFmpegExtractAudio", "preferredcodec": ext}
        if kbps:
            postprocessor["preferredquality"] = kbps
        opts.update(format="bestaudio/best", postprocessors=[postprocessor])
    else:
        if quality not in VIDEO_QUALITIES:
            raise InvalidInput(f"Qualidade não suportada: {quality}.")
        ext = "mp4"
        opts.update(
            format="bv*+ba/b",
            format_sort=VIDEO_QUALITIES[quality],
            merge_output_format="mp4",
            # Garante .mp4 mesmo se o YouTube só tiver o arquivo em outro contêiner.
            postprocessors=[{"key": "FFmpegVideoRemuxer", "preferedformat": "mp4"}],
            # Corte preciso: reencoda só perto dos pontos de corte.
            force_keyframes_at_cuts=True,
        )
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
        if "not a bot" in message:
            raise MediaError(
                "O YouTube bloqueou temporariamente os downloads desta rede (pediu para "
                "confirmar que não é um robô). Espere alguns minutos e tente de novo; se "
                "continuar, atualize o app."
            ) from exc
        if "confirm your age" in message:
            raise MediaError("Este vídeo tem restrição de idade e exige login no YouTube.") from exc
        raise MediaError(f"Falha no download: {message}") from exc

    files = [f for f in os.listdir(workdir) if f.endswith("." + ext)]
    if not files:
        raise MediaError("O download terminou, mas o arquivo final não foi gerado.")
    return os.path.join(workdir, files[0])
