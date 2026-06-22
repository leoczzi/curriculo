"""
Servidor web de configurações — Bot de Currículo
Acesse http://localhost:8000 após iniciar.
"""
import os
import sys
import time
import shutil
import threading
import webbrowser
import json
import re
import asyncio
import subprocess
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Set

import yaml
import uvicorn
from fastapi import FastAPI, File, UploadFile, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, StreamingResponse

BASE_DIR    = Path(__file__).parent
CONFIG_PATH = BASE_DIR / "config" / "config.yaml"
PERFIL_PATH = BASE_DIR / "config" / "perfil.yaml"
RESP_PATH   = BASE_DIR / "config" / "respostas.yaml"
CURRICULO   = BASE_DIR / "data"   / "curriculo.pdf"
STATIC_DIR  = BASE_DIR / "static"

# ── Estado global ─────────────────────────────────────────────────────────────
_ws_clients: Set[WebSocket] = set()
_bot_proc: subprocess.Popen | None = None
_main_loop: asyncio.AbstractEventLoop | None = None
_msg_queue: asyncio.Queue | None = None

ANSI_RE = re.compile(r"\x1b\[[0-9;]*[mKsABCDHJflu]")
MSG_RE  = re.compile(r"__MSG__(.*?)__ENDMSG__", re.DOTALL)

# ── Lifespan ──────────────────────────────────────────────────────────────────

@asynccontextmanager
async def lifespan(app: FastAPI):
    global _main_loop, _msg_queue
    _main_loop = asyncio.get_event_loop()
    _msg_queue = asyncio.Queue()
    asyncio.create_task(_broadcast_worker())
    # limpa flag de parada que possa ter sobrado de sessão anterior
    (BASE_DIR / "data" / ".stop_flag").unlink(missing_ok=True)
    yield


