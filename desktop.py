"""App de desktop: roda o servidor local numa porta livre e mostra a página numa
janela nativa (no Windows, usa o WebView2 que já vem no sistema).

    python desktop.py                      abre o app
    python desktop.py --selftest out.json  testa o pacote e grava o resultado
                                           (usado pelo build automático)
"""

import json
import os
import sys
import threading
import time
from pathlib import Path


def _setup_logging():
    """Num app sem console, stdout/stderr são None e qualquer print quebraria.
    Manda tudo para um arquivo de log."""
    if sys.stdout is not None and sys.stderr is not None:
        return
    base = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "YT"
    base.mkdir(parents=True, exist_ok=True)
    log = open(base / "app.log", "a", encoding="utf-8", buffering=1)  # noqa: SIM115
    sys.stdout = sys.stdout or log
    sys.stderr = sys.stderr or log


_setup_logging()

from werkzeug.serving import make_server  # noqa: E402

import app as server  # noqa: E402  (registra todas as rotas)
import updater  # noqa: E402


def start_server():
    srv = make_server("127.0.0.1", 0, server.app, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def run_gui():
    import webview

    srv = start_server()
    url = f"http://127.0.0.1:{srv.server_port}/"
    webview.settings["ALLOW_DOWNLOADS"] = True
    webview.settings["OPEN_EXTERNAL_LINKS_IN_BROWSER"] = True
    window = webview.create_window(
        f"YT — {server.VERSION}", url, width=1100, height=860, min_size=(720, 560)
    )

    def quit_app():
        # Chamado pelo atualizador depois de agendar a troca dos arquivos.
        try:
            window.destroy()
        finally:
            threading.Timer(1.0, lambda: os._exit(0)).start()

    updater.quit_app = quit_app
    webview.start()
    os._exit(0)


def selftest(out_path: str) -> int:
    """Confere se tudo que o app precisa veio no pacote. Não depende do YouTube,
    exceto a parte "online", que é só informativa."""
    import subprocess

    import media_service
    import yt_dlp

    results = {"version": server.VERSION, "checks": {}, "online": {}}

    def check(name, fn):
        try:
            results["checks"][name] = {"ok": True, "detail": fn()}
        except Exception as exc:  # noqa: BLE001
            results["checks"][name] = {"ok": False, "detail": f"{type(exc).__name__}: {exc}"}

    def run(cmd):
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=60)
        if out.returncode != 0:
            raise RuntimeError(out.stderr[-500:])
        return (out.stdout or out.stderr).splitlines()[0]

    check("ffmpeg", lambda: run([media_service._ffmpeg_path(), "-version"]))
    check("deno", lambda: run([media_service._js_runtimes()["deno"]["path"], "--version"]))
    check("yt_dlp_ejs", lambda: __import__("yt_dlp_ejs").__name__)
    check("yt_dlp", lambda: yt_dlp.version.__version__)

    srv = start_server()
    base = f"http://127.0.0.1:{srv.server_port}"
    import requests

    def http(method, path, **kw):
        r = requests.request(method, base + path, timeout=30, **kw)
        return r.status_code, (r.json() if "json" in r.headers.get("content-type", "") else r.text[:80])

    check("index", lambda: http("GET", "/")[0] == 200 or (_ for _ in ()).throw(RuntimeError("index")))
    check("app-info", lambda: http("GET", "/api/app-info"))
    check("link-invalido", lambda: http("POST", "/api/video", json={"url": "lixo"}))

    # Online (informativo): o YouTube pode bloquear IPs de data center.
    def online(name, fn):
        try:
            results["online"][name] = {"ok": True, "detail": fn()}
        except Exception as exc:  # noqa: BLE001
            results["online"][name] = {"ok": False, "detail": f"{type(exc).__name__}: {str(exc)[:300]}"}

    video = "jNQXAC9IVRw"  # "Me at the zoo", 19 s

    def expect_200(path, body):
        status, data = http("POST", path, json=body)
        if status != 200:
            raise RuntimeError(f"HTTP {status}: {data}")
        return {k: data[k] for k in ("title", "view_count", "language", "source") if k in data}

    online("info", lambda: expect_200("/api/video", {"url": video}))
    online("transcript", lambda: expect_200("/api/transcript", {"url": video}))

    def download_cut():
        status, job = http("POST", "/api/download", json={"url": video, "format": "mp3", "start": "0:02", "end": "0:06"})
        deadline = time.time() + 120
        while not job.get("finished") and time.time() < deadline:
            time.sleep(1)
            status, job = http("GET", f"/api/jobs/{job['id']}")
        item = job["items"][0]
        if item["status"] != "done":
            raise RuntimeError(item["error"] or item["status"])
        return item["file"]

    os.environ.setdefault("AUDIO_DIR", os.path.join(os.path.dirname(os.path.abspath(out_path)), "selftest-downloads"))
    online("download", download_cut)

    results["ok"] = all(c["ok"] for c in results["checks"].values())
    Path(out_path).write_text(json.dumps(results, indent=2, ensure_ascii=False), encoding="utf-8")
    return 0 if results["ok"] else 1


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "--selftest":
        os._exit(selftest(sys.argv[2]))
    run_gui()
