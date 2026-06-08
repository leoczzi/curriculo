from pathlib import Path
from playwright.sync_api import sync_playwright, BrowserContext, Page

BASE_DIR = Path(__file__).parent.parent
SESSION_DIR = BASE_DIR / "session"


def criar_contexto() -> tuple:
    """
    Abre Chromium com contexto persistente (sessão salva entre execuções).
    Retorna (playwright, context, page).
    """
    SESSION_DIR.mkdir(exist_ok=True)
    pw = sync_playwright().start()
    context: BrowserContext = pw.chromium.launch_persistent_context(
        user_data_dir=str(SESSION_DIR),
        headless=False,
        viewport={"width": 1280, "height": 900},
        locale="pt-BR",
        timezone_id="America/Sao_Paulo",
        args=["--disable-blink-features=AutomationControlled"],
    )
    # Oculta sinais de automação
    context.add_init_script(
        "Object.defineProperty(navigator, 'webdriver', {get: () => undefined})"
    )
    page: Page = context.new_page()
    return pw, context, page


def fechar(pw, context) -> None:
    context.close()
    pw.stop()
