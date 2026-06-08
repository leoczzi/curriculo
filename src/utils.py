import os
import sys
import json
import random
import time
import unicodedata
import re
import logging
import threading
import queue as _queue_mod
from pathlib import Path
from datetime import datetime

BASE_DIR = Path(__file__).parent.parent


def configurar_logging() -> logging.Logger:
    logs_dir = BASE_DIR / "logs"
    logs_dir.mkdir(exist_ok=True)
    nome_arquivo = datetime.now().strftime("execucao_%Y%m%d_%H%M%S.log")
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        handlers=[
            logging.FileHandler(logs_dir / nome_arquivo, encoding="utf-8"),
            logging.StreamHandler(),
        ],
    )
    return logging.getLogger("bot_curriculo")


def normalizar_texto(texto: str) -> str:
    sem_acento = unicodedata.normalize("NFD", texto)
    sem_acento = "".join(c for c in sem_acento if unicodedata.category(c) != "Mn")
    sem_acento = sem_acento.lower()
    sem_acento = re.sub(r"[^\w\s]", " ", sem_acento)
    return re.sub(r"\s+", " ", sem_acento).strip()


def aguardar(config: dict, extra: bool = False) -> None:
    comportamento = config.get("comportamento", {})
    if extra:
        min_s = comportamento.get("pausa_entre_vagas_min", 5)
        max_s = comportamento.get("pausa_entre_vagas_max", 15)
    else:
        min_s = comportamento.get("atraso_min", 1.5)
        max_s = comportamento.get("atraso_max", 4.0)
    time.sleep(random.uniform(min_s, max_s))


def digitar_devagar(page, selector: str, texto: str, delay: float = 0.05) -> None:
    page.click(selector)
    page.fill(selector, "")
    for char in texto:
        page.type(selector, char, delay=delay * 1000)
        time.sleep(random.uniform(0, delay * 0.5))


# ── Modo web ──────────────────────────────────────────────────────────────────

WEB_MODE: bool = os.environ.get("LINKEDIN_BOT_WEB") == "1"

# ── Registro de abas (multi-tab) ──────────────────────────────────────────────
# Cada worker thread registra um tab_id e recebe uma fila exclusiva.
# O roteador de stdin (abaixo) despacha respostas pelo tab_id.

_tl = threading.local()                          # estado por thread
_tab_registry: dict[str, _queue_mod.Queue] = {}  # tab_id → fila
_registry_lock = threading.Lock()


def register_tab(tab_id: str) -> _queue_mod.Queue:
    q: _queue_mod.Queue = _queue_mod.Queue()
    with _registry_lock:
        _tab_registry[tab_id] = q
    return q


def unregister_tab(tab_id: str) -> None:
    with _registry_lock:
        _tab_registry.pop(tab_id, None)


def set_tab_context(tab_id: str, response_queue: _queue_mod.Queue) -> None:
    """Armazena tab_id e fila de respostas no contexto da thread atual."""
    _tl.tab_id = tab_id
    _tl.queue = response_queue
    _tl.job_titulo = None
    _tl.job_empresa = None


def atualizar_job_contexto(titulo: str, empresa: str) -> None:
    """Atualiza qual vaga está sendo processada nesta thread (para as mensagens de intervenção)."""
    _tl.job_titulo = titulo
    _tl.job_empresa = empresa


def write_web_msg(data: dict) -> None:
    """Envia mensagem ao servidor; inclui tab_id e info da vaga automaticamente."""
    tab_id = getattr(_tl, "tab_id", None)
    if tab_id:
        data = dict(data)
        data["tab_id"] = tab_id
        titulo = getattr(_tl, "job_titulo", None)
        empresa = getattr(_tl, "job_empresa", None)
        if titulo:
            data.setdefault("job_titulo", titulo)
        if empresa:
            data.setdefault("job_empresa", empresa)
    print(f"__MSG__{json.dumps(data, ensure_ascii=False)}__ENDMSG__", flush=True)


def read_web_response() -> dict:
    """Lê resposta do servidor: usa a fila da thread (multi-tab) ou stdin (fallback)."""
    q: _queue_mod.Queue | None = getattr(_tl, "queue", None)
    if q is not None:
        return q.get()   # bloqueia até o roteador entregar a resposta desta aba
    # fallback terminal / modo sem tab registrada
    try:
        return json.loads(sys.stdin.readline().strip())
    except Exception:
        return {}


def _stdin_router() -> None:
    """Lê stdin em WEB_MODE e roteia respostas JSON para a fila da aba correta."""
    for raw in iter(sys.stdin.readline, ""):
        raw = raw.strip()
        if not raw:
            continue
        try:
            data = json.loads(raw)
        except Exception:
            continue
        tab_id = data.get("tab_id")
        if tab_id:
            with _registry_lock:
                q = _tab_registry.get(tab_id)
            if q:
                q.put(data)


# Inicia o roteador uma única vez quando o módulo é carregado em WEB_MODE
if WEB_MODE:
    _rt = threading.Thread(target=_stdin_router, daemon=True, name="stdin-router")
    _rt.start()


# ── Contador de abas aguardando intervenção do usuário ────────────────────────
# O scheduler usa isso para decidir quando abrir uma nova aba paralela.

_interv_count = 0
_interv_lock  = threading.Lock()


def intervencao_iniciada() -> None:
    global _interv_count
    with _interv_lock:
        _interv_count += 1


def intervencao_finalizada() -> None:
    global _interv_count
    with _interv_lock:
        _interv_count = max(0, _interv_count - 1)


def abas_aguardando_intervencao() -> int:
    return _interv_count
