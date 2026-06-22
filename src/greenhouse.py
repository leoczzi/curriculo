"""
Handler para formulários Greenhouse.

Suporta dois formatos:
  • Clássico  — boards.greenhouse.io (inputs job_application[...], <select> nativos)
  • Novo React — job-boards.greenhouse.io (react-select comboboxes, perguntas question_*)

O novo formato (2026) usa a biblioteca react-select: os "dropdowns" são
<input role="combobox"> dentro de um .select__control; as opções aparecem como
.select__option só depois de focar/digitar. Preenchimento: focar → digitar →
clicar na .select__option correspondente.
"""
import time
import random
import logging
from pathlib import Path
from playwright.sync_api import Page

BASE_DIR = Path(__file__).parent.parent
CURRICULO_PATH = BASE_DIR / "data" / "curriculo.pdf"
logger = logging.getLogger("bot_curriculo")

# Campos básicos (id no novo formato; name no clássico)
SEL_FIRST   = "#first_name, input[name='job_application[first_name]']"
SEL_LAST    = "#last_name,  input[name='job_application[last_name]']"
SEL_EMAIL   = "#email,      input[name='job_application[email]']"
SEL_PHONE   = "#phone,      input[name='job_application[phone]']"
SEL_RESUME  = "input[type='file'][name*='resume'], input[type='file'][id*='resume'], input[type='file']"
SEL_LINKEDIN= "input[id*='linkedin'], input[placeholder*='LinkedIn']"

# Botão de envio (clássico + novo PT/EN)
SEL_SUBMIT  = (
    "button:has-text('Enviar inscrição')",
    "button:has-text('Submit application')",
    "button:has-text('Submit Application')",
    "button[type='submit']",
    "input[type='submit']",
    ".apply-button",
)

GH_DOMAINS  = ("greenhouse.io", "grnh.se")

# IDs/labels que não devem ser tratados como pergunta customizada (já preenchidos)
_BASICOS = {"first_name", "last_name", "email", "phone"}

# Textos que indicam envio bem-sucedido na página de confirmação
_TEXTOS_CONFIRMACAO = (
    "thank you", "obrigado", "application received",
    "candidatura recebida", "successfully submitted",
    "application submitted", "we received your application",
    "you've already applied", "already applied",
    "your application has been", "sua candidatura foi",
    "your information has been submitted",
)


def e_greenhouse(url: str) -> bool:
    return any(d in url for d in GH_DOMAINS)


