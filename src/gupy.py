"""
Handler para formulários Gupy (portal.gupy.io e subdomínios empresa.gupy.io).
Navega pelos múltiplos passos do formulário Gupy, preenchendo campos automaticamente.
"""
import time
import random
import logging
import re
from pathlib import Path
from playwright.sync_api import Page
from src.utils import WEB_MODE, write_web_msg, read_web_response

BASE_DIR = Path(__file__).parent.parent
CURRICULO_PATH = BASE_DIR / "data" / "curriculo.pdf"
logger = logging.getLogger("bot_curriculo")

GUPY_DOMAINS = ("gupy.io", "vagas.com.br")

# Botões de avançar/continuar no Gupy
SEL_BTN_CONTINUAR = (
    "button:has-text('Salvar e continuar')",
    "button:has-text('Save and continue')",
    "button:has-text('Responder agora')",
    "button:has-text('Answer now')",
    "button:has-text('Continuar')",
    "button:has-text('Avançar')",
    "button:has-text('Próximo')",
    "button:has-text('Próxima')",
    "button:has-text('Continue')",
    "button:has-text('Next')",
    "button:has-text('Salvar')",
    "[data-testid='next-step-button']",
    "button[type='submit']",
    "[data-testid='submit-button']",
)

# Botões de submit final
SEL_BTN_ENVIAR = (
    "button:has-text('Enviar candidatura')",
    "button:has-text('Candidatar-se')",
    "button:has-text('Submit')",
    "button:has-text('Enviar')",
    "[data-testid='submit-button']",
)

# Popups de cookie / notificação a fechar
SEL_COOKIE_ACEITAR = (
    "button:has-text('Aceitar Cookies')",
    "button:has-text('Aceitar')",
    "button:has-text('Accept')",
    "button:has-text('Accept All')",
    ".cookie-accept",
)
SEL_POPUP_FECHAR = (
    "button:has-text('NÃO, OBRIGADO')",
    "button:has-text('Não, obrigado')",
    "button:has-text('Fechar')",
    "button:has-text('Dismiss')",
    "[aria-label='Fechar']",
    ".modal-close",
)


def e_gupy(url: str) -> bool:
    return any(d in url for d in GUPY_DOMAINS)


