"""
Handler para formulários Greenhouse.
Preenche e submete candidaturas em boards.greenhouse.io e variantes.
"""
import time
import random
import logging
from pathlib import Path
from playwright.sync_api import Page

BASE_DIR = Path(__file__).parent.parent
CURRICULO_PATH = BASE_DIR / "data" / "curriculo.pdf"
logger = logging.getLogger("bot_curriculo")

# Seletores principais do formulário Greenhouse
SEL_FIRST   = "#first_name, input[name='job_application[first_name]']"
SEL_LAST    = "#last_name,  input[name='job_application[last_name]']"
SEL_EMAIL   = "#email,      input[name='job_application[email]']"
SEL_PHONE   = "#phone,      input[name='job_application[phone]']"
SEL_RESUME  = "input[type='file'][name*='resume'], input[type='file'][id*='resume']"
SEL_LINKEDIN= "input[id*='linkedin'], input[placeholder*='LinkedIn']"
SEL_SUBMIT  = "button[type='submit'], input[type='submit'], .apply-button"

GH_DOMAINS  = ("greenhouse.io", "boards.greenhouse.io", "boards.eu.greenhouse.io")


def e_greenhouse(url: str) -> bool:
    return any(d in url for d in GH_DOMAINS)


def candidatar_greenhouse(page: Page, url: str, perfil: dict,
                           config: dict, dry_run: bool = False,
                           debug_mode: bool = False) -> str:
    """
    Preenche e submete formulário Greenhouse.
    Retorna: 'enviada', 'dry_run' ou 'erro'.
    """
    from src.utils import WEB_MODE, write_web_msg
    from src import respostas as resp_mod

    logger.info(f"  Greenhouse: acessando {url}")
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=30000)
        time.sleep(random.uniform(2, 3.5))

        # Verifica se chegou num formulário real
        if not page.query_selector(SEL_FIRST + ", " + SEL_EMAIL):
            logger.warning("  Greenhouse: formulário não encontrado na página.")
            return "erro"

        # ── Nome ──────────────────────────────────────────────────────────────
        nome_partes = perfil.get("nome_completo", "").split()
        primeiro    = nome_partes[0] if nome_partes else ""
        sobrenome   = " ".join(nome_partes[1:]) if len(nome_partes) > 1 else ""

        _fill(page, SEL_FIRST, primeiro,   config)
        _fill(page, SEL_LAST,  sobrenome,  config)

        # ── E-mail ────────────────────────────────────────────────────────────
        _fill(page, SEL_EMAIL, perfil.get("email", ""), config)

        # ── Telefone ──────────────────────────────────────────────────────────
        tel = perfil.get("telefone", {})
        fone = tel.get("ddd", "") + tel.get("numero", "")
        _fill(page, SEL_PHONE, fone, config)

        # ── LinkedIn ──────────────────────────────────────────────────────────
        linkedin = perfil.get("linkedin_url", "")
        if linkedin:
            _fill(page, SEL_LINKEDIN, linkedin, config)

        # ── Resume ────────────────────────────────────────────────────────────
        if CURRICULO_PATH.exists():
            try:
                inp = page.query_selector(SEL_RESUME)
                if inp:
                    inp.set_input_files(str(CURRICULO_PATH))
                    logger.info("  Greenhouse: currículo anexado.")
                    time.sleep(random.uniform(1.5, 2.5))
            except Exception as e:
                logger.warning(f"  Greenhouse: erro no upload do currículo: {e}")

        # ── Perguntas customizadas ─────────────────────────────────────────────
        _preencher_custom(page, config, resp_mod)

        if dry_run:
            logger.info("  Greenhouse [DRY-RUN]: NÃO enviado.")
            return "dry_run"

        if debug_mode:
            logger.info("  Greenhouse [DEBUG]: formulário pronto — aguardando aprovação.")
            if WEB_MODE:
                write_web_msg({
                    "type": "debug_review",
                    "vaga": {"titulo": url.split("/")[-2] or "Greenhouse", "empresa": "Greenhouse", "url": url},
                })
                resp = read_web_response()
                if resp.get("action") == "skip":
                    return "pulada"
            else:
                r = input("  [DEBUG] Enviar Greenhouse? (s/N) > ").strip().lower()
                if r != "s":
                    return "pulada"

        # ── Submissão ─────────────────────────────────────────────────────────
        time.sleep(random.uniform(1.0, 2.0))
        btn = page.query_selector(SEL_SUBMIT)
        if btn and btn.is_visible() and btn.is_enabled():
            btn.click()
            time.sleep(random.uniform(2.5, 4.0))
            logger.info("  Greenhouse: candidatura enviada.")
            if WEB_MODE:
                write_web_msg({"type": "log", "message": "Greenhouse: candidatura enviada!", "level": "info"})
            return "enviada"

        logger.warning("  Greenhouse: botão de envio não encontrado.")
        return "erro"

    except Exception as e:
        logger.error(f"  Greenhouse: erro inesperado: {e}")
        return "erro"


