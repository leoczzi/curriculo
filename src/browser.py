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

    context.add_init_script(r"""
// ── Anti-detecção: mascara sinais de automação ─────────────────────────────

// 1. Remove navigator.webdriver
Object.defineProperty(navigator, 'webdriver', { get: () => undefined });

// 2. Simula plugins reais (Chrome real tem 3+ plugins)
Object.defineProperty(navigator, 'plugins', {
    get: () => {
        const arr = [
            { name: 'Chrome PDF Plugin',   filename: 'internal-pdf-viewer',   description: 'Portable Document Format' },
            { name: 'Chrome PDF Viewer',   filename: 'mhjfbmdgcfjbbpaeojofohoefgiehjai', description: '' },
            { name: 'Native Client',       filename: 'internal-nacl-plugin',   description: '' },
        ];
        arr.item   = i => arr[i];
        arr.refresh = () => {};
        Object.setPrototypeOf(arr, PluginArray.prototype);
        return arr;
    }
});

// 3. Simula mimeTypes
Object.defineProperty(navigator, 'mimeTypes', {
    get: () => {
        const arr = [{ type: 'application/pdf', suffixes: 'pdf', description: '', enabledPlugin: {} }];
        arr.item = i => arr[i];
        Object.setPrototypeOf(arr, MimeTypeArray.prototype);
        return arr;
    }
});

// 4. Idiomas realistas
Object.defineProperty(navigator, 'languages', { get: () => ['pt-BR', 'pt', 'en-US', 'en'] });

// 5. Hardware fingerprint plausível
Object.defineProperty(navigator, 'hardwareConcurrency', { get: () => 8 });
Object.defineProperty(navigator, 'deviceMemory',        { get: () => 8 });
Object.defineProperty(navigator, 'platform',            { get: () => 'Win32' });

// 6. Remove rastros do Chrome DevTools Protocol
delete window.cdc_adoQpoasnfa76pfcZLmcfl_Array;
delete window.cdc_adoQpoasnfa76pfcZLmcfl_Promise;
delete window.cdc_adoQpoasnfa76pfcZLmcfl_Symbol;

// 7. Permissions API (some sites check this)
if (navigator.permissions && navigator.permissions.query) {
    const origQuery = navigator.permissions.query.bind(navigator.permissions);
    navigator.permissions.query = params =>
        params.name === 'notifications'
            ? Promise.resolve({ state: Notification.permission })
            : origQuery(params);
}

// 8. WebGL renderer realista (evita renderer "SwiftShader" que é virtual)
try {
    const getParam = WebGLRenderingContext.prototype.getParameter;
    WebGLRenderingContext.prototype.getParameter = function(param) {
        if (param === 37445) return 'Intel Inc.';
        if (param === 37446) return 'Intel Iris OpenGL Engine';
        return getParam.call(this, param);
    };
} catch(_) {}

// 9. Oculta propriedades de automação no chrome object
if (window.chrome) {
    window.chrome.app = { isInstalled: false, InstallState: {}, RunningState: {} };
}
""")  # noqa: E501
    page: Page = context.new_page()
    return pw, context, page


def fechar(pw, context) -> None:
    context.close()
    pw.stop()
