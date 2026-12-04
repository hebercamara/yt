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
    """No app empacotado, tudo (prints, erros, requisições) vai para
    %LOCALAPPDATA%\\YT\\app.log. Sem isso, num app sem console stdout/stderr
    são None e qualquer print quebraria."""
    if not getattr(sys, "frozen", False) and sys.stdout is not None and sys.stderr is not None:
        return
    base = Path(os.environ.get("LOCALAPPDATA") or Path.home()) / "YT"
    base.mkdir(parents=True, exist_ok=True)
    path = base / "app.log"
    if path.exists() and path.stat().st_size > 1_000_000:
        path.unlink()  # não deixa o log crescer sem limite
    log = open(path, "a", encoding="utf-8", buffering=1)  # noqa: SIM115
    sys.stdout = sys.stderr = log
    print(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} =====", flush=True)


_setup_logging()

from werkzeug.serving import make_server  # noqa: E402

import app as server  # noqa: E402  (registra todas as rotas)
import updater  # noqa: E402


def start_server():
    srv = make_server("127.0.0.1", 0, server.app, threaded=True)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def unblock_files() -> int:
    """Remove a marca "baixado da internet" (Mark of the Web) das DLLs e EXEs do app.

    Quando o .zip é baixado pelo navegador e descompactado pelo Explorer, todos
    os arquivos herdam essa marca, e o .NET se recusa a carregar a DLL que a
    janela usa (erro "Failed to resolve Python.Runtime.Loader.Initialize").
    É o mesmo que marcar "Desbloquear" nas propriedades do arquivo.
    """
    if not (getattr(sys, "frozen", False) and os.name == "nt") or os.environ.get("YT_SKIP_UNBLOCK"):
        return 0
    removed = 0
    files = [Path(sys.executable)]
    for pattern in ("*.dll", "*.exe", "*.pyd"):
        files += Path(sys._MEIPASS).rglob(pattern)
    for f in files:
        try:
            os.remove(f"{f}:Zone.Identifier")
            removed += 1
        except OSError:
            pass  # sem a marca (o normal) ou sem permissão
    return removed


def run_gui():
    removed = unblock_files()
    if removed:
        print(f"[YT] Marca de download removida de {removed} arquivos.", flush=True)

    srv = start_server()
    url = f"http://127.0.0.1:{srv.server_port}/"
    try:
        import webview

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
        print("[YT] Abrindo janela nativa…", flush=True)
        webview.start()
    except Exception as exc:  # noqa: BLE001
        import traceback

        traceback.print_exc()
        run_in_browser(url, f"{type(exc).__name__}: {exc}")
    os._exit(0)


def run_in_browser(url: str, reason: str):
    """Plano B: se a janela nativa não abrir, usa o navegador padrão.

    O processo continua rodando enquanto a página estiver aberta (ela avisa o
    servidor a cada 10 s) ou enquanto houver download em andamento.
    """
    import webbrowser

    import jobs

    print(f"[YT] Modo: navegador em {url} (janela nativa indisponível: {reason})", flush=True)
    updater.quit_app = lambda: threading.Timer(1.0, lambda: os._exit(0)).start()
    started = time.time()
    webbrowser.open(url)
    while True:
        time.sleep(5)
        busy = any(not j.finished for j in jobs.JOBS.values())
        last = server.LAST_HEARTBEAT or started + 60  # 2 min para o navegador abrir
        if not busy and time.time() - last > 60:
            print("[YT] Página fechada; encerrando.", flush=True)
            return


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