def candidatar_greenhouse(page: Page, url: str, perfil: dict,
                           config: dict, dry_run: bool = False,
                           debug_mode: bool = False) -> str:
    """
    Preenche e submete formulário Greenhouse (clássico ou novo React).
    Retorna: 'enviada', 'dry_run', 'pulada' ou 'erro'.
    """
    from src.utils import WEB_MODE, write_web_msg, read_web_response
    from src import respostas as resp_mod
    from src.respostas import PularVaga

    logger.info(f"  Greenhouse: acessando {url}")
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=30000)
        time.sleep(random.uniform(2, 3.5))

        # Alguns boards exibem "Apply"/"Candidatar" antes de revelar o formulário
        _revelar_formulario(page)

        # Verifica se chegou num formulário real
        if not page.query_selector("#first_name, #email, input[name='job_application[first_name]'], input[name='job_application[email]']"):
            logger.warning("  Greenhouse: formulário não encontrado na página.")
            return "erro"

        # ── Dados básicos ───────────────────────────────────────────────────────
        nome_partes = perfil.get("nome_completo", "").split()
        primeiro    = nome_partes[0] if nome_partes else ""
        sobrenome   = " ".join(nome_partes[1:]) if len(nome_partes) > 1 else ""

        _fill(page, SEL_FIRST, primeiro,  config)
        _fill(page, SEL_LAST,  sobrenome, config)
        _fill(page, SEL_EMAIL, perfil.get("email", ""), config)

        tel = perfil.get("telefone", {})
        fone = (tel.get("ddd", "") + tel.get("numero", "")).replace(" ", "")
        _fill(page, SEL_PHONE, fone, config)

        linkedin = perfil.get("linkedin_url", "")
        if linkedin:
            _fill(page, SEL_LINKEDIN, linkedin, config)

        # ── Currículo ───────────────────────────────────────────────────────────
        _anexar_curriculo(page)

        # ── Comboboxes (react-select) + perguntas de texto/select ───────────────
        _preencher_react(page, perfil, config, resp_mod)   # novo formato
        _preencher_custom(page, config, resp_mod)          # clássico (selects/text nativos)

        if dry_run:
            logger.info("  Greenhouse [DRY-RUN]: NÃO enviado.")
            return "dry_run"

        if debug_mode:
            logger.info("  Greenhouse [DEBUG]: formulário pronto — aguardando aprovação.")
            if WEB_MODE:
                write_web_msg({
                    "type": "debug_review",
                    "vaga": {"titulo": _titulo_vaga(page) or "Greenhouse", "empresa": "Greenhouse", "url": url},
                })
                resp = read_web_response()
                if resp.get("action") == "skip":
                    return "pulada"
            else:
                r = input("  [DEBUG] Enviar Greenhouse? (s/N) > ").strip().lower()
                if r != "s":
                    return "pulada"

        # ── Submissão ───────────────────────────────────────────────────────────
        MAX_TENTATIVAS_SUBMIT = 4
        for tentativa_submit in range(MAX_TENTATIVAS_SUBMIT):
            time.sleep(random.uniform(1.0, 2.0))
            btn = _encontrar_submit(page)
            if not btn:
                break
            btn.scroll_into_view_if_needed()
            time.sleep(random.uniform(0.4, 0.9))
            try:
                from src.utils import mover_mouse_humano
                box = btn.bounding_box()
                if box:
                    mover_mouse_humano(page,
                                       int(box["x"] + box["width"]  / 2),
                                       int(box["y"] + box["height"] / 2))
                    time.sleep(random.uniform(0.1, 0.3))
            except Exception:
                pass
            btn.click()
            time.sleep(2.5)  # aguarda validação do formulário

            # Verifica código de verificação ANTES de checar confirmação
            if _detectar_codigo_verificacao(page):
                resolvido = _resolver_codigo_verificacao(page, perfil, config)
                if not resolvido:
                    return _perguntar_se_enviado(page, url)
                time.sleep(3)  # aguarda processar o código

            confirmado = _verificar_pos_envio(page, url)
            if confirmado:
                logger.info("  Greenhouse: candidatura enviada e confirmada.")
                if WEB_MODE:
                    write_web_msg({"type": "log", "message": "Greenhouse: candidatura enviada!", "level": "info"})
                return "enviada"

            # Não confirmou — verifica se há campos obrigatórios com erro/vazios
            campos_faltando = _detectar_campos_faltando(page)
            logger.warning(f"  Greenhouse: envio não confirmado (tentativa {tentativa_submit+1}). "
                           f"Campos faltando: {len(campos_faltando)}")

            if campos_faltando:
                if WEB_MODE:
                    write_web_msg({"type": "log",
                                   "message": f"Greenhouse: {len(campos_faltando)} campo(s) obrigatório(s) não preenchido(s) — tentando preencher automaticamente.",
                                   "level": "warning"})
                preencheu = _tentar_preencher_faltando(page, campos_faltando, perfil, config, resp_mod)
                if not preencheu:
                    # Não conseguiu preencher — pede intervenção do usuário
                    logger.warning("  Greenhouse: não conseguiu preencher os campos — pedindo intervenção.")
                    _pedir_intervencao_formulario(page, url, "Há campos obrigatórios não preenchidos. Preencha o formulário no Chrome e clique em 'Confirmar' quando terminar.")
                    # Após intervenção, tenta enviar novamente na próxima iteração
                # Tenta novamente no próximo loop
            else:
                # Sem campos detectados — pode ser erro desconhecido ou carregando
                # Na última tentativa, pede ao usuário para finalizar manualmente
                if tentativa_submit == MAX_TENTATIVAS_SUBMIT - 1:
                    logger.warning("  Greenhouse: não detectou campos faltando mas envio não confirmado — pedindo intervenção.")
                    _pedir_intervencao_formulario(page, url, "O Greenhouse não confirmou o envio. Verifique o formulário no Chrome e finalize manualmente.")
                else:
                    time.sleep(2)  # aguarda mais um pouco e tenta de novo

        # Todas as tentativas esgotadas sem confirmação — pergunta ao usuário
        return _perguntar_se_enviado(page, url)

        logger.warning("  Greenhouse: botão de envio não encontrado.")
        return "erro"

    except PularVaga:
        return "pulada"
    except Exception as e:
        logger.error(f"  Greenhouse: erro inesperado: {e}")
        return "erro"


# ── helpers de página ───────────────────────────────────────────────────────

def _revelar_formulario(page: Page) -> None:
    """Clica botão 'Apply'/'Candidatar' que revela o formulário (alguns boards)."""
    for sel in ("a:has-text('Apply for this job')", "button:has-text('Apply for this job')",
                "#apply_button", "a:has-text('Candidatar')", "button:has-text('Candidatar')"):
        try:
            b = page.query_selector(sel)
            if b and b.is_visible():
                b.click()
                time.sleep(2.5)
                return
        except Exception:
            pass