# ── helpers ───────────────────────────────────────────────────────────────────

def _fill(page: Page, selector: str, valor: str, config: dict) -> bool:
    """Encontra o primeiro seletor visível e preenche com digitação humana."""
    if not valor:
        return False
    for sel in selector.split(","):
        el = page.query_selector(sel.strip())
        if el and el.is_visible() and el.is_enabled():
            current = el.input_value() or ""
            if current.strip() and current.strip() != valor:
                # já preenchido com valor diferente — pula
                return False
            if current.strip() == valor:
                return True  # já correto
            return _digitar(page, el, valor, config)
    return False


def _digitar(page: Page, el, valor: str, config: dict) -> bool:
    """Digita com delays variáveis imitando humano."""
    try:
        c = config.get("comportamento", {})
        delay_base = c.get("delay_por_caractere", 0.05)
        el.click()
        el.fill("")
        time.sleep(random.uniform(0.15, 0.4))
        for char in valor:
            d = max(0.02, delay_base + random.uniform(-delay_base * 0.3, delay_base * 0.8))
            el.type(char, delay=int(d * 1000))
            if random.random() < 0.06:
                time.sleep(random.uniform(0.15, 0.5))
        for evt in ("input", "change", "blur"):
            try:
                el.evaluate(f"el => el.dispatchEvent(new Event('{evt}',{{bubbles:true}}))")
            except Exception:
                pass
        time.sleep(random.uniform(0.2, 0.5))
        return True
    except Exception:
        return False


def _preencher_custom(page: Page, config: dict, resp_mod) -> None:
    """Tenta preencher perguntas customizadas Greenhouse via respostas.resolver."""
    excluidos = {"first_name", "last_name", "email", "phone"}
    try:
        for inp in page.query_selector_all("input[type='text']:not(#first_name):not(#last_name)"):
            try:
                if not inp.is_visible() or inp.is_enabled() is False:
                    continue
                if inp.input_value().strip():
                    continue
                inp_id = inp.get_attribute("id") or ""
                if any(x in inp_id for x in excluidos):
                    continue
                label_el = page.query_selector(f"label[for='{inp_id}']") if inp_id else None
                label = (label_el.inner_text().strip() if label_el else
                         inp.get_attribute("placeholder") or inp.get_attribute("aria-label") or "")
                if not label:
                    continue
                resposta = resp_mod.resolver(label)
                if resposta:
                    _digitar(page, inp, str(resposta), config)
            except Exception:
                pass
        # Selects
        for sel_el in page.query_selector_all("select"):
            try:
                if not sel_el.is_visible():
                    continue
                val = sel_el.input_value() or ""
                if val and val not in ("", "Select..."):
                    continue
                inp_id = sel_el.get_attribute("id") or ""
                label_el = page.query_selector(f"label[for='{inp_id}']") if inp_id else None
                label = label_el.inner_text().strip() if label_el else ""
                opcoes = [o.inner_text().strip() for o in sel_el.query_selector_all("option") if o.get_attribute("value")]
                if label and opcoes:
                    resposta = resp_mod.resolver(label, opcoes=opcoes, tipo="select")
                    if resposta:
                        sel_el.select_option(label=resposta)
                        time.sleep(0.4)
            except Exception:
                pass
    except Exception:
        pass