def candidatar_gupy(page: Page, url: str, perfil: dict,
                    config: dict, dry_run: bool = False,
                    debug_mode: bool = False,
                    sem_linkedin_sso: bool = False) -> str:
    """
    Navega pelo formulário multi-passo do Gupy e preenche automaticamente.
    Em debug_mode: aguarda aprovação manual antes do envio final.
    sem_linkedin_sso=True: pula o login via LinkedIn (para o Executar Fila,
    que não deve abrir o LinkedIn; usa email/senha ou intervenção direta).
    """
    from src import respostas as resp_mod
    from src.respostas import PularVaga

    logger.info(f"  Gupy: acessando {url}")
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=30000)
        time.sleep(random.uniform(2.5, 4))

        # ── 1) Fecha popups de cookie e notificações ───────────────────────────
        _fechar_popups(page)

        # ── 1b) Clica "Candidatar-se" na página da vaga (antes do formulário) ─
        _clicar_candidatar_gupy(page)

        # Após clicar, o Gupy pode redirecionar para login
        if _esta_na_pagina_login(page):
            logou = _fazer_login_gupy(page, perfil, config, sem_linkedin_sso=sem_linkedin_sso)
            if not logou:
                return "pulada"
            time.sleep(2)
            _fechar_popups(page)
            # Retorna à vaga e clica candidatar novamente
            page.goto(url, wait_until="domcontentloaded", timeout=30000)
            time.sleep(2)
            _fechar_popups(page)
            _clicar_candidatar_gupy(page)

        # ── 2) Verifica e resolve login (automático via LinkedIn SSO ou email+senha) ─
        if _esta_na_pagina_login(page):
            logou = _fazer_login_gupy(page, perfil, config, sem_linkedin_sso=sem_linkedin_sso)
            if not logou:
                return "pulada"
            time.sleep(2)
            _fechar_popups(page)
            # Pode ter mudado de URL após login — atualiza a página da vaga
            if page.url != url and "gupy.io" in page.url:
                page.goto(url, wait_until="domcontentloaded", timeout=30000)
                time.sleep(2)
                _fechar_popups(page)

        # ── 3) Loop pelos passos do formulário ────────────────────────────────
        passos = 0
        max_passos = 20

        while passos < max_passos:
            _fechar_popups(page)
            time.sleep(random.uniform(0.8, 1.5))

            # Preenche todos os campos visíveis no passo atual
            _preencher_passo(page, perfil, config, resp_mod)

            # Detecta botão de envio final
            btn_enviar = _encontrar_btn(page, SEL_BTN_ENVIAR)
            if btn_enviar:
                if dry_run:
                    logger.info("  Gupy [DRY-RUN]: NÃO enviado.")
                    return "dry_run"

                if debug_mode:
                    logger.info("  Gupy [DEBUG]: formulário pronto — aguardando aprovação.")
                    if WEB_MODE:
                        write_web_msg({
                            "type": "debug_review",
                            "vaga": {"titulo": "Gupy", "empresa": "Gupy", "url": url},
                        })
                        resp = read_web_response()
                        if resp.get("action") == "skip":
                            return "pulada"
                    else:
                        r = input("  [DEBUG] Enviar Gupy? (s/N) > ").strip().lower()
                        if r != "s":
                            return "pulada"

                time.sleep(random.uniform(0.8, 1.5))
                btn_enviar.click()
                time.sleep(random.uniform(3, 5))
                logger.info("  Gupy: candidatura enviada.")
                if WEB_MODE:
                    write_web_msg({"type": "log", "message": "Gupy: candidatura enviada!", "level": "info"})
                return "enviada"

            # Detecta botão de continuar/avançar
            btn_cont = _encontrar_btn(page, SEL_BTN_CONTINUAR)
            if btn_cont:
                txt_btn = btn_cont.inner_text().strip()[:30]
                logger.info(f"  Gupy: avançando passo {passos + 1} ({txt_btn})")
                btn_cont.click()
                # Espera mais longa após "Responder agora" — perguntas carregam via AJAX
                espera = 4.0 if "responder" in txt_btn.lower() else random.uniform(1.5, 2.5)
                time.sleep(espera)
                passos += 1
                continue

            # Nenhum botão encontrado
            logger.warning(f"  Gupy: nenhum botão de avanço no passo {passos + 1}.")
            break

        logger.warning("  Gupy: atingiu limite de passos.")
        return "erro"

    except PularVaga:
        return "pulada"
    except Exception as e:
        logger.error(f"  Gupy: erro inesperado: {e}")
        return "erro"


# ── helpers ───────────────────────────────────────────────────────────────────

def _clicar_candidatar_gupy(page: Page) -> None:
    """
    Na página da vaga Gupy (/jobs/ID), clica no botão "Candidatar-se"
    para iniciar o fluxo de candidatura. Tenta topo primeiro, depois scroll + topo.
    """
    SELS_APPLY = (
        "button:has-text('Candidatar-se')",
        "a:has-text('Candidatar-se')",
        "button:has-text('Candidatar')",
        "[data-testid='apply-button']",
        "button:has-text('Apply')",
        "a:has-text('Apply')",
    )
    # Tenta no topo primeiro (sem scroll)
    for sel in SELS_APPLY:
        try:
            btn = page.query_selector(sel)
            if btn and btn.is_visible() and btn.is_enabled():
                logger.info(f"  Gupy: clicando '{btn.inner_text().strip()[:30]}' (topo)")
                btn.click()
                time.sleep(random.uniform(2, 3))
                _fechar_popups(page)
                return
        except Exception:
            pass

    # Scroll até o fim e tenta novamente
    page.evaluate("window.scrollTo(0, document.body.scrollHeight)")
    time.sleep(1)
    for sel in SELS_APPLY:
        try:
            btns = page.query_selector_all(sel)
            for btn in btns:
                if btn.is_visible() and btn.is_enabled():
                    logger.info(f"  Gupy: clicando '{btn.inner_text().strip()[:30]}' (rodapé)")
                    btn.click()
                    time.sleep(random.uniform(2, 3))
                    _fechar_popups(page)
                    page.evaluate("window.scrollTo(0, 0)")
                    return
        except Exception:
            pass

    # Volta ao topo independente
    page.evaluate("window.scrollTo(0, 0)")
    time.sleep(0.5)
    logger.info("  Gupy: botão 'Candidatar-se' não encontrado na página da vaga (pode já estar no formulário).")


