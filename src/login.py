import time
import logging
from playwright.sync_api import Page

logger = logging.getLogger("bot_curriculo")

LINKEDIN_FEED = "https://www.linkedin.com/feed"
LINKEDIN_LOGIN = "https://www.linkedin.com/login"
# Seletor que indica sessão ativa
SELETOR_LOGADO = "div.global-nav__me-photo, img.global-nav__me-photo, [data-control-name='nav.settings']"


def esta_logado(page: Page) -> bool:
    try:
        page.goto(LINKEDIN_FEED, timeout=15000, wait_until="domcontentloaded")
        time.sleep(2)
        return page.url.startswith("https://www.linkedin.com/feed")
    except Exception:
        return False


def garantir_login(page: Page) -> None:
    """
    Verifica se já está logado via sessão persistida.
    Se não, abre a página de login e aguarda o usuário logar manualmente.
    """
    logger.info("Verificando sessão do LinkedIn...")
    if esta_logado(page):
        logger.info("Sessão ativa encontrada — login não necessário.")
        return

    logger.info("Sessão não encontrada. Abrindo LinkedIn para login manual...")
    print("\n" + "=" * 60)
    print("LOGIN NECESSÁRIO")
    print("=" * 60)
    print("O navegador foi aberto. Por favor:")
    print("  1. Faça login na sua conta LinkedIn")
    print("  2. Complete qualquer verificação de segurança / 2FA / CAPTCHA")
    print("  3. Aguarde chegar na página inicial (feed)")
    print("\nEste script continuará automaticamente após o login.")
    print("=" * 60 + "\n")

    page.goto(LINKEDIN_LOGIN, wait_until="domcontentloaded")

    # Aguarda até o URL ser o feed (login concluído) — timeout de 5 minutos
    for _ in range(300):
        time.sleep(1)
        if page.url.startswith("https://www.linkedin.com/feed"):
            logger.info("Login concluído com sucesso.")
            print("\nLogin detectado! Continuando...\n")
            return

    raise TimeoutError(
        "Timeout aguardando login. Execute novamente e faça login em até 5 minutos."
    )