def _titulo_vaga(page: Page) -> str:
    try:
        return page.evaluate("() => { const h=document.querySelector('h1,h2'); return h?h.innerText.trim():''; }")[:80]
    except Exception:
        return ""


def _anexar_curriculo(page: Page) -> None:
    if not CURRICULO_PATH.exists():
        return
    try:
        inp = page.query_selector(SEL_RESUME)
        if inp:
            inp.set_input_files(str(CURRICULO_PATH))
            logger.info("  Greenhouse: currículo anexado.")
            time.sleep(random.uniform(1.5, 2.5))
    except Exception as e:
        logger.warning(f"  Greenhouse: erro no upload do currículo: {e}")


def _encontrar_submit(page: Page):
    for sel in SEL_SUBMIT:
        try:
            btn = page.query_selector(sel)
            if btn and btn.is_visible() and btn.is_enabled():
                return btn
        except Exception:
            pass
    return None


def _detectar_campos_faltando(page: Page) -> list:
    """
    Detecta campos obrigatórios vazios ou com erro de validação após tentativa de submit.
    Retorna lista de dicts com {id, label, tipo, erro}.
    """
    try:
        return page.evaluate(r"""() => {
            const campos = [];
            const labelOf = (el) => {
                const lblId = el.getAttribute('aria-labelledby');
                if (lblId) { const l = document.getElementById(lblId.split(' ')[0]); if(l) return l.innerText.trim(); }
                if (el.id) { const l = document.querySelector("label[for='" + el.id + "']"); if(l) return l.innerText.trim(); }
                return el.getAttribute('aria-label') || el.placeholder || '';
            };
            const erroOf = (el) => {
                // Procura mensagem de erro próxima ao campo
                let p = el.parentElement;
                for (let i=0; i<6 && p; i++, p=p.parentElement) {
                    const erros = p.querySelectorAll('[aria-invalid="true"],[class*="error"],[class*="invalid"],[id*="error"]');
                    if (erros.length) {
                        const txt = Array.from(erros).map(e => e.innerText.trim()).join(' ');
                        if (txt) return txt.slice(0, 100);
                    }
                }
                return '';
            };
            // Campos com aria-invalid=true
            document.querySelectorAll('[aria-invalid="true"]').forEach(el => {
                if (!el.offsetParent) return;
                const tipo = el.getAttribute('role') === 'combobox' ? 'combobox' :
                             (el.tagName === 'SELECT' ? 'select' : el.getAttribute('type') || 'text');
                campos.push({id: el.id || '', label: labelOf(el).slice(0,80), tipo, erro: erroOf(el), value: el.value || ''});
            });
            // Campos required vazios que ainda não foram pegos
            document.querySelectorAll('input[required],textarea[required],select[required]').forEach(el => {
                if (!el.offsetParent) return;
                if (campos.some(c => c.id && c.id === el.id)) return;
                if (el.value && el.value.trim()) return;
                const tipo = el.getAttribute('role') === 'combobox' ? 'combobox' :
                             (el.tagName === 'SELECT' ? 'select' : el.getAttribute('type') || 'text');
                campos.push({id: el.id || '', label: labelOf(el).slice(0,80), tipo, erro: erroOf(el), value: ''});
            });
            return campos;
        }""")
    except Exception:
        return []


