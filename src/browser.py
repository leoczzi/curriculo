import time
from pathlib import Path
from playwright.sync_api import sync_playwright, BrowserContext, Page

BASE_DIR = Path(__file__).parent.parent
SESSION_DIR = BASE_DIR / "session"

# Arquivos de lock que o Chrome deixa quando fecha abruptamente
_LOCK_FILES = ["SingletonLock", "SingletonCookie", "SingletonSocket",
               "lockfile", ".com.google.Chrome"]


def _limpar_locks() -> None:
    """Remove lock files do Chrome que impedem reuso da pasta de sessão."""
    for nome in _LOCK_FILES:
        for f in SESSION_DIR.glob(nome + "*"):
            try:
                f.unlink(missing_ok=True)
            except Exception:
                pass


def _launch(pw) -> BrowserContext:
    return pw.chromium.launch_persistent_context(
        user_data_dir=str(SESSION_DIR),
        headless=False,
        viewport={"width": 1280, "height": 900},
        locale="pt-BR",
        timezone_id="America/Sao_Paulo",
        args=["--disable-blink-features=AutomationControlled"],
    )


def criar_contexto() -> tuple:
    """
    Abre Chromium com contexto persistente (sessão salva entre execuções).
    Se falhar por lock file do Chrome, limpa e tenta novamente.
    Retorna (playwright, context, page).
    """
    SESSION_DIR.mkdir(exist_ok=True)
    pw = sync_playwright().start()
    try:
        context: BrowserContext = _launch(pw)
    except Exception as e:
        if "closed" in str(e).lower() or "lock" in str(e).lower() or "target" in str(e).lower():
            # Lock file de instância anterior — limpa e tenta de novo
            _limpar_locks()
            time.sleep(1)
            try:
                context = _launch(pw)
            except Exception:
                pw.stop()
                raise
        else:
            pw.stop()
            raise

    context.add_init_script(
        "Object.defineProperty(navigator, 'webdriver', {get: () => undefined})"
    )
    page: Page = context.new_page()
    return pw, context, page


def fechar(pw, context) -> None:
    context.close()
    pw.stop()