def _fechar_popups(page: Page) -> None:
    """Fecha cookies, notificações e outros popups que bloqueiam a interação."""
    for sels in (SEL_POPUP_FECHAR, SEL_COOKIE_ACEITAR):
        for sel in sels:
            try:
                btn = page.query_selector(sel)
                if btn and btn.is_visible():
                    btn.click(timeout=2000)
                    time.sleep(0.4)
            except Exception:
                pass


def _clicar_entrar_linkedin_oauth(page: Page) -> None:
    """
    Na página de OAuth do LinkedIn (após clicar 'LinkedIn' no Gupy),
    as credenciais já vêm preenchidas — só precisa clicar 'Entrar'/'Autorizar'.
    """
    SELS = (
        "button:has-text('Entrar')",
        "button:has-text('Sign in')",
        "button:has-text('Autorizar')",
        "button:has-text('Authorize')",
        "button:has-text('Allow')",
        "button:has-text('Permitir')",
        "button[type='submit']",
        "#organic-div button[type='submit']",
        ".sign-in-form__submit-button",
    )
    for _ in range(6):    # tenta até 3s (pode demorar a carregar)
        for sel in SELS:
            try:
                btn = page.query_selector(sel)
                if btn and btn.is_visible() and btn.is_enabled():
                    if "linkedin.com" in page.url or "linkedin" in page.url.lower():
                        logger.info(f"  LinkedIn OAuth: clicando '{btn.inner_text().strip()[:20]}'")
                        btn.click()
                        time.sleep(2)
                        return
            except Exception:
                pass
        time.sleep(0.5)


def _esta_na_pagina_login(page: Page) -> bool:
    """Verifica se o bot caiu na página de login do Gupy."""
    url = page.url
    return "signin" in url or "login" in url or "entrar" in url


def _fazer_login_gupy(page: Page, perfil: dict, config: dict,
                      sem_linkedin_sso: bool = False) -> bool:
    """
    Tenta logar no Gupy. Ordem de prioridade:
    1. LinkedIn SSO — PULADO se sem_linkedin_sso=True (Executar Fila não deve abrir LinkedIn)
    2. Email + Senha (se configurado em perfil.yaml > credenciais_ats > gupy)
    3. Pede intervenção ao usuário
    Retorna True se logou com sucesso.
    """
    logger.info("  Gupy: página de login detectada — tentando autenticar...")
    _fechar_popups(page)

    # ── Estratégia 1: LinkedIn SSO (pulado no Executar Fila) ──────────────
    if sem_linkedin_sso:
        logger.info("  Gupy: LinkedIn SSO desativado (Executar Fila). Tentando email/senha...")
    else:
        try:
            btn_li = page.query_selector("button:has-text('LinkedIn'), a:has-text('LinkedIn')")
            if btn_li and btn_li.is_visible():
                logger.info("  Gupy: clicando botão LinkedIn...")
                btn_li.click()
                time.sleep(3)
                _clicar_entrar_linkedin_oauth(page)
                for _ in range(30):
                    time.sleep(0.5)
                    if "gupy.io" in page.url and not _esta_na_pagina_login(page):
                        logger.info(f"  Gupy: login LinkedIn OK. URL: {page.url}")
                        _fechar_popups(page)
                        return True
                logger.info("  Gupy: LinkedIn SSO não concluiu em 15s.")
        except Exception as e:
            logger.debug(f"  Gupy: erro LinkedIn SSO: {e}")

    # ── Estratégia 2: Email + Senha ────────────────────────────────────────
    creds = perfil.get("credenciais_ats", {}).get("gupy", {})
    email = creds.get("email", "") or perfil.get("email", "")
    senha = creds.get("senha", "")

    if email and senha:
        logger.info("  Gupy: tentando login com email + senha...")
        try:
            # Garante que está na página de login
            if not _esta_na_pagina_login(page):
                page.go_back()
                time.sleep(1)

            inp_email = page.query_selector("input[type='email'], input[name*='email'], input[placeholder*='E-mail'], input[placeholder*='CPF']")
            inp_senha = page.query_selector("input[type='password']")
            btn_entrar = page.query_selector("button:has-text('Acessar conta'), button[type='submit']")

            if inp_email and inp_senha and btn_entrar:
                c = config.get("comportamento", {})
                d = c.get("delay_por_caractere", 0.05)
                inp_email.click(); inp_email.fill("")
                inp_email.type(email, delay=int(d * 1000))
                time.sleep(0.5)
                inp_senha.click(); inp_senha.fill("")
                inp_senha.type(senha, delay=int(d * 1000))
                time.sleep(0.5)
                btn_entrar.click()
                for _ in range(20):
                    time.sleep(0.5)
                    if not _esta_na_pagina_login(page):
                        logger.info("  Gupy: login email/senha OK.")
                        _fechar_popups(page)
                        return True
        except Exception as e:
            logger.debug(f"  Gupy: erro email/senha: {e}")

    # ── Estratégia 3: Pede intervenção do usuário ──────────────────────────
    logger.info("  Gupy: login automático falhou — pedindo intervenção.")
    if WEB_MODE:
        write_web_msg({
            "type": "intervention",
            "question": (
                "O Gupy pediu login. Faça login manualmente no navegador "
                "(use o botão LinkedIn para facilitar) e clique 'Confirmar' "
                "para continuar, ou 'Pular esta vaga'."
            ),
            "options": [], "field_type": "gupy_login",
        })
        resp = read_web_response()
        if resp.get("action") in ("skip", "skip_applied"):
            return False
        _fechar_popups(page)
        return True  # usuário confirmou que logou
    return False