def _tentar_preencher_faltando(page: Page, campos: list, perfil: dict,
                                config: dict, resp_mod) -> bool:
    """
    Tenta preencher os campos faltando com até 3 tentativas por campo.
    Após cada tentativa, verifica se o campo realmente foi preenchido.
    Se 3 tentativas falharem, pede intervenção do usuário para aquele campo.
    Retorna True se todos os campos foram resolvidos (automaticamente ou pelo usuário).
    """
    from src.utils import WEB_MODE, write_web_msg, read_web_response
    from src.respostas import PularVaga

    todos_resolvidos = True

    for c in campos:
        cid   = c.get("id") or ""
        label = c.get("label") or ""
        if not label:
            continue

        sel = f'[id="{cid}"]' if cid else None
        tipo = c.get("tipo", "text")
        preencheu = False

        for tentativa in range(3):
            try:
                el = page.query_selector(sel) if sel else None
                if not el or not el.is_visible():
                    break

                if tipo == "combobox":
                    pv = _valor_do_perfil_gh(label, perfil)
                    valor = pv or resp_mod.resolver(label, tipo="select")
                    if valor and valor != "__READ_FROM_SCREEN__":
                        _selecionar_combobox(page, el, str(valor), config)
                else:
                    pv = _valor_do_perfil_gh(label, perfil)
                    valor = pv or resp_mod.resolver(label)
                    if valor and valor != "__READ_FROM_SCREEN__":
                        _digitar(page, el, str(valor), config)

                time.sleep(0.5)

                # Verifica se realmente foi preenchido
                val_atual = page.evaluate(r"""(sel) => {
                    const el = document.querySelector(sel);
                    if (!el) return '';
                    // combobox react-select: lê single-value
                    const c = el.closest('.select__control');
                    const sv = c ? c.querySelector('.select__single-value') : null;
                    if (sv && sv.innerText.trim()) return sv.innerText.trim();
                    return el.value || '';
                }""", sel)

                if val_atual and val_atual.strip():
                    logger.info(f"  Greenhouse: campo '{label[:40]}' preenchido: '{val_atual[:30]}'")
                    preencheu = True
                    break
                else:
                    logger.debug(f"  Greenhouse: tentativa {tentativa+1} falhou para '{label[:40]}'")

            except PularVaga:
                raise
            except Exception as e:
                logger.debug(f"  Greenhouse: erro tentativa {tentativa+1} '{label[:40]}': {e}")

        if not preencheu:
            # 3 tentativas falharam — pede ao usuário
            logger.warning(f"  Greenhouse: não conseguiu preencher '{label[:40]}' — pedindo intervenção.")
            if WEB_MODE:
                write_web_msg({"type": "log",
                               "message": f"Greenhouse: preencha '{label}' no Chrome.",
                               "level": "warning"})
                write_web_msg({
                    "type": "intervention",
                    "question": f"Preencha o campo obrigatório no Chrome: \"{label}\"\nQuando terminar, clique em 'Confirmar' (o bot continuará).",
                    "options": [],
                    "field_type": "greenhouse_campo_manual",
                })
                resp = read_web_response()
                if resp.get("action") in ("skip", "skip_applied"):
                    raise PularVaga(resp.get("action") == "skip_applied")
                # Após intervenção, verifica se foi preenchido
                try:
                    val_pos = page.evaluate(r"""(sel) => {
                        const el = document.querySelector(sel);
                        if (!el) return '';
                        const c = el.closest && el.closest('.select__control');
                        const sv = c ? c.querySelector('.select__single-value') : null;
                        return (sv && sv.innerText.trim()) || el.value || '';
                    }""", sel) if sel else ""
                    if val_pos:
                        logger.info(f"  Greenhouse: campo '{label[:40]}' preenchido pelo usuário: '{val_pos[:30]}'")
                    else:
                        todos_resolvidos = False
                except Exception:
                    todos_resolvidos = False
            else:
                input(f"  [Greenhouse] Preencha '{label}' no Chrome e pressione Enter...")

    return todos_resolvidos


def _pedir_intervencao_formulario(page: Page, url: str, mensagem: str) -> None:
    """Pausa e pede ao usuário que finalize o formulário manualmente no Chrome."""
    from src.utils import WEB_MODE, write_web_msg, read_web_response
    logger.warning(f"  Greenhouse: {mensagem}")
    if WEB_MODE:
        write_web_msg({
            "type": "intervention",
            "question": f"[Greenhouse] {mensagem}",
            "options": [],
            "field_type": "greenhouse_manual",
        })
        resp = read_web_response()
        from src.respostas import PularVaga
        if resp.get("action") in ("skip", "skip_applied"):
            raise PularVaga(resp.get("action") == "skip_applied")
    else:
        input(f"  [Greenhouse] {mensagem}\n  Pressione Enter quando terminar...")


_PADROES_VERIFICACAO = (
    "código de verificação",
    "codigo de verificacao",
    "verification code",
    "confirmar que você é uma pessoa",
    "confirmar que voce e uma pessoa",
    "confirm you are a person",
    "código de 8",
    "8-character code",
    "digit code",
    "enter the code",
    "digite o código",
)


def _detectar_codigo_verificacao(page: Page) -> bool:
    """Retorna True se a página mostra um desafio de código de verificação."""
    try:
        texto = page.evaluate("() => document.body.innerText.toLowerCase()") or ""
        return any(p in texto for p in _PADROES_VERIFICACAO)
    except Exception:
        return False


