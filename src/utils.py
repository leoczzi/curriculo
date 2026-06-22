import os
import sys
import json
import random
import math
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
    # force=True: sobrescreve handlers de libs importadas (ex: Playwright)
    # StreamHandler(sys.stdout): stdout é garantido unbuffered via PYTHONUNBUFFERED=1;
    # stderr em pipe no Windows pode acumular sem flush até o processo encerrar
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(message)s",
        force=True,
        handlers=[
            logging.FileHandler(logs_dir / nome_arquivo, encoding="utf-8"),
            logging.StreamHandler(sys.stdout),
        ],
    )
    return logging.getLogger("bot_curriculo")


def normalizar_texto(texto: str) -> str:
    sem_acento = unicodedata.normalize("NFD", texto)
    sem_acento = "".join(c for c in sem_acento if unicodedata.category(c) != "Mn")
    sem_acento = sem_acento.lower()
    sem_acento = re.sub(r"[^\w\s]", " ", sem_acento)
    return re.sub(r"\s+", " ", sem_acento).strip()


def _lognormal(min_s: float, max_s: float) -> float:
    """
    Delay com distribuição log-normal — mais realista que uniforme.
    Humanos tendem a ser mais lentos que rápidos (cauda longa à direita).
    """
    media = (min_s + max_s) / 2
    sigma = (max_s - min_s) / 6          # ~99.7% dentro do intervalo
    mu    = math.log(media) - sigma**2 / 2
    val   = random.lognormvariate(mu, sigma)
    return round(max(min_s, min(max_s * 1.5, val)), 2)


def mover_mouse_humano(page, x_dest: int, y_dest: int) -> None:
    """
    Move o mouse em trajetória curva (Bézier simples) até o destino.
    Muito mais realista que ir direto ao elemento.
    """
    try:
        vp = page.viewport_size or {"width": 1280, "height": 900}
        x0 = random.randint(100, vp["width"]  - 100)
        y0 = random.randint(100, vp["height"] - 100)
        # Ponto de controle da curva Bézier
        cx = (x0 + x_dest) / 2 + random.randint(-80, 80)
        cy = (y0 + y_dest) / 2 + random.randint(-80, 80)
        steps = random.randint(12, 22)
        for i in range(steps + 1):
            t  = i / steps
            # Quadratic Bézier: P = (1-t)²P0 + 2(1-t)tC + t²P1
            x  = int((1-t)**2 * x0 + 2*(1-t)*t * cx + t**2 * x_dest)
            y  = int((1-t)**2 * y0 + 2*(1-t)*t * cy + t**2 * y_dest)
            page.mouse.move(x, y)
            time.sleep(random.uniform(0.008, 0.025))
    except Exception:
        pass


def aguardar(config: dict, extra: bool = False, page=None) -> None:
    comportamento = config.get("comportamento", {})
    if extra:
        min_s = comportamento.get("pausa_entre_vagas_min", 5)
        max_s = comportamento.get("pausa_entre_vagas_max", 15)
    else:
        min_s = comportamento.get("atraso_min", 1.5)
        max_s = comportamento.get("atraso_max", 4.0)
    if page is not None:
        send_screenshot(page)
    duracao = _lognormal(min_s, max_s)
    if WEB_MODE:
        write_web_msg({"type": "delay_start", "duracao": duracao})
    time.sleep(duracao)
    if WEB_MODE:
        write_web_msg({"type": "delay_end"})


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


# ── Live screenshot ───────────────────────────────────────────────────────────
# O Playwright sync API não é thread-safe — screenshot deve ser tirado na
# mesma thread que usa a página. Usamos um mecanismo de "timestamp da última
# captura" para que o código do bot chame send_screenshot() nos pontos certos.

import base64 as _base64

_ultimo_screenshot: float = 0.0
_screenshot_intervalo: float = 3.0
_screenshot_ativo: bool = False


def ativar_screenshots(intervalo: float = 3.0) -> None:
    global _screenshot_ativo, _screenshot_intervalo, _ultimo_screenshot
    _screenshot_ativo = True
    _screenshot_intervalo = intervalo
    _ultimo_screenshot = 0.0


def desativar_screenshots() -> None:
    global _screenshot_ativo
    _screenshot_ativo = False


def send_screenshot(page) -> None:
    """Tira e envia screenshot se WEB_MODE ativo e intervalo passou.
    Deve ser chamado na mesma thread que usa a página Playwright."""
    if not WEB_MODE or not _screenshot_ativo:
        return
    global _ultimo_screenshot
    agora = time.monotonic()
    if agora - _ultimo_screenshot < _screenshot_intervalo:
        return
    _ultimo_screenshot = agora
    try:
        dados = page.screenshot(type="jpeg", quality=35, full_page=False,
                                clip={"x": 0, "y": 0, "width": 1280, "height": 720})
        b64 = _base64.b64encode(dados).decode()
        print(
            f"__MSG__{json.dumps({'type': 'screenshot', 'data': b64}, ensure_ascii=False)}__ENDMSG__",
            flush=True,
        )
    except Exception:
        pass


# Compat aliases usados em main.py (não fazem nada de pesado agora)
def set_live_page(page) -> None:
    pass


def iniciar_screenshot_worker(intervalo: float = 3.0) -> None:
    ativar_screenshots(intervalo)


def parar_screenshot_worker() -> None:
    desativar_screenshots()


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