def _requer_login(page: Page) -> bool:
    try:
        texto = page.evaluate("() => document.body.innerText").lower()
        return any(k in texto for k in
                   ("entrar", "login", "criar conta", "sign in", "cadastre", "faça login"))
    except Exception:
        return False


def _encontrar_btn(page: Page, seletores: tuple):
    """Retorna o primeiro botão visível e habilitado da lista."""
    for sel in seletores:
        try:
            btn = page.query_selector(sel)
            if btn and btn.is_visible() and btn.is_enabled():
                return btn
        except Exception:
            pass
    return None


def _preencher_passo(page: Page, perfil: dict, config: dict, resp_mod) -> None:
    """Preenche todos os campos visíveis do passo atual do Gupy."""
    c = config.get("comportamento", {})
    delay_base = c.get("delay_por_caractere", 0.05)

    def _digitar(el, valor: str) -> None:
        try:
            el.click()
            el.fill("")
            time.sleep(random.uniform(0.15, 0.35))
            for char in valor:
                d = max(0.02, delay_base + random.uniform(-delay_base * 0.3, delay_base * 0.8))
                el.type(char, delay=int(d * 1000))
            el.evaluate("el => el.dispatchEvent(new Event('blur',{bubbles:true}))")
            time.sleep(random.uniform(0.2, 0.5))
        except Exception:
            pass

    # Upload de currículo
    if CURRICULO_PATH.exists():
        for inp in page.query_selector_all("input[type='file']"):
            try:
                if inp.is_visible() or inp.is_enabled():
                    inp.set_input_files(str(CURRICULO_PATH))
                    logger.info("  Gupy: currículo anexado.")
                    time.sleep(1.5)
                    break
            except Exception:
                pass

    # Campos de texto / número
    # OBS: o Gupy usa type="input" (inválido → tratado como text) em alguns campos
    # como a pretensão salarial. Por isso varremos todos os <input> e filtramos por tipo.
    _TIPOS_PULAR = {"checkbox", "radio", "file", "submit", "button", "hidden", "reset", "image"}
    for inp in page.query_selector_all("input, textarea"):
        try:
            if not inp.is_visible() or not inp.is_enabled():
                continue
            itype = (inp.get_attribute("type") or "text").lower()
            if itype in _TIPOS_PULAR:
                continue
            if inp.input_value().strip():
                continue
            label = _obter_label_gupy(page, inp)
            if not label:
                continue
            # Pula campos opcionais vazios
            if "opcional" in label.lower() or "optional" in label.lower():
                continue
            # Dados do perfil diretamente
            v = _valor_do_perfil(label, perfil)
            if not v:
                v = resp_mod.resolver(label)
            if v:
                logger.info(f"  Gupy campo texto: '{label[:50]}' → '{str(v)[:40]}'")
                _digitar(inp, str(v))
            else:
                logger.info(f"  Gupy campo texto sem resposta: '{label[:50]}'")
        except Exception:
            pass

    # Selects / dropdowns
    for sel_el in page.query_selector_all("select"):
        try:
            if not sel_el.is_visible():
                continue
            atual = sel_el.input_value() or ""
            if atual and atual not in ("", "Selecione", "Select"):
                continue
            label = _obter_label_gupy(page, sel_el)
            # Pula campos opcionais vazios — não precisa preencher
            if "opcional" in label.lower() or "optional" in label.lower():
                continue
            opcoes = [o.inner_text().strip()
                      for o in sel_el.query_selector_all("option")
                      if o.get_attribute("value")]
            if label and opcoes:
                resposta = resp_mod.resolver(label, opcoes=opcoes, tipo="select")
                if resposta:
                    logger.info(f"  Gupy select: '{label[:50]}' → '{resposta[:40]}'")
                    sel_el.select_option(label=resposta)
                    time.sleep(0.4)
                else:
                    logger.info(f"  Gupy select sem resposta: '{label[:50]}' opcoes={opcoes[:3]}")
        except Exception:
            pass

    # Radio buttons — abordagem 1: fieldset/legend (LinkedIn/Workable)
    for group in page.query_selector_all("fieldset, [role='radiogroup']"):
        try:
            legend = group.query_selector("legend, [role='group'] label")
            pergunta = legend.inner_text().strip() if legend else ""
            if not pergunta:
                continue
            radios = group.query_selector_all("input[type='radio'], [role='radio']")
            if any(r.is_checked() for r in radios):
                continue
            opcoes = []
            for r in radios:
                rid = r.get_attribute("id") or ""
                lbl = page.query_selector(f"label[for='{rid}']")
                opcoes.append(lbl.inner_text().strip() if lbl else "")
            resposta = resp_mod.resolver(pergunta, opcoes=[o for o in opcoes if o], tipo="radio")
            if resposta:
                for r in radios:
                    rid = r.get_attribute("id") or ""
                    lbl = page.query_selector(f"label[for='{rid}']")
                    if lbl and lbl.inner_text().strip() == resposta:
                        r.click()
                        time.sleep(0.4)
                        break
        except Exception:
            pass

    # Radio buttons — abordagem 2: JavaScript abrangente (Gupy perguntas empresa)
    # Funciona com qualquer estrutura React/HTML sem depender de fieldset/legend
    try:
        grupos = page.evaluate("""() => {
            const map = {};
            document.querySelectorAll("input[type='radio']").forEach(r => {
                if (!r.offsetParent && !r.closest('[style*="visible"]')) return;
                const name = r.name || r.id || 'g_' + Math.random();
                if (!map[name]) map[name] = {radios: [], pergunta: ''};
                // Texto da opção: closest label (Gupy) → label[for] → parentElement
                let optText = '';
                const lblPai = r.closest('label');
                if (lblPai) optText = lblPai.innerText.trim();
                if (!optText && r.id) {
                    const l = document.querySelector("label[for='" + r.id + "']");
                    if (l) optText = l.innerText.trim();
                }
                if (!optText && r.parentElement) optText = r.parentElement.innerText.trim();
                map[name].radios.push({id: r.id, name: r.name, value: r.value, checked: r.checked, optText});
            });
            // Para cada grupo, sobe o DOM até encontrar o texto da pergunta
            Object.values(map).forEach(g => {
                const first = document.querySelector("input[name='" + g.radios[0]?.name + "']")
                            || document.getElementById(g.radios[0]?.id);
                if (!first) return;
                let p = first.parentElement;
                for (let i = 0; i < 15 && p; i++, p = p.parentElement) {
                    // Procura em irmãos anteriores
                    let sib = p.previousElementSibling;
                    while (sib) {
                        const t = sib.innerText ? sib.innerText.trim() : '';
                        if (t.length > 8 && !sib.querySelector('input,button')) {
                            g.pergunta = t.slice(0, 200);
                            return;
                        }
                        sib = sib.previousElementSibling;
                    }
                    // Procura dentro do pai (excluindo o próprio grupo)
                    const tags = p.querySelectorAll('p,h1,h2,h3,h4,h5,span[class*="title"],span[class*="label"],div[class*="title"]');
                    for (const tag of tags) {
                        const t = tag.innerText ? tag.innerText.trim() : '';
                        if (t.length > 8 && !tag.querySelector('input')) {
                            g.pergunta = t.slice(0, 200);
                            return;
                        }
                    }
                }
            });
            return Object.entries(map).map(([name, g]) => ({name, pergunta: g.pergunta, radios: g.radios}));
        }""")

        for grupo in grupos:
            try:
                pergunta = grupo.get("pergunta", "")
                radios_info = grupo.get("radios", [])
                if not pergunta or not radios_info:
                    continue
                # Pula se já marcado
                if any(r["checked"] for r in radios_info):
                    continue
                opcoes = [r["optText"] for r in radios_info if r.get("optText")]
                if not opcoes:
                    continue
                logger.info(f"  Gupy radio: '{pergunta[:60]}' | opcoes={opcoes}")
                resposta = resp_mod.resolver(pergunta, opcoes=opcoes, tipo="radio")
                if resposta:
                    alvo = resposta.strip().upper()
                    for r_info in radios_info:
                        if r_info.get("optText", "").strip().upper() != alvo:
                            continue
                        if _clicar_radio_gupy(page, r_info):
                            logger.info(f"  Gupy radio: '{alvo}' selecionado")
                            time.sleep(0.5)
                        break
            except Exception:
                pass
    except Exception:
        pass