app = FastAPI(title="Bot de Currículo", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


async def _broadcast_worker():
    while True:
        msg = await _msg_queue.get()
        for ws in list(_ws_clients):
            try:
                await ws.send_text(msg)
            except Exception:
                _ws_clients.discard(ws)


def _enqueue(data: dict):
    if _main_loop and _msg_queue:
        _main_loop.call_soon_threadsafe(
            _msg_queue.put_nowait,
            json.dumps(data, ensure_ascii=False),
        )

# ── WebSocket ─────────────────────────────────────────────────────────────────

@app.websocket("/ws")
async def ws_endpoint(websocket: WebSocket):
    await websocket.accept()
    _ws_clients.add(websocket)
    running = _bot_proc is not None and _bot_proc.poll() is None
    await websocket.send_text(json.dumps({"type": "status", "running": running}))
    try:
        while True:
            text = await websocket.receive_text()
            # Keepalive ping — ignora, não repassa ao bot
            try:
                if json.loads(text).get("type") == "ping":
                    continue
            except Exception:
                pass
            # Repassa mensagem do frontend para o stdin do bot
            if _bot_proc and _bot_proc.poll() is None and _bot_proc.stdin:
                try:
                    _bot_proc.stdin.write(text + "\n")
                    _bot_proc.stdin.flush()
                except Exception:
                    pass
    except WebSocketDisconnect:
        _ws_clients.discard(websocket)

# ── Bot ───────────────────────────────────────────────────────────────────────

@app.post("/api/start")
async def start_bot(request: Request):
    global _bot_proc
    if _bot_proc and _bot_proc.poll() is None:
        return {"error": "Bot já está em execução"}

    data = await request.json()
    args = [sys.executable, str(BASE_DIR / "src" / "main.py")]
    if data.get("dry_run"):
        args.append("--dry-run")
    if data.get("max"):
        args.extend(["--max", str(int(data["max"]))])
    if data.get("paralelo") and int(data.get("paralelo", 1)) > 1:
        args.extend(["--paralelo", str(int(data["paralelo"]))])
    if data.get("debug_url"):
        args.extend(["--debug-url", data["debug_url"]])
    if data.get("apenas_simp"):
        args.append("--apenas-simp")

    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    env["NO_COLOR"] = "1"
    env["FORCE_COLOR"] = "0"
    env["LINKEDIN_BOT_WEB"] = "1"

    _bot_proc = subprocess.Popen(
        args,
        cwd=str(BASE_DIR),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
        env=env,
    )

    threading.Thread(target=_read_bot_output, daemon=True).start()
    _enqueue({"type": "status", "running": True})
    return {"ok": True}


STOP_FLAG = BASE_DIR / "data" / ".stop_flag"


def _resumo_do_banco() -> dict:
    """Lê o banco e retorna contagem de status da sessão de hoje."""
    try:
        import sqlite3
        from datetime import date
        db = BASE_DIR / "data" / "aplicadas.db"
        if not db.exists():
            return {}
        conn = sqlite3.connect(str(db))
        hoje = str(date.today())
        rows = conn.execute(
            "SELECT status, COUNT(*) FROM candidaturas WHERE data=? GROUP BY status",
            (hoje,)
        ).fetchall()
        conn.close()
        return {r[0]: r[1] for r in rows}
    except Exception:
        return {}


def _enviar_resumo_final(msg_extra: str = "") -> None:
    """Envia o resumo da sessão via WebSocket consultando o banco."""
    resultados = _resumo_do_banco()
    if msg_extra:
        _enqueue({"type": "log", "message": msg_extra, "level": "warning"})
    _enqueue({"type": "done", "results": resultados})
    _enqueue({"type": "status", "running": False})


@app.post("/api/executar-fila")
async def executar_fila(request: Request):
    """Processa itens aprovados da fila com filtro de domínio (gupy, greenhouse…)."""
    global _bot_proc
    if _bot_proc and _bot_proc.poll() is None:
        return {"error": "Bot já está em execução"}
    data = await request.json()
    dominios: list = data.get("dominios", [])

    args_cmd = [sys.executable, str(BASE_DIR / "src" / "main.py"), "--executar-fila"]
    if dominios:
        args_cmd += ["--dominios", ",".join(dominios)]
    if data.get("dry_run"):
        args_cmd.append("--dry-run")
    if data.get("max"):
        args_cmd += ["--max", str(int(data["max"]))]

    env = os.environ.copy()
    env.update({"PYTHONUNBUFFERED": "1", "NO_COLOR": "1", "FORCE_COLOR": "0", "LINKEDIN_BOT_WEB": "1"})
    _bot_proc = subprocess.Popen(args_cmd, cwd=str(BASE_DIR),
                                  stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                  stderr=subprocess.STDOUT, text=True, bufsize=1, env=env)
    threading.Thread(target=_read_bot_output, daemon=True).start()
    _enqueue({"type": "status", "running": True})
    return {"ok": True}


@app.post("/api/buscar")
async def buscar_vagas():
    """Executa apenas a busca: coleta links externos e enfileira, sem automação."""
    global _bot_proc
    if _bot_proc and _bot_proc.poll() is None:
        return {"error": "Bot já está em execução"}

    args_cmd = [sys.executable, str(BASE_DIR / "src" / "main.py"), "--buscar-apenas"]

    env = os.environ.copy()
    env["PYTHONUNBUFFERED"] = "1"
    env["NO_COLOR"] = "1"
    env["FORCE_COLOR"] = "0"
    env["LINKEDIN_BOT_WEB"] = "1"

    _bot_proc = subprocess.Popen(
        args_cmd,
        cwd=str(BASE_DIR),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        bufsize=1,
        env=env,
    )

    threading.Thread(target=_read_bot_output, daemon=True).start()
    _enqueue({"type": "status", "running": True})
    return {"ok": True}


@app.post("/api/stop")
async def stop_bot_graceful():
    """Sinaliza parada suave: bot termina a candidatura atual e para."""
    STOP_FLAG.parent.mkdir(exist_ok=True)
    STOP_FLAG.touch()
    _enqueue({"type": "log",
              "message": "Parada solicitada — aguardando candidatura atual terminar...",
              "level": "warning"})
    # Agenda envio do resumo após 30 s caso o bot não envie ele mesmo
    def _fallback():
        import time; time.sleep(30)
        if _bot_proc is None or _bot_proc.poll() is not None:
            _enviar_resumo_final()
    threading.Thread(target=_fallback, daemon=True).start()
    return {"ok": True}


@app.post("/api/force-stop")
async def force_stop_bot():
    """Mata o processo imediatamente e envia o resumo do banco."""
    global _bot_proc
    STOP_FLAG.unlink(missing_ok=True)
    if _bot_proc and _bot_proc.poll() is None:
        _bot_proc.terminate()
    _bot_proc = None
    _enviar_resumo_final("Bot interrompido à força.")


@app.get("/api/bot-status")
async def bot_status():
    return {"running": _bot_proc is not None and _bot_proc.poll() is None}


def _read_bot_output():
    global _bot_proc
    proc = _bot_proc
    try:
        for raw in proc.stdout:
            line = raw.rstrip("\n")
            m = MSG_RE.search(line)
            if m:
                try:
                    _enqueue(json.loads(m.group(1)))
                except Exception:
                    pass
            else:
                clean = ANSI_RE.sub("", line).strip()
                if clean:
                    level = "error" if "[ERROR]" in clean else "warning" if "[WARNING]" in clean else "info"
                    _enqueue({"type": "log", "message": clean, "level": level})
    except Exception:
        pass
    finally:
        # Se o bot não enviou "done" (saiu com erro/kill), servidor envia pelo banco
        _enviar_resumo_final()

# ── Config ────────────────────────────────────────────────────────────────────

@app.get("/")
async def root():
    return FileResponse(str(STATIC_DIR / "index.html"))


def _load(path: Path) -> dict:
    if path.exists():
        with open(path, encoding="utf-8") as f:
            return yaml.safe_load(f) or {}
    return {}


def _save(path: Path, data: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        yaml.dump(data, f, allow_unicode=True, default_flow_style=False, sort_keys=False)


@app.get("/api/config")
async def get_config():
    return _load(CONFIG_PATH)


@app.post("/api/config")
async def post_config(request: Request):
    _save(CONFIG_PATH, await request.json())
    return {"ok": True}


@app.get("/api/perfil")
async def get_perfil():
    return _load(PERFIL_PATH)


@app.post("/api/perfil")
async def post_perfil(request: Request):
    _save(PERFIL_PATH, await request.json())
    return {"ok": True}


@app.get("/api/respostas")
async def get_respostas():
    return _load(RESP_PATH)


@app.post("/api/respostas")
async def post_respostas(request: Request):
    _save(RESP_PATH, await request.json())
    return {"ok": True}


@app.get("/api/fila")
async def get_fila():
    from src import fila
    return fila.listar()


@app.post("/api/fila/adicionar-url")
async def fila_adicionar_url(request: Request):
    """Valida e adiciona URL diretamente à Fila de Execução (topo)."""
    from src import fila
    data = await request.json()
    url = (data.get("url") or "").strip()
    if not url:
        return {"erro": "URL não informada."}
    try:
        resultado = fila.adicionar_url_manual(url)
        _enqueue({"type": "fila_atualizada", "contagem": fila.contagem()})
        return resultado
    except ValueError as e:
        return {"erro": str(e)}


@app.post("/api/fila/{job_id}/aprovar")
async def aprovar_vaga(job_id: str):
    from src import fila, rastreamento
    fila.aprovar(job_id)
    rastreamento.remover(job_id)   # permite retry se estava bloqueado no banco
    _enqueue({"type": "fila_atualizada", "contagem": fila.contagem()})
    return {"ok": True}


@app.post("/api/fila/{job_id}/rejeitar")
async def rejeitar_vaga(job_id: str):
    from src import fila
    fila.rejeitar(job_id)
    _enqueue({"type": "fila_atualizada", "contagem": fila.contagem()})
    return {"ok": True}


@app.post("/api/fila/aprovar-todas")
async def aprovar_todas_vagas():
    from src import fila, rastreamento
    items = fila.listar(status="pendente")
    for item in items:
        rastreamento.remover(item["job_id"])
    count = fila.aprovar_todas()
    _enqueue({"type": "fila_atualizada", "contagem": fila.contagem()})
    return {"ok": True, "count": count}


@app.post("/api/fila/rejeitar-todas")
async def rejeitar_todas_vagas():
    from src import fila
    count = fila.rejeitar_todas()
    _enqueue({"type": "fila_atualizada", "contagem": fila.contagem()})
    return {"ok": True, "count": count}


@app.post("/api/fila/revisar")
async def revisar_fila():
    """Revisa todas as pendentes contra as palavras-chave configuradas.
    Auto-aprova as aderentes (token_set_ratio ≥ 65 com qualquer keyword)."""
    from src import fila, rastreamento
    from src.matcher import canonicalizar
    from rapidfuzz import fuzz

    config = _load(CONFIG_PATH)
    keywords = config.get("busca", {}).get("palavras_chave", [])
    kw_canons = [canonicalizar(k) for k in keywords if canonicalizar(k)]

    pendentes = fila.listar(status="pendente")
    aprovadas, detalhes = 0, []

    for item in pendentes:
        titulo_canon = canonicalizar(item["titulo"])
        if not titulo_canon or not kw_canons:
            continue
        melhor_score = max(fuzz.token_set_ratio(titulo_canon, kc) for kc in kw_canons)
        if melhor_score >= 65:
            fila.aprovar(item["job_id"])
            rastreamento.remover(item["job_id"])
            aprovadas += 1
            detalhes.append({"titulo": item["titulo"], "score": melhor_score})

    _enqueue({"type": "fila_atualizada", "contagem": fila.contagem()})
    return {"ok": True, "aprovadas": aprovadas, "total": len(pendentes), "detalhes": detalhes}


@app.get("/api/dashboard")
async def get_dashboard():
    """Retorna todos os dados agregados necessários para o Dashboard."""
    import sqlite3
    from collections import defaultdict

    db = BASE_DIR / "data" / "aplicadas.db"
    if not db.exists():
        return {"total": 0, "por_status": {}, "por_dia": [],
                "top_empresas": [], "ultimas": [], "hoje": {}}

    conn = sqlite3.connect(str(db))
    rows = conn.execute(
        "SELECT status, data, empresa, titulo, job_id FROM candidaturas ORDER BY timestamp DESC"
    ).fetchall()
    conn.close()

    from datetime import date
    hoje_str = str(date.today())

    total = len(rows)
    por_status: dict[str, int] = defaultdict(int)
    por_dia_map: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    empresas_map: dict[str, dict[str, int]] = defaultdict(lambda: defaultdict(int))
    hoje: dict[str, int] = defaultdict(int)

    for status, data, empresa, titulo, job_id in rows:
        por_status[status] += 1
        por_dia_map[data or ""][status] += 1
        if empresa:
            empresas_map[empresa]["total"] += 1
            empresas_map[empresa][status] += 1
        if data == hoje_str:
            hoje[status] += 1

    # Timeline ordenada
    por_dia = sorted(
        [{"data": d, **counts} for d, counts in por_dia_map.items()],
        key=lambda x: x["data"]
    )

    # Top 10 empresas por total
    top_empresas = sorted(
        [{"empresa": e, **counts} for e, counts in empresas_map.items()],
        key=lambda x: -x["total"]
    )[:10]

    # Últimas 20 candidaturas
    ultimas = [
        {"job_id": r[4], "titulo": r[3], "empresa": r[2], "status": r[0], "data": r[1]}
        for r in rows[:20]
    ]

    return {
        "total": total,
        "por_status": dict(por_status),
        "por_dia": por_dia,
        "top_empresas": top_empresas,
        "ultimas": ultimas,
        "hoje": dict(hoje),
    }


@app.get("/api/enviados")
async def get_enviados():
    """Lista todas as candidaturas com status 'enviada', ordenadas da mais recente."""
    import sqlite3
    db = BASE_DIR / "data" / "aplicadas.db"
    if not db.exists():
        return []
    conn = sqlite3.connect(str(db))
    rows = conn.execute(
        "SELECT job_id, titulo, empresa, data, timestamp FROM candidaturas "
        "WHERE status='enviada' ORDER BY timestamp DESC"
    ).fetchall()
    conn.close()
    return [
        {"job_id": r[0], "titulo": r[1], "empresa": r[2], "data": r[3], "timestamp": r[4]}
        for r in rows
    ]


@app.get("/api/screenshot/{job_id}")
async def get_screenshot(job_id: str):
    """Serve o screenshot pos_envio_<job_id>.png da pasta logs/."""
    if not job_id.isdigit():
        raise HTTPException(400, "job_id inválido")
    path = BASE_DIR / "logs" / f"pos_envio_{job_id}.png"
    if not path.exists():
        raise HTTPException(404, "Screenshot não encontrado")
    return StreamingResponse(open(path, "rb"), media_type="image/png")


@app.get("/api/redirecionados")
async def get_redirecionados():
    path = BASE_DIR / "data" / "redirecionados.yaml"
    if not path.exists():
        return []
    return _load(path) or []


@app.get("/api/curriculo-status")
async def curriculo_status():
    exists = CURRICULO.exists()
    return {"exists": exists, "size": CURRICULO.stat().st_size if exists else 0}


@app.post("/api/upload-curriculo")
async def upload_curriculo(file: UploadFile = File(...)):
    if not (file.filename or "").lower().endswith(".pdf"):
        raise HTTPException(400, "Apenas arquivos PDF são aceitos")
    CURRICULO.parent.mkdir(parents=True, exist_ok=True)
    with open(CURRICULO, "wb") as buf:
        shutil.copyfileobj(file.file, buf)
    return {"ok": True, "size": CURRICULO.stat().st_size}


@app.post("/api/restart")
async def restart_server():
    """Fecha o bot e aguarda o Chrome liberar os locks antes de reiniciar."""
    def _do():
        global _bot_proc
        # 1) Para o bot graciosamente
        if _bot_proc and _bot_proc.poll() is None:
            _bot_proc.terminate()
            for _ in range(10):   # aguarda até 5s
                time.sleep(0.5)
                if _bot_proc.poll() is not None:
                    break
        _bot_proc = None

        # 2) Limpa lock files do Chrome (caso o fechar_browser não tenha rodado)
        session_dir = BASE_DIR / "session"
        for nome in ["SingletonLock", "SingletonCookie", "SingletonSocket", "lockfile"]:
            for f in session_dir.glob(nome + "*"):
                try:
                    f.unlink(missing_ok=True)
                except Exception:
                    pass

        time.sleep(1.5)
        os._exit(42)
    threading.Thread(target=_do, daemon=True).start()
    return {"status": "restarting"}

# ── Entry point ───────────────────────────────────────────────────────────────

if __name__ == "__main__":
    # Abre o browser apenas na primeira inicialização (não nos reinicios via restart)
    if os.environ.get("BOT_PRIMEIRO_START") == "1":
        def _open():
            time.sleep(1.8)
            webbrowser.open("http://localhost:8000")
        threading.Thread(target=_open, daemon=True).start()
    uvicorn.run("server:app", host="0.0.0.0", port=8000, log_level="warning")