def _resolver_codigo_verificacao(page: Page, perfil: dict, config: dict) -> bool:
    """
    Detectou pedido de código de verificação no Greenhouse.
    Pede o código ao usuário via popup de intervenção, digita no campo e envia.
    Retorna True se conseguiu submeter o código.
    """
    from src.utils import WEB_MODE, write_web_msg, read_web_response
    logger.warning("  Greenhouse: código de verificação detectado — pedindo ao usuário.")

    email = perfil.get("email", "seu e-mail")
    if WEB_MODE:
        write_web_msg({"type": "log",
                       "message": f"Greenhouse: código de verificação enviado para {email}. Verifique seu e-mail.",
                       "level": "warning"})
        write_web_msg({
            "type": "intervention",
            "question": (
                f"O Greenhouse enviou um código de verificação para {email}.\n"
                "Digite o código de 8 caracteres que você recebeu:"
            ),
            "options": [],
            "field_type": "verification_code",
        })
        resp = read_web_response()
        if resp.get("action") in ("skip", "skip_applied"):
            from src.respostas import PularVaga
            raise PularVaga(resp.get("action") == "skip_applied")
        codigo = (resp.get("value") or "").strip()
    else:
        codigo = input(f"  [Greenhouse] Digite o código de verificação enviado para {email}: ").strip()

    if not codigo:
        logger.warning("  Greenhouse: nenhum código fornecido.")
        return False

    # Procura o campo de input do código na página
    SEL_CODIGO = (
        "input[name*='code'], input[id*='code'], input[placeholder*='code'],"
        "input[placeholder*='código'], input[name*='verification'],"
        "input[type='text'][maxlength='8'], input[type='text'][maxlength='6']"
    )
    try:
        inp = page.query_selector(SEL_CODIGO)
        if not inp:
            # Tenta encontrar qualquer input de texto visível novo na página
            inp = page.evaluate_handle(r"""() => {
                const inputs = Array.from(document.querySelectorAll("input[type='text'],input[type='number']"));
                return inputs.find(i => i.offsetParent && !i.value) || null;
            }""")

        if inp and inp.is_visible():
            _digitar(page, inp, codigo, config)
            time.sleep(0.5)
            # Tenta clicar em botão de confirmar/submit próximo
            for sel_btn in ["button[type='submit']", "button:has-text('Confirmar')",
                            "button:has-text('Verify')", "button:has-text('Submit')",
                            "button:has-text('Enviar')"]:
                btn = page.query_selector(sel_btn)
                if btn and btn.is_visible():
                    btn.click()
                    logger.info(f"  Greenhouse: código '{codigo}' enviado.")
                    return True
    except Exception as e:
        logger.error(f"  Greenhouse: erro ao preencher código: {e}")

    return False


def _perguntar_se_enviado(page: Page, url: str) -> str:
    """
    Pergunta ao usuário se a candidatura foi enviada quando não foi possível
    confirmar automaticamente. Retorna 'enviada' ou 'erro' conforme resposta.
    'erro' mantém o item na fila de execução para nova tentativa.
    """
    from src.utils import WEB_MODE, write_web_msg, read_web_response
    logger.warning("  Greenhouse: confirmação não detectada — perguntando ao usuário.")

    if WEB_MODE:
        write_web_msg({
            "type": "intervention",
            "question": "A candidatura foi enviada com sucesso no Greenhouse? Verifique no Chrome antes de responder.",
            "options": ["Sim, foi enviada", "Não, não foi enviada — manter na fila"],
            "field_type": "confirmacao_envio",
        })
        resp = read_web_response()
        valor = (resp.get("value") or "").lower()
        if "sim" in valor or resp.get("action") == "confirm":
            logger.info("  Greenhouse: usuário confirmou envio.")
            return "enviada"
        else:
            logger.info("  Greenhouse: usuário indicou que NÃO foi enviada — mantendo na fila.")
            return "erro"
    else:
        r = input("  [Greenhouse] A candidatura foi enviada? (s/N) > ").strip().lower()
        return "enviada" if r == "s" else "erro"


def _verificar_pos_envio(page: Page, url: str) -> bool:
    """Aguarda confirmação na página após envio e salva screenshot.

    Retorna True se texto de confirmação foi detectado dentro de 8 s.
    O screenshot é salvo independentemente do resultado.
    """
    job_id = url.rstrip("/").split("/")[-1]
    logs_dir = BASE_DIR / "logs"
    logs_dir.mkdir(exist_ok=True)

    confirmado = False
    for _ in range(8):
        try:
            texto = page.evaluate("() => document.body.innerText.toLowerCase()")
            if any(t in texto for t in _TEXTOS_CONFIRMACAO):
                confirmado = True
                break
        except Exception:
            pass
        time.sleep(1)

    try:
        screenshot_path = logs_dir / f"greenhouse_{job_id}.png"
        page.screenshot(path=str(screenshot_path), full_page=False)
        logger.info(f"  Greenhouse: screenshot salvo em logs/greenhouse_{job_id}.png")
    except Exception as e:
        logger.debug(f"  Greenhouse: erro ao tirar screenshot: {e}")

    return confirmado