def _clicar_radio_gupy(page: Page, r_info: dict) -> bool:
    """
    Clica um radio do Gupy. Os radios das "perguntas da empresa" NÃO têm id;
    são identificados por name + value. A <input> em si fica escondida atrás de
    um <span>/<svg>, então clicamos no <label> que a envolve (clique visível).
    Ordem: label que contém o input (name+value) → input direto → id.
    """
    name = r_info.get("name") or ""
    value = r_info.get("value") or ""
    rid = r_info.get("id") or ""

    # 1) Clica no <label> que envolve o input correto (clique no elemento visível)
    if name and value:
        try:
            ok = page.evaluate(
                """([n, v]) => {
                    const inp = document.querySelector(
                        "input[type='radio'][name='" + n + "'][value='" + v + "']");
                    if (!inp) return false;
                    const lbl = inp.closest('label') || inp;
                    lbl.click();
                    return true;
                }""",
                [name, value],
            )
            if ok:
                return True
        except Exception:
            pass

    # 2) Clica diretamente no input via seletor name+value
    if name and value:
        try:
            el = page.query_selector(f"input[type='radio'][name='{name}'][value='{value}']")
            if el:
                el.click(force=True)
                return True
        except Exception:
            pass

    # 3) Fallback por id (estruturas que tenham id)
    if rid:
        try:
            el = page.query_selector(f"#{rid}")
            if el:
                el.click()
                return True
        except Exception:
            pass
    return False


