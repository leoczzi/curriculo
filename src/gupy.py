"""
Handler para formulários Gupy (portal.gupy.io e subdomínios).
Gupy requer autenticação — o bot tenta candidatar via fluxo de login/guest.
"""
import time
import random
import logging
from pathlib import Path
from playwright.sync_api import Page
from src.utils import WEB_MODE, write_web_msg, read_web_response

BASE_DIR = Path(__file__).parent.parent
CURRICULO_PATH = BASE_DIR / "data" / "curriculo.pdf"
logger = logging.getLogger("bot_curriculo")

GUPY_DOMAINS = ("gupy.io", "vagas.com.br")

# Seletores Gupy
SEL_BTN_CANDIDATAR = "[data-testid='candidature-button'], button:has-text('Candidatar'), a:has-text('Candidatar-se')"
SEL_INPUT_EMAIL    = "input[type='email'], input[name='email'], input[placeholder*='email']"
SEL_INPUT_NOME     = "input[name='name'], input[placeholder*='nome'], input[placeholder*='Nome']"
SEL_BTN_CONTINUAR  = "button[type='submit'], button:has-text('Continuar'), button:has-text('Próximo')"
SEL_UPLOAD_CV      = "input[type='file']"


def e_gupy(url: str) -> bool:
    return any(d in url for d in GUPY_DOMAINS)


def candidatar_gupy(page: Page, url: str, perfil: dict,
                    config: dict, dry_run: bool = False,
                    debug_mode: bool = False) -> str:
    """
    Tenta candidatar em vaga Gupy.
    Retorna: 'enviada', 'dry_run', 'pulada' (intervenção necessária) ou 'erro'.
    """
    from src.utils import WEB_MODE, write_web_msg, read_web_response
    from src import respostas as resp_mod
    from src.respostas import PularVaga

    logger.info(f"  Gupy: acessando {url}")
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=30000)
        time.sleep(random.uniform(2, 3))

        # Tenta clicar no botão de candidatar
        btn = page.query_selector(SEL_BTN_CANDIDATAR)
        if btn and btn.is_visible():
            btn.click()
            time.sleep(random.uniform(1.5, 2.5))

        # Verifica se pediu login — se sim, pede intervenção ao usuário
        if _requer_login(page):
            logger.info("  Gupy: requer login — pedindo intervenção do usuário.")
            if WEB_MODE:
                write_web_msg({
                    "type": "intervention",
                    "question": (
                        f"A vaga Gupy requer login no portal:\n{url}\n\n"
                        "Faça login manualmente no navegador e clique 'Confirmar' "
                        "para que o bot continue o preenchimento, ou 'Pular esta vaga'."
                    ),
                    "options": [],
                    "field_type": "gupy_login",
                })
                resp = read_web_response()
                if resp.get("action") in ("skip", "skip_applied"):
                    return "pulada"
                # Usuário confirmou que fez login — continua
                time.sleep(1)

        # Preenche campos básicos que aparecem após login/guest
        email = perfil.get("email", "")
        _preencher(page, SEL_INPUT_EMAIL, email, config)

        nome = perfil.get("nome_completo", "")
        _preencher(page, SEL_INPUT_NOME, nome, config)

        # Upload de currículo
        if CURRICULO_PATH.exists():
            try:
                inp = page.query_selector(SEL_UPLOAD_CV)
                if inp:
                    inp.set_input_files(str(CURRICULO_PATH))
                    logger.info("  Gupy: currículo anexado.")
                    time.sleep(random.uniform(1.5, 2.5))
            except Exception as e:
                logger.warning(f"  Gupy: erro upload: {e}")

        # Perguntas adicionais via resp_mod
        _preencher_questoes(page, config, resp_mod)

        if dry_run:
            logger.info("  Gupy [DRY-RUN]: NÃO enviado.")
            return "dry_run"

        if debug_mode:
            logger.info("  Gupy [DEBUG]: formulário pronto — aguardando aprovação.")
            if WEB_MODE:
                write_web_msg({
                    "type": "debug_review",
                    "vaga": {"titulo": url.split("/")[-1] or "Gupy", "empresa": "Gupy", "url": url},
                })
                resp = read_web_response()
                if resp.get("action") == "skip":
                    return "pulada"
            else:
                r = input("  [DEBUG] Enviar Gupy? (s/N) > ").strip().lower()
                if r != "s":
                    return "pulada"

        # Submissão
        time.sleep(random.uniform(1, 2))
        btn_sub = page.query_selector(SEL_BTN_CONTINUAR)
        if btn_sub and btn_sub.is_visible():
            btn_sub.click()
            time.sleep(random.uniform(2, 4))
            logger.info("  Gupy: candidatura enviada/avançada.")
            if WEB_MODE:
                write_web_msg({"type": "log", "message": "Gupy: candidatura enviada!", "level": "info"})
            return "enviada"

        logger.warning("  Gupy: botão de submissão não encontrado.")
        return "erro"

    except PularVaga:
        return "pulada"
    except Exception as e:
        logger.error(f"  Gupy: erro inesperado: {e}")
        return "erro"


def _requer_login(page: Page) -> bool:
    """Verifica se a página Gupy exige login antes de prosseguir."""
    try:
        texto = (page.query_selector("body") or page).evaluate("el => el.innerText").lower()
        return any(k in texto for k in ("entrar", "login", "criar conta", "sign in", "cadastre"))
    except Exception:
        return False


def _preencher(page: Page, selector: str, valor: str, config: dict) -> bool:
    if not valor:
        return False
    el = page.query_selector(selector)
    if el and el.is_visible() and el.is_enabled() and not el.input_value().strip():
        try:
            c = config.get("comportamento", {})
            d = c.get("delay_por_caractere", 0.05)
            el.click()
            el.fill("")
            time.sleep(random.uniform(0.15, 0.35))
            for char in valor:
                delay = max(0.02, d + random.uniform(-d * 0.3, d * 0.8))
                el.type(char, delay=int(delay * 1000))
            el.evaluate("el => el.dispatchEvent(new Event('blur',{bubbles:true}))")
            time.sleep(0.3)
            return True
        except Exception:
            return False
    return False


def _preencher_questoes(page: Page, config: dict, resp_mod) -> None:
    """Preenche perguntas genéricas visíveis na página Gupy."""
    try:
        for inp in page.query_selector_all("input[type='text'], input[type='number']"):
            try:
                if not inp.is_visible() or inp.input_value().strip():
                    continue
                label_id = inp.get_attribute("id") or ""
                label_el = page.query_selector(f"label[for='{label_id}']") if label_id else None
                label = (label_el.inner_text().strip() if label_el else
                         inp.get_attribute("placeholder") or "")
                if not label:
                    continue
                resposta = resp_mod.resolver(label)
                if resposta:
                    _preencher(page, f"#{label_id}" if label_id else "input[type='text']",
                                str(resposta), config)
            except Exception:
                pass
    except Exception:
        pass