# ── novo formato React (react-select) ─────────────────────────────────────────

# Lista ordenada dos campos preenchíveis com seu label e tipo
_JS_LISTAR_CAMPOS = r"""() => {
    const fields = [];
    const labelOf = (el) => {
        const lblId = el.getAttribute('aria-labelledby');
        if (lblId) { const l = document.getElementById(lblId.split(' ')[0]); if (l && l.innerText.trim()) return l.innerText.trim(); }
        if (el.id) { const l = document.querySelector("label[for='" + (window.CSS && CSS.escape ? CSS.escape(el.id) : el.id) + "']"); if (l && l.innerText.trim()) return l.innerText.trim(); }
        return el.getAttribute('aria-label') || el.placeholder || '';
    };
    document.querySelectorAll("input, textarea").forEach(el => {
        const t = (el.getAttribute('type') || (el.tagName==='TEXTAREA'?'textarea':'text')).toLowerCase();
        if (['hidden','file','submit','button','checkbox','radio'].includes(t)) return;
        if (!el.offsetParent) return;
        const combo = el.getAttribute('role') === 'combobox';
        if (combo && !el.id) return;  // ignora o input-espelho sem id do react-select
        fields.push({
            id: el.id || '',
            combo,
            label: labelOf(el).replace(/\s+/g,' ').trim().slice(0,140),
            required: el.required || el.getAttribute('aria-required') === 'true',
            value: el.value || '',
            single: combo ? (() => { const c = el.closest('.select__control'); const sv = c ? c.querySelector('.select__single-value') : null; return sv ? sv.innerText.trim() : ''; })() : ''
        });
    });
    return fields;
}"""


def _preencher_react(page: Page, perfil: dict, config: dict, resp_mod) -> None:
    """Preenche comboboxes react-select e perguntas de texto do novo Greenhouse.

    Estratégia em duas passagens:
    1ª — comboboxes (react-select): podem re-renderizar o DOM ao serem preenchidos
    2ª — inputs de texto/número: re-avalia o DOM após os comboboxes para pegar
         campos que apareceram ou mudaram de estado (ex: end-year--0 ao lado de
         end-month--0 que é um combobox).
    """
    def _processar(campos, apenas_combo: bool):
        for c in campos:
            try:
                cid = c.get("id") or ""
                label = c.get("label") or ""
                if not cid or not label:
                    continue
                if cid in _BASICOS:
                    continue
                is_combo = c.get("combo", False)
                if apenas_combo != is_combo:
                    continue

                # seletor de atributo evita bugs CSS com IDs como "end-year--0"
                el = page.query_selector(f'[id="{cid}"]')
                if not el or not el.is_visible():
                    continue

                required = c.get("required", False)

                if is_combo:
                    if c.get("single"):
                        continue
                    if not required and not resp_mod.tem_resposta(label):
                        continue
                    _preencher_combobox_gh(page, el, label, perfil, config, resp_mod)
                else:
                    if (el.input_value() or "").strip():   # re-lê valor atual
                        continue
                    v = _valor_do_perfil_gh(label, perfil)
                    if not v:
                        if not required and not resp_mod.tem_resposta(label):
                            continue
                        v = resp_mod.resolver(label)
                    if v:
                        _digitar(page, el, str(v), config)
            except Exception as e:
                from src.respostas import PularVaga
                if isinstance(e, PularVaga):
                    raise
                logger.debug(f"  Greenhouse: erro no campo '{c.get('label','')[:40]}': {e}")

    # 1ª passagem: comboboxes
    try:
        campos = page.evaluate(_JS_LISTAR_CAMPOS)
    except Exception:
        return
    _processar(campos, apenas_combo=True)

    # 2ª passagem: texto/número — reavalia o DOM após re-renders dos comboboxes
    try:
        campos = page.evaluate(_JS_LISTAR_CAMPOS)
    except Exception:
        return
    _processar(campos, apenas_combo=False)


