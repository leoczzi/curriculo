"""
Teste end-to-end do fluxo de candidatura em DRY-RUN (não envia nada).
Usa a vaga conhecida e monkeypatcha o resolvedor para nunca travar pedindo input:
perguntas não mapeadas são apenas logadas e puladas.
"""
import sys, logging, yaml
from pathlib import Path
BASE_DIR = Path(__file__).parent
sys.path.insert(0, str(BASE_DIR))

from src.utils import configurar_logging
from src import respostas
from src.candidatura import candidatar_com_page
from playwright.sync_api import sync_playwright

logger = configurar_logging()

# Monkeypatch: perguntas não mapeadas -> apenas loga e pula (retorna None)
_orig = respostas._perguntar_usuario
def _patch(pergunta, pergunta_norm, opcoes, tipo):
    logger.warning(f"[TESTE] Pergunta NÃO mapeada (seria popup): '{pergunta}' "
                   f"| opções={opcoes} | tipo={tipo} -> PULANDO")
    return None
respostas._perguntar_usuario = _patch

config = yaml.safe_load(open(BASE_DIR / "config" / "config.yaml", encoding="utf-8"))

vaga = {
    "job_id": "4420152289",
    "titulo": "Product Engineer (TESTE)",
    "empresa": "Sabio ADV",
    "url": "https://www.linkedin.com/jobs/view/4420152289/",
}

SESSION_DIR = BASE_DIR / "session"
pw = sync_playwright().start()
ctx = pw.chromium.launch_persistent_context(
    user_data_dir=str(SESSION_DIR), headless=False,
    viewport={"width": 1366, "height": 900}, locale="pt-BR",
    args=["--disable-blink-features=AutomationControlled"],
)
page = ctx.new_page()

logger.info("===== INÍCIO DO TESTE (DRY-RUN) =====")
status = candidatar_com_page(page, vaga, config, dry_run=True)
logger.info(f"===== RESULTADO: {status} =====")

ctx.close(); pw.stop()
