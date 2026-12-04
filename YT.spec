# Receita do PyInstaller para o app portátil (pasta YT/ com YT.exe).
#   pyinstaller YT.spec --noconfirm
# O build automático (.github/workflows/build-windows.yml) roda isto no Windows.

import os

import deno
from PyInstaller.utils.hooks import collect_data_files, collect_submodules

deno_bin = deno.find_deno_bin()

datas = [("public", "public")]
datas += collect_data_files("imageio_ffmpeg")  # inclui o binário do ffmpeg
datas += collect_data_files("yt_dlp_ejs")  # scripts JS que o yt-dlp usa no YouTube
datas += collect_data_files("youtube_transcript_api")

a = Analysis(
    ["desktop.py"],
    pathex=["functions"],
    binaries=[(deno_bin, "bin")],  # o pacote deno procura em <pacotes>/bin
    datas=datas,
    hiddenimports=collect_submodules("yt_dlp_ejs") + ["main", "yt_service", "version"],
    excludes=["firebase_functions", "tkinter", "matplotlib", "numpy", "PIL", "pytest"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="YT",
    icon="assets/icon.ico",
    console=False,  # sem janela de terminal
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="YT", upx=False)