def _preencher_combobox_gh(page: Page, el, label: str, perfil: dict,
                            config: dict, resp_mod) -> None:
    """Resolve a resposta e seleciona a opção num combobox react-select."""
    from .utils import normalizar_texto

    # País do telefone: usa o perfil diretamente (não vai pra base de respostas)
    pv = _valor_do_perfil_gh(label, perfil)
    if pv:
        _selecionar_combobox(page, el, str(pv), config)
        return

    # Lê as opções REAIS do dropdown e as envia ao popup (vira um seletor pesquisável).
    # Assim a resposta salva é sempre uma opção válida do site → matching confiável depois.
    opcoes = _ler_opcoes_combobox(page, el)
    if opcoes:
        valor = resp_mod.resolver(label, opcoes=opcoes, tipo="select")
    else:
        valor = resp_mod.resolver(label, tipo="select")
    if not valor:
        return

    # Usuário preencheu diretamente na tela → lê o valor atual do combobox
    if valor == "__READ_FROM_SCREEN__":
        valor_tela = page.evaluate(r"""(el) => {
            const c = el.closest('.select__control');
            const sv = c ? c.querySelector('.select__single-value') : null;
            if (sv && sv.innerText.trim()) return sv.innerText.trim();
            return el.value || '';
        }""", el)
        if valor_tela:
            logger.info(f"  Greenhouse: lido da tela: '{valor_tela[:50]}'")
            resp_mod.atualizar_resposta(label, valor_tela)
        return

    escolhido = _selecionar_combobox(page, el, str(valor), config)

    # Auto-corrige a base: se a opção realmente selecionada no site difere do que
    # estava salvo (ex.: usuário digitou "USP" e o site tem "USP - UNIVERSIDADE..."),
    # grava a opção exata para que as próximas vezes batam direto.
    if escolhido and normalizar_texto(escolhido) != normalizar_texto(str(valor)):
        try:
            resp_mod.atualizar_resposta(label, escolhido)
        except Exception:
            pass


def _ler_opcoes_combobox(page: Page, el) -> list:
    """
    Retorna TODAS as opções do combobox react-select.
    Estratégia 1: React fiber — acessa a lista completa em memória (sem limite DOM).
    Estratégia 2: scroll do menu virtual — percorre o dropdown até esgotar os itens.
    """
    def _extrair(opts_raw):
        out = []
        for o in opts_raw or []:
            if isinstance(o, str):
                out.append(o)
            elif isinstance(o, dict):
                v = o.get("label") or o.get("value") or ""
                if v:
                    out.append(str(v))
        return [x for x in out if x]

    # ── Estratégia 1: React fiber (vai mais fundo no tree e verifica selectProps) ──
    try:
        opts_raw = page.evaluate(r"""(el) => {
            const toLabels = arr => arr.map(o =>
                typeof o === 'string' ? o :
                (o.label !== undefined ? String(o.label) :
                 o.name  !== undefined ? String(o.name)  : String(o.value || ''))
            ).filter(Boolean);

            let node = el;
            for (let i = 0; i < 15 && node; i++, node = node.parentElement) {
                const key = Object.keys(node).find(k =>
                    k.startsWith('__reactFiber') || k.startsWith('__reactInternalInstance'));
                if (!key) continue;
                let fiber = node[key];
                for (let j = 0; j < 60 && fiber; j++, fiber = fiber.return) {
                    // memoizedProps.options
                    const mp = fiber.memoizedProps;
                    if (mp) {
                        if (Array.isArray(mp.options) && mp.options.length > 0)
                            return toLabels(mp.options);
                        // react-select wraps props in selectProps
                        if (mp.selectProps && Array.isArray(mp.selectProps.options) && mp.selectProps.options.length > 0)
                            return toLabels(mp.selectProps.options);
                    }
                    // stateNode props
                    try {
                        const sp = fiber.stateNode && fiber.stateNode.props;
                        if (sp && Array.isArray(sp.options) && sp.options.length > 0)
                            return toLabels(sp.options);
                    } catch(_) {}
                }
            }
            return null;
        }""", el)
        if opts_raw and len(opts_raw) > 0:
            result = _extrair(opts_raw) if isinstance(opts_raw[0], dict) else opts_raw
            if len(result) > 0:
                return result
    except Exception:
        pass

    # ── Estratégia 2: scroll do menu virtual para capturar todos os itens ──
    try:
        el.scroll_into_view_if_needed()
        el.click()
        time.sleep(0.6)

        coletadas: set = set()
        ultima_contagem = -1
        tentativas_sem_novo = 0

        while tentativas_sem_novo < 3:
            novos = page.evaluate(
                "() => Array.from(document.querySelectorAll('.select__option'))"
                ".map(e => e.innerText.trim()).filter(Boolean)"
            )
            for item in novos:
                coletadas.add(item)

            if len(coletadas) == ultima_contagem:
                tentativas_sem_novo += 1
            else:
                tentativas_sem_novo = 0
                ultima_contagem = len(coletadas)

            # Scrolla o menu virtual para revelar mais itens
            scrollou = page.evaluate(r"""() => {
                const menu = document.querySelector('.select__menu-list');
                if (!menu) return false;
                if (menu.scrollTop + menu.clientHeight >= menu.scrollHeight - 2) return false;
                menu.scrollTop += 400;
                return true;
            }""")
            if not scrollou and tentativas_sem_novo >= 1:
                break
            time.sleep(0.15)

        try:
            page.keyboard.press("Escape")
        except Exception:
            pass
        time.sleep(0.2)
        return sorted(coletadas) if coletadas else []
    except Exception:
        return []


