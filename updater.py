"""Atualização do app portátil a partir das releases do GitHub.

O build automático publica toda semana uma versão nova (com o yt-dlp mais
recente) como release, com o arquivo YT-windows.zip. O app:

1. consulta a última release (check);
2. baixa e descompacta o zip numa pasta temporária (apply);
3. grava um script .bat que espera o app fechar, copia os arquivos novos por
   cima da pasta do app e abre o app de novo;
4. fecha o app.
"""

import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import zipfile
from pathlib import Path

import requests

from version import VERSION

# Repositório com as releases. Precisa ser público para o app conseguir
# consultar sem senha (ou apontar para um repositório público só de releases).
UPDATE_REPO = os.environ.get("YT_UPDATE_REPO", "hebercamara/yt")
ASSET_NAME = "YT-windows.zip"
EXE_NAME = "YT.exe"

FROZEN = getattr(sys, "frozen", False)
APP_DIR = Path(sys.executable).resolve().parent if FROZEN else None

# Definido pelo desktop.py: fecha a janela e encerra o processo.
quit_app = None

state = {"status": "idle", "progress": 0.0, "error": None}  # idle | downloading | installing | error


class UpdateError(Exception):
    pass


def _version_tuple(v: str):
    nums = re.findall(r"\d+", v or "")
    return tuple(int(n) for n in nums) if nums else ()


def check() -> dict:
    """Consulta a última release. Não lança erro: devolve `error` se falhar."""
    result = {
        "current": VERSION,
        "latest": None,
        "update_available": False,
        "can_apply": FROZEN and os.name == "nt",
        "notes": None,
        "url": f"https://github.com/{UPDATE_REPO}/releases/latest",
        "error": None,
    }
    try:
        res = requests.get(
            f"https://api.github.com/repos/{UPDATE_REPO}/releases/latest",
            headers={"Accept": "application/vnd.github+json"},
            timeout=15,
        )
        if res.status_code == 404:
            raise UpdateError("nenhuma versão publicada encontrada (o repositório é privado?)")
        res.raise_for_status()
        data = res.json()
    except (requests.RequestException, UpdateError, ValueError) as exc:
        result["error"] = f"Não consegui verificar atualizações: {exc}"
        return result

    asset = next((a for a in data.get("assets", []) if a.get("name") == ASSET_NAME), None)
    latest = (data.get("tag_name") or "").lstrip("v")
    result.update(
        latest=latest,
        notes=data.get("body"),
        url=data.get("html_url") or result["url"],
        asset_url=asset and asset.get("browser_download_url"),
    )
    if VERSION != "dev" and asset:
        result["update_available"] = _version_tuple(latest) > _version_tuple(VERSION)
    return result


def _download(url: str, dest: Path):
    with requests.get(url, stream=True, timeout=60) as res:
        res.raise_for_status()
        total = int(res.headers.get("content-length") or 0)
        done = 0
        with open(dest, "wb") as f:
            for chunk in res.iter_content(1024 * 256):
                f.write(chunk)
                done += len(chunk)
                if total:
                    state["progress"] = done / total


def _write_script(new_dir: Path, workdir: Path) -> Path:
    """Script que espera o app fechar, troca os arquivos e reabre o app."""
    pid = os.getpid()
    app = APP_DIR
    script = Path(tempfile.gettempdir()) / f"yt-update-{pid}.bat"
    script.write_text(
        "\r\n".join([
            "@echo off",
            "chcp 65001 >nul",
            ":wait",
            f'tasklist /FI "PID eq {pid}" 2>nul | find "{pid}" >nul',
            "if not errorlevel 1 (timeout /t 1 /nobreak >nul & goto wait)",
            # _internal é espelhada (remove arquivos de versões antigas);
            # o resto só é sobrescrito. Nada fora da pasta do app é tocado.
            f'robocopy "{new_dir}\\_internal" "{app}\\_internal" /MIR /R:5 /W:1 /NFL /NDL /NJH /NJS /NP >nul',
            f'robocopy "{new_dir}" "{app}" /E /XD _internal /IS /IT /R:5 /W:1 /NFL /NDL /NJH /NJS /NP >nul',
            f'start "" "{app}\\{EXE_NAME}"',
            f'rmdir /S /Q "{workdir}"',
            '(goto) 2>nul & del "%~f0"',
            "",
        ]),
        encoding="utf-8",
    )
    return script


def _apply(asset_url: str):
    workdir = Path(tempfile.mkdtemp(prefix="yt-update-"))
    try:
        state.update(status="downloading", progress=0.0, error=None)
        zip_path = workdir / ASSET_NAME
        _download(asset_url, zip_path)

        state["status"] = "installing"
        extract = workdir / "new"
        with zipfile.ZipFile(zip_path) as z:
            z.extractall(extract)
        zip_path.unlink()
        exe = next(extract.rglob(EXE_NAME), None)
        if not exe or not (exe.parent / "_internal").is_dir():
            raise UpdateError("o arquivo baixado não parece ser o app.")

        script = _write_script(exe.parent, workdir)
        flags = subprocess.CREATE_NO_WINDOW | subprocess.DETACHED_PROCESS  # type: ignore[attr-defined]
        subprocess.Popen(["cmd", "/c", str(script)], creationflags=flags, close_fds=True)
        if quit_app:
            quit_app()
        else:
            os._exit(0)
    except Exception as exc:  # noqa: BLE001
        shutil.rmtree(workdir, ignore_errors=True)
        state.update(status="error", error=f"Falha ao atualizar: {exc}")


def start_apply() -> dict:
    if not (FROZEN and os.name == "nt"):
        raise UpdateError("A atualização automática só funciona no app para Windows.")
    if state["status"] in ("downloading", "installing"):
        return state
    info = check()
    if info["error"]:
        raise UpdateError(info["error"])
    if not info.get("asset_url"):
        raise UpdateError("A última versão não tem o arquivo do app para Windows.")
    threading.Thread(target=_apply, args=(info["asset_url"],), daemon=True).start()
    state.update(status="downloading", progress=0.0, error=None)
    return state