def _obter_label_gupy(page: Page, el) -> str:
    """Extrai label de um campo Gupy com múltiplos fallbacks."""
    try:
        el_id = el.get_attribute("id") or ""
        if el_id:
            lbl = page.query_selector(f'label[for="{el_id}"]')
            if lbl:
                return lbl.inner_text().strip()
        # Ancestral até 5 níveis
        texto = el.evaluate("""el => {
            let p = el.parentElement;
            for (let i=0; i<5 && p; i++, p=p.parentElement) {
                let l = p.querySelector('label, legend, [class*="label"], [class*="title"]');
                if (l && l.innerText.trim()) return l.innerText.trim();
            }
            return '';
        }""")
        if texto:
            return texto.strip()
        return (el.get_attribute("placeholder") or
                el.get_attribute("aria-label") or
                el.get_attribute("name") or "")
    except Exception:
        return ""


def _valor_do_perfil(label: str, perfil: dict) -> str | None:
    """Mapeia label para dados do perfil sem precisar do banco de respostas."""
    l = label.lower()
    if any(k in l for k in ("nome", "name", "primeiro")):
        return perfil.get("nome_completo", "").split()[0]
    if any(k in l for k in ("sobrenome", "last name", "surname")):
        partes = perfil.get("nome_completo", "").split()
        return " ".join(partes[1:]) if len(partes) > 1 else ""
    if "email" in l or "e-mail" in l:
        return perfil.get("email", "")
    if any(k in l for k in ("telefone", "phone", "celular", "whatsapp")):
        tel = perfil.get("telefone", {})
        return tel.get("ddd", "") + tel.get("numero", "")
    if any(k in l for k in ("cidade", "city")):
        return perfil.get("cidade", "")
    if any(k in l for k in ("linkedin",)):
        return perfil.get("linkedin_url", "")
    return None