def _selecionar_combobox(page: Page, el, valor: str, config: dict) -> str | None:
    """
    Seleciona uma opção num combobox react-select:
    focar → digitar (filtra) → clicar na .select__option correspondente.
    Faz fallback com prefixos cada vez menores se a filtragem zerar as opções.
    Retorna o texto exato da opção clicada, ou None se falhou.
    """
    from .utils import normalizar_texto
    c = config.get("comportamento", {})
    delay_base = c.get("delay_por_caractere", 0.05)
    alvo = normalizar_texto(valor)

    def _digita(texto):
        el.click()
        # limpa o que estiver digitado
        try:
            el.fill("")
        except Exception:
            pass
        for ch in texto:
            d = max(0.02, delay_base + random.uniform(-delay_base * 0.3, delay_base * 0.7))
            el.type(ch, delay=int(d * 1000))
        time.sleep(random.uniform(0.7, 1.1))

    def _clicar_opcao():
        return page.evaluate(r"""(alvo) => {
            const norm = s => s.toLowerCase().normalize('NFD').replace(/[̀-ͯ]/g,'').trim();
            const els = Array.from(document.querySelectorAll('.select__option'));
            if (!els.length) return null;
            const a = norm(alvo);
            // 1) match exato  2) contém  3) primeira opção
            let m = els.find(e => norm(e.innerText) === a)
                 || els.find(e => norm(e.innerText).includes(a) || a.includes(norm(e.innerText)))
                 || els[0];
            m.click();
            return m.innerText.trim();
        }""", alvo)

    try:
        el.scroll_into_view_if_needed()
        # Tenta o texto completo; se zerar opções, encurta o prefixo
        for prefixo in (valor, " ".join(valor.split()[:2]), valor[:4], valor[:2]):
            if not prefixo.strip():
                continue
            _digita(prefixo)
            n = page.evaluate("() => document.querySelectorAll('.select__option').length")
            if n:
                escolhido = _clicar_opcao()
                time.sleep(0.4)
                logger.info(f"  Greenhouse combobox: '{valor}' → '{escolhido}'")
                return escolhido
        logger.info(f"  Greenhouse combobox: nenhuma opção casou para '{valor}'.")
        try:
            page.keyboard.press("Escape")
        except Exception:
            pass
        return None
    except Exception as e:
        logger.debug(f"  Greenhouse combobox erro: {e}")
        return None


def _valor_do_perfil_gh(label: str, perfil: dict) -> str | None:
    """Mapeia label → dado do perfil (sem precisar do banco de respostas)."""
    l = label.lower()
    if l.startswith("nome") or "first name" in l or "primeiro nome" in l:
        return (perfil.get("nome_completo", "").split() or [""])[0]
    if "sobrenome" in l or "last name" in l or "surname" in l:
        partes = perfil.get("nome_completo", "").split()
        return " ".join(partes[1:]) if len(partes) > 1 else ""
    if "e-mail" in l or "email" in l:
        return perfil.get("email", "")
    if "linkedin" in l:
        return perfil.get("linkedin_url", "")
    if l == "país*" or l == "país" or l == "country" or l == "country*":
        # combobox de DDI do telefone
        return perfil.get("pais", "Brasil") or "Brasil"
    return None


# ── formato clássico + utilitários de digitação ───────────────────────────────

def _fill(page: Page, selector: str, valor: str, config: dict) -> bool:
    """Encontra o primeiro seletor visível e preenche com digitação humana."""
    if not valor:
        return False
    for sel in selector.split(","):
        el = page.query_selector(sel.strip())
        if el and el.is_visible() and el.is_enabled():
            current = el.input_value() or ""
            if current.strip() and current.strip() != valor:
                return False
            if current.strip() == valor:
                return True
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
    """Perguntas customizadas do Greenhouse CLÁSSICO (selects e text nativos)."""
    excluidos = {"first_name", "last_name", "email", "phone"}
    try:
        for inp in page.query_selector_all("input[type='text']:not(#first_name):not(#last_name):not([role='combobox'])"):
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
        # Selects nativos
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
