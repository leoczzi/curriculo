import time
import logging
import random
from pathlib import Path
from playwright.sync_api import Page
from rich.console import Console
from rich.panel import Panel

from . import rastreamento, respostas
from .utils import aguardar, digitar_devagar, normalizar_texto, WEB_MODE, write_web_msg, read_web_response, atualizar_job_contexto

BASE_DIR = Path(__file__).parent.parent
CURRICULO_PATH = BASE_DIR / "data" / "curriculo.pdf"

logger = logging.getLogger("bot_curriculo")
console = Console()

# Seletores do LinkedIn PT-BR (confirmados via diagnóstico em 2026-06)
# IMPORTANTE: na UI nova o botão de candidatura é um <a>, não <button>,
# com aria-label "Usar a candidatura simplificada para esta vaga".
SEL_BTN_CANDIDATURA = (
    "a[aria-label*='andidatura simplificada'], "
    "button[aria-label*='andidatura simplificada'], "
    "a[aria-label*='asy Apply'], "
    "button[aria-label*='asy Apply'], "
    "button.jobs-apply-button"
)
SEL_MODAL = "div.jobs-easy-apply-modal, div[role='dialog']"
SEL_BTN_AVANCAR = (
    "button[aria-label='Continuar para a próxima etapa'], "
    "button[aria-label='Continue to next step'], "
    "footer button.artdeco-button--primary"
)
SEL_BTN_REVISAR = (
    "button[aria-label='Revisar sua candidatura'], "
    "button[aria-label='Review your application']"
)
SEL_BTN_ENVIAR = (
    "button[aria-label='Enviar candidatura'], "
    "button[aria-label='Submit application']"
)
SEL_BTN_FECHAR = "button[aria-label='Fechar'], button[aria-label='Dismiss']"

# Textos ESPECÍFICOS que o LinkedIn mostra quando você JÁ se candidatou (PT e EN).
# Frases de alta especificidade — não aparecem em descrições normais de vaga.
MARCADORES_JA_CANDIDATADO = (
    "candidatura enviada", "candidatou se", "voce se candidatou",
    "ja se candidatou", "application submitted", "you have applied",
    "you ve applied",
)

# Textos de placeholder de dropdowns (PT e EN) que NÃO contam como resposta.
PLACEHOLDERS_DROPDOWN = {
    "selecionar opcao", "selecione uma opcao", "selecione", "selecione uma",
    "select an option", "select", "choose an option", "escolha uma opcao",
}


class VagaNaoEasyApply(Exception):
    pass


class ErroPreenchimento(Exception):
    pass


class ContaBloqueada(Exception):
    """LinkedIn sinalizou restrição de conta — erros de validação para dados corretos (nome, etc.)."""
    pass


# Flag de sessão: quando True, pula o Easy Apply nativo mas continua tentando ATS externos
_easy_apply_bloqueado: bool = False


_TOKENS_ESCOPO_CAND = {"cientista", "dados", "data", "scientist", "ciencia", "science",
                       "ml", "analytics", "ia", "ai", "llm", "nlp"}
_STOPWORDS_CARGO_CAND = {
    "developer", "desenvolvedor", "engineer", "engenheiro", "senior",
    "specialist", "especialista", "manager", "gerente", "lead", "junior",
    "staff", "principal", "analyst", "analista",
}


def _titulo_tem_keywords(titulo: str, keywords: list) -> bool:
    """True se o título tem tokens relevantes de qualquer palavra-chave configurada."""
    if not titulo:
        return False
    titulo_n = normalizar_texto(titulo)
    # Critério 1: tokens de domínio
    if any(tok in titulo_n.split() for tok in _TOKENS_ESCOPO_CAND):
        return True
    # Critério 2: tokens específicos das keywords (excluindo genéricos)
    if not keywords:
        return False
    titulo_tokens = set(titulo_n.split())
    for kw in keywords:
        kw_tokens = set(normalizar_texto(kw).split()) - _STOPWORDS_CARGO_CAND
        if kw_tokens & titulo_tokens:
            return True
    return False


def bloquear_easy_apply() -> None:
    global _easy_apply_bloqueado
    _easy_apply_bloqueado = True


def easy_apply_esta_bloqueado() -> bool:
    return _easy_apply_bloqueado


# Frases que o LinkedIn exibe quando a conta está restrita e rejeita dados corretos
_FRASES_BAN = (
    "insira um nome valido",
    "insira um sobrenome valido",
    "please enter a valid first name",
    "please enter a valid last name",
    "please enter a valid name",
    "enter a valid first name",
    "enter a valid last name",
)


class VagaRedirecionada(ErroPreenchimento):
    """Modal não abriu — a vaga redireciona para site externo (Workday, Greenhouse, etc.)."""
    def __init__(self, url_externa: str):
        super().__init__("Modal de candidatura não abriu")
        self.url_externa = url_externa


def _salvar_redirecionada(vaga: dict, url_externa: str) -> None:
    """Persiste a vaga que redirecionou para site externo em data/redirecionados.yaml."""
    import yaml
    from datetime import date
    path = BASE_DIR / "data" / "redirecionados.yaml"
    try:
        existentes: list = yaml.safe_load(path.read_text(encoding="utf-8")) or [] if path.exists() else []
    except Exception:
        existentes = []
    # Evita duplicatas pelo job_id
    ids_salvos = {str(e.get("job_id")) for e in existentes}
    if str(vaga["job_id"]) in ids_salvos:
        return
    existentes.append({
        "job_id":       vaga["job_id"],
        "titulo":       vaga["titulo"],
        "empresa":      vaga["empresa"],
        "url_linkedin": vaga["url"],
        "url_externa":  url_externa,
        "data":         str(date.today()),
    })
    path.parent.mkdir(exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        yaml.dump(existentes, f, allow_unicode=True, default_flow_style=False, sort_keys=False)
    logger.info(f"  Link externo salvo em data/redirecionados.yaml: {url_externa}")


def _dump_erro(page: Page, nome: str) -> None:
    """Salva screenshot + HTML para diagnóstico quando algo falha."""
    try:
        png = BASE_DIR / "logs" / f"{nome}.png"
        page.screenshot(path=str(png))
        logger.info(f"  Screenshot de diagnóstico salvo: logs/{png.name}")
    except Exception as e:
        logger.debug(f"Falha ao salvar screenshot: {e}")


def _ja_candidatado(page: Page) -> bool:
    """
    Lê o sinal NATIVO do LinkedIn: a página da vaga mostra "Candidatura enviada"
    / "Candidatou-se" quando você já se candidatou. É a checagem mais confiável.
    Restringe a busca ao topo da vaga para evitar falso positivo na descrição.
    """
    try:
        # tenta a área de ação no topo (onde fica o botão / status); senão, <main>
        alvo = (page.query_selector(".jobs-s-apply, .jobs-apply-button--top-card, "
                                    ".job-details-jobs-unified-top-card__container--two-pane")
                or page.query_selector("main")
                or page)
        texto = normalizar_texto(alvo.inner_text() or "")
        return any(m in texto for m in MARCADORES_JA_CANDIDATADO)
    except Exception:
        return False


def _texto_limpo(texto: str) -> str:
    """Remove duplicação 'X X' que o LinkedIn gera (span visível + visually-hidden)."""
    t = (texto or "").strip()
    linhas = [l.strip() for l in t.split("\n") if l.strip()]
    if linhas:
        t = linhas[0]
    # "E-mail E-mail" -> "E-mail"
    metade = len(t) // 2
    if len(t) % 2 == 1 and t[metade] == " ":
        a, b = t[:metade].strip(), t[metade + 1:].strip()
        if a and a == b:
            return a
    return t


def _e_placeholder(texto: str) -> bool:
    return normalizar_texto(texto) in PLACEHOLDERS_DROPDOWN


def _opcoes_de_select(sel_el) -> list[str]:
    """Texto de cada <option>, excluindo placeholders e vazios."""
    out = []
    for op in sel_el.query_selector_all("option"):
        t = _texto_limpo(op.inner_text())
        if t and not _e_placeholder(t):
            out.append(t)
    return out


def _selecionar_opcao(sel_el, resposta: str, opcoes: list[str]) -> bool:
    """Seleciona a opção de um <select> que melhor corresponde à resposta (texto)."""
    # 1) tenta por label exato
    try:
        sel_el.select_option(label=resposta)
        return True
    except Exception:
        pass
    # 2) compara texto normalizado
    alvo = normalizar_texto(resposta)
    for o in opcoes:
        if normalizar_texto(o) == alvo:
            try:
                sel_el.select_option(label=o)
                return True
            except Exception:
                pass
    # 3) match parcial (a resposta está contida na opção ou vice-versa)
    for o in opcoes:
        no = normalizar_texto(o)
        if alvo and (alvo in no or no in alvo):
            try:
                sel_el.select_option(label=o)
                return True
            except Exception:
                pass
    return False


def _dump_modal_passo(modal) -> None:
    """Salva o HTML do passo atual do modal para diagnóstico de campos."""
    try:
        (BASE_DIR / "logs" / "modal_passo.html").write_text(
            modal.evaluate("el => el.outerHTML"), encoding="utf-8"
        )
    except Exception:
        pass


def _ler_listbox(page: Page, controls_id: str | None) -> list[str]:
    """Lê os textos das opções de um listbox (role='listbox')."""
    try:
        lb = None
        if controls_id:
            lb = page.query_selector(f'[id="{controls_id}"]')
        if not lb:
            lb = page.query_selector("[role='listbox']")
        if not lb:
            return []
        out, seen = [], set()
        for op in lb.query_selector_all("[role='option'], li, .basic-typeahead__selectable"):
            t = _texto_limpo(op.inner_text())
            if t and not _e_placeholder(t) and t not in seen:
                seen.add(t)
                out.append(t)
        return out
    except Exception:
        return []


def _opcoes_de_combobox(page: Page, inp) -> list[str]:
    """Se o input for um combobox/autocomplete, retorna as opções do seu listbox."""
    try:
        role = (inp.get_attribute("role") or "").lower()
        haspopup = (inp.get_attribute("aria-haspopup") or "").lower()
        autocomplete = (inp.get_attribute("aria-autocomplete") or "").lower()
        controls = inp.get_attribute("aria-controls") or inp.get_attribute("aria-owns")
        is_combo = (
            role == "combobox"
            or haspopup in ("listbox", "menu", "true")
            or autocomplete in ("list", "both")
        )
        if not is_combo:
            return []
        opts = _ler_listbox(page, controls)
        if opts:
            return opts
        # abre o combobox e tenta de novo
        inp.click()
        time.sleep(0.6)
        opts = _ler_listbox(page, controls)
        try:
            page.keyboard.press("Escape")
        except Exception:
            pass
        return opts
    except Exception:
        return []


def _preencher_combobox(page: Page, inp, resposta: str, opcoes: list[str],
                        digitar_lento: bool, delay_char: float) -> bool:
    """Abre o combobox, filtra pela resposta e clica na opção correspondente."""
    try:
        inp.click()
        time.sleep(0.4)
        try:
            inp.fill("")
            inp.type(resposta[:25], delay=int(delay_char * 1000) if digitar_lento else 0)
        except Exception:
            pass
        time.sleep(0.7)
        alvo = normalizar_texto(resposta)
        for op in page.query_selector_all("[role='option'], .basic-typeahead__selectable"):
            t = normalizar_texto(_texto_limpo(op.inner_text()))
            if t and (t == alvo or alvo in t or t in alvo):
                op.click()
                return True
        # fallback: primeira opção da lista
        try:
            page.keyboard.press("ArrowDown")
            time.sleep(0.2)
            page.keyboard.press("Enter")
        except Exception:
            pass
        return True
    except Exception:
        return False


def candidatar(vaga: dict, config: dict, dry_run: bool = False) -> str:
    """
    Retorna: 'enviada', 'pulada', 'dry_run', 'erro'
    """
    job_id = vaga["job_id"]
    titulo = vaga["titulo"]
    empresa = vaga["empresa"]

    if rastreamento.ja_aplicou(job_id):
        logger.info(f"Pulando (já aplicada): {titulo} @ {empresa}")
        return "pulada"

    logger.info(f"Candidatando: {titulo} @ {empresa} — {vaga['url']}")

    # Precisamos que a page seja passada — virá do main
    raise NotImplementedError(
        "Use candidatar_com_page() ao invés de candidatar() diretamente."
    )


def candidatar_com_page(page: Page, vaga: dict, config: dict,
                        dry_run: bool = False, debug_mode: bool = False) -> str:
    # Em debug_mode não poluímos o banco — helper local que ignora o registro
    _registrar = (lambda *a, **kw: None) if debug_mode \
                 else rastreamento.registrar
    """
    Faz a candidatura completa para uma vaga com a page do Playwright.
    Retorna: 'enviada', 'pulada', 'dry_run', 'erro'
    """
    job_id = vaga["job_id"]
    titulo = vaga["titulo"]
    empresa = vaga["empresa"]

    # 1) Mesma vaga (mesmo job_id) já registrada — ignorado em debug_mode
    if not debug_mode and rastreamento.ja_aplicou(job_id):
        logger.info(f"Pulando (mesmo job_id já registrado): {titulo} @ {empresa}")
        return "pulada"

    # 2) (Opcional) Mesma função na mesma empresa já ENVIADA com outro job_id (repost).
    #    O sinal nativo do LinkedIn (passo 3, abaixo) é o principal; este é um reforço
    #    para reposts que o LinkedIn não marca. Configurável em config.yaml.
    if not debug_mode and config.get("anti_duplicata", {}).get("por_similaridade_titulo", True):
        meses = config.get("anti_duplicata", {}).get("meses_para_reaplicar", 2)
        dup = rastreamento.ja_aplicou_semelhante(titulo, empresa, meses_reaplicar=meses)
        if dup:
            logger.info(
                f"Pulando (DUPLICATA por similaridade — já enviei para '{dup['titulo']}' @ "
                f"{dup['empresa']} em {dup['data']}, título {dup['score_titulo']}%): {titulo} @ {empresa}"
            )
            _registrar(job_id, titulo, empresa, "duplicada")
            return "duplicada"

    # 3) Blacklist e vaga exclusiva — pula sem abrir
    from .busca import _e_vaga_exclusiva, _tem_palavra_blacklist
    blacklist = config.get("busca", {}).get("palavras_blacklist", [])
    bl_match = _tem_palavra_blacklist(titulo, blacklist)
    if bl_match:
        logger.info(f"Pulando (blacklist '{bl_match}'): {titulo} @ {empresa}")
        _registrar(job_id, titulo, empresa, "pulada")
        return "pulada"

    padrao_excl = _e_vaga_exclusiva(titulo)
    if padrao_excl:
        logger.info(f"Pulando (vaga exclusiva — '{padrao_excl}'): {titulo} @ {empresa}")
        _registrar(job_id, titulo, empresa, "pulada")
        return "pulada"

    logger.info(f"Candidatando: {titulo} @ {empresa}")
    # informa às mensagens de intervenção qual vaga está em andamento nesta thread
    atualizar_job_contexto(titulo, empresa)

    try:
        # Navega para o LinkedIn Jobs com a vaga em destaque no painel lateral.
        # Isso é mais visual que ir direto para /jobs/view/ID/ — o usuário vê
        # a lista de resultados com a vaga selecionada e o bot clicando nela.
        url_com_job = f"https://www.linkedin.com/jobs/search/?currentJobId={job_id}&f_AL=true"
        page.goto(url_com_job, timeout=30000, wait_until="domcontentloaded")
        logger.info("  Lista de vagas carregada, localizando card...")
        time.sleep(random.uniform(2, 3))

        # Tenta clicar no card da vaga na lista lateral (visível para o usuário)
        SEL_CARD_JOB = [
            f"[data-occludable-job-id='{job_id}'] a.job-card-container__link",
            f"[data-occludable-job-id='{job_id}'] a.job-card-list__title--link",
            f"[data-occludable-job-id='{job_id}']",
            f"[data-job-id='{job_id}'] a",
            f"li[data-occludable-job-id='{job_id}']",
        ]
        clicou_card = False
        for sel in SEL_CARD_JOB:
            try:
                card_el = page.query_selector(sel)
                if card_el and card_el.is_visible():
                    card_el.scroll_into_view_if_needed()
                    time.sleep(random.uniform(0.4, 0.8))
                    card_el.click()
                    logger.info("  Card clicado — aguardando painel de detalhes.")
                    time.sleep(random.uniform(1.5, 2.5))
                    clicou_card = True
                    break
            except Exception:
                pass

        if not clicou_card:
            # Fallback: navega direto para a página da vaga
            logger.info("  Card não visível na lista — abrindo página da vaga diretamente.")
            page.goto(vaga["url"], timeout=30000, wait_until="domcontentloaded")
            time.sleep(random.uniform(2, 3))

        logger.info("  Aguardando botão de candidatura...")

        # 3) Sinal NATIVO do LinkedIn: a própria página diz se você já se candidatou.
        if _ja_candidatado(page):
            logger.info(f"Pulando (LinkedIn marca como JÁ CANDIDATADO): {titulo} @ {empresa}")
            _registrar(job_id, titulo, empresa, "duplicada")
            return "duplicada"

        # Localiza e clica no botão de candidatura simplificada (<a> na UI nova)
        try:
            btn = page.wait_for_selector(SEL_BTN_CANDIDATURA, timeout=10000)
            if not btn:
                raise VagaNaoEasyApply("Botão de candidatura simplificada não encontrado")
            logger.info("  Botão de candidatura encontrado — clicando.")
            btn.click()
            aguardar(config)
        except VagaNaoEasyApply:
            if debug_mode:
                # No debug, tenta também botões "Apply" genéricos e links Greenhouse/Gupy
                url_ext = _tentar_botao_apply_externo(page)
                if url_ext:
                    logger.info(f"  [DEBUG] Botão Apply externo encontrado: {url_ext}")
                    raise VagaRedirecionada(url_ext)
            raise
        except Exception:
            _dump_erro(page, f"sem_botao_{job_id}")
            raise VagaNaoEasyApply("Esta vaga não tem Candidatura Simplificada acessível")

        # Aguarda o modal abrir
        try:
            page.wait_for_selector(SEL_MODAL, timeout=10000)
            logger.info("  Modal de candidatura aberto.")

            # Se o Easy Apply foi bloqueado nesta sessão (restrição de conta),
            # fecha o modal e pula — mas Greenhouse/Gupy continuam funcionando
            if _easy_apply_bloqueado:
                logger.warning("  Easy Apply bloqueado nesta sessão — pulando vaga.")
                _fechar_modal(page)
                _registrar(job_id, titulo, empresa, "pulada")
                if WEB_MODE:
                    write_web_msg({"type": "log",
                                   "message": f"Easy Apply bloqueado — pulando: {titulo}",
                                   "level": "warning"})
                return "pulada"
        except Exception:
            _dump_erro(page, f"sem_modal_{job_id}")
            raise VagaRedirecionada(page.url)   # page.url já é o link externo

        # Percorre os passos do formulário
        passos_completados = 0
        max_passos = 25
        retentativas_passo = 0   # tentativas sem avançar (erro de validação)
        max_retentativas = 3     # após isso manda intervenção para o usuário

        while passos_completados < max_passos:
            aguardar(config)
            _preencher_passo_atual(page, config)
            aguardar(config)

            # Verifica qual botão está disponível
            btn_enviar = page.query_selector(SEL_BTN_ENVIAR)
            btn_revisar = page.query_selector(SEL_BTN_REVISAR)
            btn_avancar = _encontrar_btn_avancar(page)

            if btn_enviar:
                if dry_run:
                    logger.info(f"[DRY-RUN] Preenchimento concluído — NÃO enviado.")
                    _fechar_modal(page)
                    _registrar(job_id, titulo, empresa, "dry_run")
                    return "dry_run"
                elif debug_mode:
                    # Debug: formulário preenchido, aguarda aprovação manual do usuário
                    logger.info(f"[DEBUG] Formulário pronto — aguardando aprovação.")
                    if WEB_MODE:
                        write_web_msg({
                            "type": "debug_review",
                            "vaga": {"titulo": titulo, "empresa": empresa, "url": vaga["url"]},
                        })
                        resp = read_web_response()
                        if resp.get("action") == "skip":
                            _fechar_modal(page)
                            return "pulada"
                        # Usuário aprovou — envia
                        status = _enviar_automatico(page, vaga, config)
                    else:
                        print(f"\n[DEBUG] Pronto para enviar: {titulo} @ {empresa}")
                        r = input("Enviar? (s/N) > ").strip().lower()
                        status = _enviar_automatico(page, vaga, config) if r == "s" else "pulada"
                    # debug_mode: só registra se realmente enviou (não polui o banco com testes)
                    if status == "enviada":
                        _registrar(job_id, titulo, empresa, status)
                    return status
                else:
                    status = _enviar_automatico(page, vaga, config)
                    _registrar(job_id, titulo, empresa, status)
                    return status

            elif btn_revisar:
                btn_revisar.click()
                time.sleep(1)
                passos_completados += 1
                retentativas_passo = 0

            elif btn_avancar:
                # Fingerprint do passo: IDs/nomes dos campos de input visíveis.
                # Muito mais confiável que innerText — mensagens de erro de validação
                # aparecem e somem sem mudar quais campos estão no formulário.
                def _fingerprint(modal_el) -> str:
                    if not modal_el:
                        return ""
                    try:
                        return modal_el.evaluate("""el => {
                            return Array.from(el.querySelectorAll(
                                'input:not([type="hidden"]):not([type="file"]), select, textarea'
                            ))
                            .filter(i => i.offsetParent !== null)
                            .map(i => i.id || i.name || i.getAttribute('placeholder') || '')
                            .filter(Boolean)
                            .sort()
                            .join('|');
                        }""")
                    except Exception:
                        return ""

                try:
                    modal_el = page.query_selector(SEL_MODAL)
                    snap_antes    = _fingerprint(modal_el)
                    snap_text_ant = modal_el.evaluate("el => el.innerText") if modal_el else ""
                except Exception:
                    snap_antes = snap_text_ant = ""

                btn_avancar.click()
                time.sleep(2.0)

                try:
                    modal_el2  = page.query_selector(SEL_MODAL)
                    snap_depois    = _fingerprint(modal_el2)
                    snap_text_dep  = modal_el2.evaluate("el => el.innerText") if modal_el2 else ""
                except Exception:
                    snap_depois = snap_text_dep = snap_antes

                # Consideramos que avançou se os CAMPOS mudaram (não apenas o texto)
                avancou = (snap_antes != snap_depois) if (snap_antes or snap_depois) \
                          else (snap_text_ant != snap_text_dep)

                if avancou:
                    passos_completados += 1
                    retentativas_passo = 0
                    logger.info(f"  Avançou para o passo {passos_completados + 1}.")
                else:
                    retentativas_passo += 1
                    logger.warning(f"  Modal não avançou (tentativa {retentativas_passo}/{max_retentativas}) — possíveis erros de validação.")

                    # Detecta restrição de conta: frases de erro para dados corretos (nome, etc.)
                    snap_norm = normalizar_texto(snap_text_dep)
                    if any(f in snap_norm for f in _FRASES_BAN):
                        raise ContaBloqueada(
                            "LinkedIn está rejeitando campos com dados corretos — "
                            "provável restrição de conta. Aguarde 24-48h antes de reiniciar."
                        )

                    if retentativas_passo == 1:
                        # 1ª falha: tenta limpar e re-preencher os campos
                        _forcar_limpeza_campos_com_erro(page)

                    elif retentativas_passo >= max_retentativas:
                        # Ainda travado — pede ao usuário corrigir manualmente
                        logger.warning("  Travado após múltiplas tentativas — pedindo intervenção do usuário.")
                        if WEB_MODE:
                            write_web_msg({
                                "type": "intervention",
                                "question": (
                                    "O formulário não avança — provavelmente há campos com erro de validação "
                                    "(texto em vermelho no navegador).\n\n"
                                    "Corrija os campos marcados em vermelho e clique em 'Confirmar' "
                                    "para que o bot continue, ou 'Pular esta vaga' para ignorá-la."
                                ),
                                "options": [],
                                "field_type": "validation_error",
                            })
                            resp = read_web_response()
                            if resp.get("action") == "skip":
                                raise respostas.PularVaga()
                            # Usuário confirmou que corrigiu — reseta e tenta avançar
                            retentativas_passo = 0
                        else:
                            # Modo terminal: pede entrada manual
                            print("\n[!] Formulário travado com erros de validação.")
                            print("    Corrija os campos em vermelho no navegador.")
                            input("    Pressione ENTER quando corrigido, ou 's' + ENTER para pular: ")
                            retentativas_passo = 0

            else:
                logger.warning("Nenhum botão de navegação encontrado no modal")
                break

        logger.warning(f"Atingiu limite de passos sem concluir: {titulo}")
        _fechar_modal(page)
        _registrar(job_id, titulo, empresa, "erro")
        return "erro"

    except ContaBloqueada as e:
        # Desativa Easy Apply para o resto da sessão, mas NÃO para o bot inteiro
        # (Greenhouse/Gupy podem ainda funcionar pois são externos ao LinkedIn)
        bloquear_easy_apply()
        msg = (f"Conta restrita pelo LinkedIn — Easy Apply desativado nesta sessão. "
               f"Greenhouse/Gupy continuarão sendo tentados. ({e})")
        logger.error(msg)
        try:
            _fechar_modal(page)
        except Exception:
            pass
        _registrar(job_id, titulo, empresa, "pulada")
        if WEB_MODE:
            write_web_msg({"type": "log", "message": msg, "level": "error"})
            write_web_msg({"type": "alerta_ban"})
        return "ban_easy_apply"

    except respostas.PularVaga as pv:
        _fechar_modal(page)
        if pv.marcar_como_candidatado:
            status_reg = "ja_candidatado"
            msg = f"Marcada como 'já candidatado' (não aparecerá mais): {titulo} @ {empresa}"
        else:
            status_reg = "pulada"
            msg = f"Vaga pulada pelo usuário: {titulo} @ {empresa}"
        logger.info(msg)
        _registrar(job_id, titulo, empresa, status_reg)
        if WEB_MODE:
            write_web_msg({"type": "log", "message": msg, "level": "warning"})
        return status_reg

    except VagaNaoEasyApply as e:
        url_ext = _tentar_botao_apply_externo(page)
        if url_ext:
            from .greenhouse import e_greenhouse, candidatar_greenhouse
            from .gupy import e_gupy, candidatar_gupy
            formatos_v = config.get("formatos_candidatura", {})
            perfil_v = respostas._perfil or {}
            if not perfil_v:
                respostas._carregar()
                perfil_v = respostas._perfil or {}

            if formatos_v.get("greenhouse", True) and e_greenhouse(url_ext):
                st = candidatar_greenhouse(page, url_ext, perfil_v, config,
                                           dry_run=False if debug_mode else dry_run,
                                           debug_mode=debug_mode)
                _registrar(job_id, titulo, empresa, st)
                if WEB_MODE:
                    write_web_msg({"type": "log",
                                   "message": f"Greenhouse ({st}): {titulo} @ {empresa}",
                                   "level": "info" if st == "enviada" else "warning"})
                return st

            if formatos_v.get("gupy", True) and e_gupy(url_ext):
                st = candidatar_gupy(page, url_ext, perfil_v, config,
                                     False if debug_mode else dry_run)
                _registrar(job_id, titulo, empresa, st)
                if WEB_MODE:
                    write_web_msg({"type": "log",
                                   "message": f"Gupy ({st}): {titulo} @ {empresa}",
                                   "level": "info" if st == "enviada" else "warning"})
                return st

            if debug_mode:
                logger.info(f"  [DEBUG] ATS desconhecido, abrindo URL: {url_ext}")
                page.goto(url_ext, wait_until="domcontentloaded", timeout=30000)
                time.sleep(2)
                if WEB_MODE:
                    write_web_msg({"type": "debug_review",
                                   "vaga": {"titulo": titulo, "empresa": empresa,
                                            "url": url_ext}})
                    resp = read_web_response()
                    return "pulada" if resp.get("action") == "skip" else "redirecionado"
                return "redirecionado"

            # ATS desconhecido em modo normal: enfileira com matching de keywords
            try:
                from urllib.parse import urlparse
                dominio = urlparse(url_ext).netloc or url_ext[:40]
            except Exception:
                dominio = url_ext[:40]
            motivo_ext = f"ATS externo: {dominio}"
            from . import fila as fila_mod
            palavras_v = config.get("busca", {}).get("palavras_chave", [])
            if _titulo_tem_keywords(titulo, palavras_v):
                adicionada = fila_mod.adicionar_aprovada(vaga, motivo_ext, url_ext)
                nivel_v = "processamento"
            else:
                adicionada = fila_mod.adicionar(vaga, motivo_ext, url_ext)
                nivel_v = "aprovação"
            _salvar_redirecionada(vaga, url_ext)
            _registrar(job_id, titulo, empresa, "redirecionado")
            if WEB_MODE:
                msg = (f"Fila de {nivel_v} (não-EA: {dominio}): {titulo} @ {empresa}"
                       if adicionada else f"Link externo salvo: {titulo} @ {empresa}")
                write_web_msg({"type": "log", "message": msg, "level": "warning"})
                if adicionada:
                    write_web_msg({"type": "fila_atualizada", "contagem": fila_mod.contagem()})
            return "redirecionado"

        logger.info(f"Pulando (não é Easy Apply): {e}")
        if not debug_mode:
            _registrar(job_id, titulo, empresa, "pulada")
        return "pulada"

    except VagaRedirecionada as e:
        url_ext = e.url_externa
        formatos = config.get("formatos_candidatura", {})
        perfil = respostas._perfil or {}
        if not perfil:
            respostas._carregar()
            perfil = respostas._perfil or {}

        # Tenta handler específico antes de marcar como redirecionado
        from .greenhouse import e_greenhouse, candidatar_greenhouse
        from .gupy import e_gupy, candidatar_gupy

        if formatos.get("greenhouse", True) and e_greenhouse(url_ext):
            logger.info(f"  Detectado Greenhouse — tentando preencher: {url_ext}")
            status = candidatar_greenhouse(page, url_ext, perfil, config,
                                            dry_run=dry_run if not debug_mode else False,
                                            debug_mode=debug_mode)
            _registrar(job_id, titulo, empresa, status)
            if WEB_MODE:
                write_web_msg({"type": "log",
                               "message": f"Greenhouse ({status}): {titulo} @ {empresa}",
                               "level": "info" if status == "enviada" else "warning"})
            return status

        if formatos.get("gupy", True) and e_gupy(url_ext):
            logger.info(f"  Detectado Gupy — tentando preencher: {url_ext}")
            status = candidatar_gupy(page, url_ext, perfil, config, dry_run)
            _registrar(job_id, titulo, empresa, status)
            if WEB_MODE:
                write_web_msg({"type": "log",
                               "message": f"Gupy ({status}): {titulo} @ {empresa}",
                               "level": "info" if status == "enviada" else "warning"})
            return status

        # ATS não suportado — enfileira com matching de keywords
        try:
            from urllib.parse import urlparse
            dominio = urlparse(url_ext).netloc or url_ext[:40]
        except Exception:
            dominio = url_ext[:40]

        motivo_fila = f"ATS externo: {dominio}"
        from . import fila as fila_mod
        palavras_r = config.get("busca", {}).get("palavras_chave", [])
        if _titulo_tem_keywords(titulo, palavras_r):
            adicionada = fila_mod.adicionar_aprovada(vaga, motivo=motivo_fila, url_externa=url_ext)
            nivel_r = "processamento"
        else:
            adicionada = fila_mod.adicionar(vaga, motivo=motivo_fila, url_externa=url_ext)
            nivel_r = "aprovação"
        _salvar_redirecionada(vaga, url_ext)
        _registrar(job_id, titulo, empresa, "redirecionado")
        if WEB_MODE:
            msg = (f"Fila de {nivel_r} (ATS: {dominio}): {titulo} @ {empresa}"
                   if adicionada else
                   f"Link externo salvo: {titulo} @ {empresa}")
            write_web_msg({"type": "log", "message": msg, "level": "warning"})
            if adicionada:
                write_web_msg({"type": "fila_atualizada", "contagem": fila_mod.contagem()})
        return "redirecionado"

    except ErroPreenchimento as e:
        logger.error(f"Erro de preenchimento em {titulo}: {e}")
        _fechar_modal(page)
        _registrar(job_id, titulo, empresa, "erro")
        return "erro"

    except Exception as e:
        logger.error(f"Erro inesperado em {titulo}: {e}")
        try:
            _fechar_modal(page)
        except Exception:
            pass
        _registrar(job_id, titulo, empresa, "erro")
        return "erro"


def _tentar_botao_apply_externo(page: Page) -> str | None:
    """
    Para vagas sem Easy Apply que têm botão 'Candidatar-se ↗' externo.
    Clica no botão e aguarda a URL mudar para fora do LinkedIn (mesma aba).
    Fallback: nova aba, depois links ATS diretos na página.
    """
    ATS_DOMAINS = ("greenhouse.io", "gupy.io", "lever.co", "workday.com",
                   "smartrecruiters.com", "taleo.net", "icims.com",
                   "breezy.hr", "recruitee.com", "bamboohr.com",
                   "abler.com.br", "jobs.kenoby.com", "inhire.io")

    SELS = (
        "a.jobs-apply-button",
        "button.jobs-apply-button",
        ".jobs-apply-button--top-card a",
        ".jobs-apply-button--top-card button",
        "a[data-tracking-control-name*='apply']",
        "a[aria-label*='Candidatar']",
        "button[aria-label*='Candidatar']",
        "a[aria-label*='Apply']",
        "button[aria-label*='Apply']",
    )

    from urllib.parse import urlparse, parse_qs, unquote
    logger.info("  [DEBUG] Tentando detectar botão de candidatura externo...")

    def _extrair_url_external(href: str) -> str | None:
        """Extrai URL real de redirects de segurança do LinkedIn (/safety/go/?url=...)."""
        if not href:
            return None
        if "linkedin.com" not in href:
            return href if href.startswith("http") else None
        # LinkedIn safety redirect: ?url=https%3A%2F%2F...
        try:
            params = parse_qs(urlparse(href).query)
            url = params.get("url", [None])[0]
            if url:
                url = unquote(url)
                if "linkedin.com" not in url:
                    return url
        except Exception:
            pass
        return None

    # Estratégia 1: lê href do botão e decodifica redirect LinkedIn
    for sel in SELS:
        try:
            btn = page.query_selector(sel)
            if btn and btn.is_visible():
                href = btn.get_attribute("href") or ""
                url_ext = _extrair_url_external(href)
                if url_ext:
                    logger.info(f"  URL externa extraída do href: {url_ext[:80]}")
                    return url_ext
        except Exception:
            pass

    # Estratégia 2: links de ATS conhecidos em qualquer elemento da página
    for sel_ats in [f"a[href*='{d}']" for d in ATS_DOMAINS]:
        try:
            el = page.query_selector(sel_ats)
            if el:
                href = el.get_attribute("href") or ""
                url_ext = _extrair_url_external(href) or href
                if url_ext and "linkedin.com" not in url_ext:
                    logger.info(f"  Link ATS na página: {url_ext[:80]}")
                    return url_ext
        except Exception:
            pass

    # Estratégia 3: varre todos os hrefs procurando safety redirect com ATS
    try:
        for a in page.query_selector_all("a[href*='safety/go']"):
            href = a.get_attribute("href") or ""
            url_ext = _extrair_url_external(href)
            if url_ext and any(d in url_ext for d in ATS_DOMAINS):
                logger.info(f"  Safety redirect com ATS: {url_ext[:80]}")
                return url_ext
    except Exception:
        pass

    # Estratégia 4: clica e detecta nova aba (fallback)
    for sel in SELS:
        try:
            btn = page.query_selector(sel)
            if not btn or not btn.is_visible():
                continue
            logger.info(f"  Clicando ({sel}) e aguardando nova aba...")
            url_antes = page.url
            btn.click()
            time.sleep(3)
            tabs = [p for p in page.context.pages if p != page and p.url not in ("about:blank", url_antes)]
            if tabs:
                url_nova = tabs[-1].url
                if "linkedin.com" not in url_nova:
                    logger.info(f"  Nova aba: {url_nova[:80]}")
                    tabs[-1].close()
                    return url_nova
            break
        except Exception as e:
            logger.debug(f"  Erro estratégia 4 ({sel}): {e}")

    logger.info("  [DEBUG] Nenhum botão externo encontrado.")
    return None


def _forcar_limpeza_campos_com_erro(page: Page) -> None:
    """
    Quando há erros de validação persistentes (ex: 'Please enter a valid name'),
    limpa os campos com erro e re-dispara os eventos de DOM para que o LinkedIn
    reconheça os valores já preenchidos.
    """
    try:
        modal = page.query_selector(SEL_MODAL)
        if not modal:
            return
        for inp in modal.query_selector_all("input[type='text'], input[type='number']"):
            try:
                if not inp.is_visible():
                    continue
                val = inp.input_value()
                if not val or not val.strip():
                    continue
                # Re-clica, seleciona tudo, re-digita e dispara eventos
                inp.click()
                inp.evaluate("el => el.select()")
                time.sleep(0.2)
                inp.type(val, delay=50)
                inp.evaluate("el => { el.dispatchEvent(new Event('input',{bubbles:true})); el.dispatchEvent(new Event('change',{bubbles:true})); el.dispatchEvent(new Event('blur',{bubbles:true})); }")
                time.sleep(0.3)
            except Exception:
                pass
    except Exception:
        pass


def _erros_validacao(page: Page) -> list[str]:
    """Retorna textos de erro de validação visíveis no modal (campos com valor inválido)."""
    erros = []
    try:
        for el in page.query_selector_all(
            ".artdeco-inline-feedback--error, "
            "[data-test-form-element-error-message], "
            ".fb-dash-form-element__error, "
            "[aria-live='polite'] .artdeco-inline-feedback"
        ):
            if el.is_visible():
                t = (el.inner_text() or "").strip()
                if t:
                    erros.append(t)
    except Exception:
        pass
    return erros


def _encontrar_btn_avancar(page: Page):
    """Tenta encontrar o botão de avançar/próxima etapa."""
    for sel in SEL_BTN_AVANCAR.split(", "):
        btn = page.query_selector(sel.strip())
        if btn and btn.is_visible():
            return btn
    # Fallback: qualquer botão primário no footer do modal
    btns = page.query_selector_all("footer .artdeco-button--primary")
    for btn in btns:
        texto = (btn.inner_text() or "").lower()
        if any(palavra in texto for palavra in ["próximo", "continuar", "avançar", "next", "continue"]):
            return btn
    return None


def _preencher_passo_atual(page: Page, config: dict) -> None:
    """Detecta e preenche todos os campos do passo atual do modal."""
    modal = page.query_selector(SEL_MODAL)
    if not modal:
        return

    # Salva o HTML do passo (sempre) — facilita diagnosticar campos não tratados.
    _dump_modal_passo(modal)

    comportamento = config.get("comportamento", {})
    digitar_lento = comportamento.get("digitar_devagar", True)
    delay_char = comportamento.get("delay_por_caractere", 0.05)

    def _digitar_humano(inp, texto: str) -> None:
        """Digita com delays log-normais e movimentos de mouse realistas."""
        from src.utils import mover_mouse_humano, _lognormal
        # Move mouse em curva até o campo antes de clicar
        try:
            box = inp.bounding_box()
            if box:
                mover_mouse_humano(page,
                                   int(box["x"] + box["width"]  / 2),
                                   int(box["y"] + box["height"] / 2))
        except Exception:
            pass
        inp.click()
        inp.fill("")
        time.sleep(_lognormal(0.12, 0.45))
        for char in texto:
            # Log-normal por caractere — mais humano que uniforme
            d = max(0.018, _lognormal(delay_char * 0.6, delay_char * 1.8))
            inp.type(char, delay=int(d * 1000))
            # Micro-pausa ocasional (pensar / hesitar)
            if random.random() < 0.05:
                time.sleep(_lognormal(0.12, 0.55))
        time.sleep(_lognormal(0.08, 0.35))

    # Upload de currículo — só se ainda não houver currículo selecionado na conta.
    # O LinkedIn geralmente já traz um currículo pré-anexado (cards de seleção),
    # então evitamos re-subir o arquivo a cada vaga (geraria duplicatas).
    ja_tem_curriculo = bool(
        modal.query_selector("input[type='radio'][name*='resume'], "
                             "label[for*='resume'], .jobs-document-upload-redesign-card__container, "
                             ".jobs-document-upload__title")
    )
    if not ja_tem_curriculo:
        for inp in modal.query_selector_all("input[type='file']"):
            try:
                if CURRICULO_PATH.exists():
                    inp.set_input_files(str(CURRICULO_PATH))
                    logger.info("  Currículo anexado (upload).")
                    time.sleep(1.5)
            except Exception as e:
                logger.debug(f"Erro ao anexar arquivo: {e}")
    else:
        logger.info("  Currículo já presente na conta — upload dispensado.")

    # Campos de texto e número (e comboboxes disfarçados de input)
    for inp in modal.query_selector_all("input[type='text'], input[type='number'], input[type='tel']"):
        try:
            if not inp.is_visible() or not inp.is_enabled():
                continue
            # Já preenchido — pula
            valor_atual = inp.input_value()
            if valor_atual and valor_atual.strip() and not _e_placeholder(valor_atual):
                continue

            label = _obter_label(page, inp)
            if not label:
                continue

            # É um combobox/autocomplete (dropdown disfarçado)? Tenta extrair opções.
            opcoes_combo = _opcoes_de_combobox(page, inp)
            if opcoes_combo:
                logger.info(f"  Combobox pendente: '{label}' | opções={opcoes_combo}")
                resposta = respostas.resolver(label, opcoes=opcoes_combo, tipo="select")
                if resposta:
                    _preencher_combobox(page, inp, resposta, opcoes_combo, digitar_lento, delay_char)
                    aguardar(config)
                continue

            tipo = inp.get_attribute("type") or "text"
            resposta = respostas.resolver(label, tipo=tipo)
            if resposta:
                # Para campos numéricos: rejeita respostas não-numéricas
                if tipo == "number":
                    import re as _re
                    if not _re.match(r'^[\d.,\s]+$', str(resposta).strip()):
                        logger.warning(f"  Campo numérico '{label}' recebeu resposta não-numérica '{resposta}' — ignorando.")
                        continue
                # Pequena pausa antes de clicar no campo (humano lê antes de preencher)
                time.sleep(random.uniform(0.3, 0.8))
                _digitar_humano(inp, str(resposta))
                # Dispara eventos de DOM para a validação JS do LinkedIn
                try:
                    inp.evaluate("el => { el.dispatchEvent(new Event('input', {bubbles:true})); el.dispatchEvent(new Event('change', {bubbles:true})); el.dispatchEvent(new Event('blur', {bubbles:true})); }")
                except Exception:
                    pass
                aguardar(config)
        except Exception as e:
            logger.debug(f"Erro ao preencher input texto: {e}")

    # Campos de telefone (código de país + número)
    for inp in modal.query_selector_all("input[type='tel']"):
        try:
            if not inp.is_visible():
                continue
            # Tenta preencher com código de país se for esse campo
            label = _obter_label(page, inp).lower()
            tel = respostas.telefone_formatado()
            if "codigo" in label or "country" in label or "pais" in label:
                time.sleep(random.uniform(0.2, 0.5))
                inp.fill(tel["codigo_pais"])
            elif tel["numero"] and not inp.input_value().strip():
                time.sleep(random.uniform(0.3, 0.7))
                _digitar_humano(inp, tel["numero"])
        except Exception as e:
            logger.debug(f"Erro ao preencher telefone: {e}")

    # Selects nativos (dropdowns "Selecionar opção" / "Select an option")
    for sel_el in modal.query_selector_all("select"):
        try:
            if not sel_el.is_visible() or not sel_el.is_enabled():
                continue

            opcoes = _opcoes_de_select(sel_el)

            # Já respondido (valor atual não é placeholder)? então pula.
            atual = (sel_el.input_value() or "").strip()
            if atual and not _e_placeholder(atual):
                continue

            label = _obter_label(page, sel_el)

            # Se só existe UMA opção real (ex.: e-mail, código do país), seleciona sozinho.
            if len(opcoes) == 1:
                if _selecionar_opcao(sel_el, opcoes[0], opcoes):
                    logger.info(f"  Select '{label}' = '{opcoes[0]}' (única opção)")
                    aguardar(config)
                continue

            logger.info(f"  Select pendente: '{label}' | opções={opcoes}")
            resposta = respostas.resolver(label, opcoes=opcoes, tipo="select")
            if resposta:
                if _selecionar_opcao(sel_el, resposta, opcoes):
                    logger.info(f"  Select '{label}' = '{resposta}'")
                else:
                    logger.warning(f"  Não consegui aplicar '{resposta}' no select '{label}'")
                aguardar(config)
            else:
                logger.warning(f"  Select '{label}' ficou sem resposta (pulado pelo usuário).")
        except Exception as e:
            logger.debug(f"Erro ao preencher select: {e}")

    # Radios e checkboxes simples (perguntas Yes/No)
    grupos = modal.query_selector_all("fieldset")
    for grupo in grupos:
        try:
            legend = grupo.query_selector("legend")
            pergunta = legend.inner_text().strip() if legend else ""
            if not pergunta:
                continue

            radios = grupo.query_selector_all("input[type='radio']")
            checkboxes = grupo.query_selector_all("input[type='checkbox']")

            if radios:
                opcoes = []
                for r in radios:
                    lbl = r.evaluate("el => { const l = document.querySelector(`label[for='${el.id}']`); return l ? l.innerText : ''; }")
                    opcoes.append(lbl.strip() if lbl else "")
                resposta = respostas.resolver(pergunta, opcoes=[o for o in opcoes if o], tipo="radio")
                if resposta:
                    for r in radios:
                        lbl_text = r.evaluate("el => { const l = document.querySelector(`label[for='${el.id}']`); return l ? l.innerText : ''; }")
                        if normalizar_texto(lbl_text) == normalizar_texto(resposta):
                            r.click()
                            aguardar(config)
                            break
        except Exception as e:
            logger.debug(f"Erro ao preencher radio/checkbox: {e}")


def _obter_label(page: Page, elemento) -> str:
    """
    Extrai o texto de label associado a um campo.
    Funciona para formulários LinkedIn nativos E para Workable/Greenhouse/Gupy embebidos.
    """
    try:
        el_id = elemento.get_attribute("id") or ""

        # 1) label[for=id] — mais confiável
        if el_id:
            label_el = page.query_selector(f'label[for="{el_id}"]')
            if label_el:
                return _texto_limpo(label_el.inner_text())

        # 2) ancestral LinkedIn nativo
        texto = elemento.evaluate(
            """el => {
                let el2 = el.closest('div.fb-dash-form-element, div.jobs-easy-apply-form-element, fieldset');
                if (el2) {
                    let lbl = el2.querySelector('label, legend, span[aria-hidden="true"]');
                    if (lbl) return lbl.innerText;
                }
                return '';
            }"""
        )
        if texto and texto.strip():
            return _texto_limpo(texto)

        # 3) Qualquer ancestral até 5 níveis — cobre Workable / Greenhouse / etc.
        texto2 = elemento.evaluate(
            """el => {
                let p = el.parentElement;
                for (let i = 0; i < 5 && p; i++, p = p.parentElement) {
                    let lbl = p.querySelector('label, legend');
                    if (lbl && lbl.innerText.trim()) return lbl.innerText.trim();
                }
                return '';
            }"""
        )
        if texto2 and texto2.strip():
            return _texto_limpo(texto2)

        # 4) aria-label ou placeholder como último recurso
        for attr in ("aria-label", "placeholder", "name"):
            val = elemento.get_attribute(attr) or ""
            if val.strip():
                return _texto_limpo(val)

        return ""
    except Exception:
        return ""


def _enviar_automatico(page: Page, vaga: dict, config: dict) -> str:
    """Clica em Enviar sem pedir confirmação ao usuário. Retorna 'enviada' ou 'erro'."""
    if WEB_MODE:
        write_web_msg({
            "type": "log",
            "message": f"Enviando automaticamente: {vaga['titulo']} @ {vaga['empresa']}",
            "level": "info",
        })
    logger.info(f"  Enviando automaticamente: {vaga['titulo']} @ {vaga['empresa']}")
    try:
        btn_enviar = page.wait_for_selector(SEL_BTN_ENVIAR, timeout=5000)
        if btn_enviar:
            aguardar(config)
            btn_enviar.click()
            time.sleep(2)
            logger.info(f"Candidatura ENVIADA: {vaga['titulo']} @ {vaga['empresa']}")
            _finalizar_pos_envio(page, vaga)
            return "enviada"
    except Exception as e:
        logger.error(f"Erro ao clicar em Enviar: {e}")
        return "erro"
    return "enviada"


def _mostrar_resumo_e_aguardar(page: Page, vaga: dict) -> None:
    if WEB_MODE:
        return  # popup enviado em _aguardar_confirmacao_usuario
    console.print(
        Panel(
            f"[bold green]CANDIDATURA PRONTA PARA ENVIO[/bold green]\n\n"
            f"[yellow]Vaga:[/yellow]    {vaga['titulo']}\n"
            f"[yellow]Empresa:[/yellow] {vaga['empresa']}\n"
            f"[yellow]URL:[/yellow]     {vaga['url']}\n\n"
            f"[bold]O formulário foi preenchido. Revise no navegador.[/bold]\n"
            f"[dim]Pressione ENTER para enviar ou digite 'pular'.[/dim]",
            title="Revisão necessária",
            border_style="green",
        )
    )


def _aguardar_confirmacao_usuario(page: Page, vaga: dict, config: dict) -> str:
    """Aguarda confirmação do usuário antes de enviar. Retorna 'enviada', 'pulada' ou 'erro'."""
    if WEB_MODE:
        write_web_msg({
            "type": "review",
            "vaga": {
                "titulo": vaga["titulo"],
                "empresa": vaga["empresa"],
                "url": vaga["url"],
            },
        })
        resp = read_web_response()
        if resp.get("action") == "skip":
            _fechar_modal(page)
            return "pulada"
        # Clica em Enviar automaticamente após confirmação do usuário
        try:
            btn_enviar = page.wait_for_selector(SEL_BTN_ENVIAR, timeout=5000)
            if btn_enviar:
                aguardar(config)
                btn_enviar.click()
                time.sleep(2)
                logger.info(f"Candidatura ENVIADA: {vaga['titulo']} @ {vaga['empresa']}")
                _finalizar_pos_envio(page, vaga)
                return "enviada"
        except Exception as e:
            logger.error(f"Erro ao clicar em Enviar: {e}")
            return "erro"
        return "enviada"

    # modo terminal
    resposta = input("\n[ENTER para enviar / 'pular' para pular] > ").strip().lower()
    if resposta == "pular":
        _fechar_modal(page)
        return "pulada"

    try:
        btn_enviar = page.wait_for_selector(SEL_BTN_ENVIAR, timeout=5000)
        if btn_enviar:
            aguardar(config)
            btn_enviar.click()
            time.sleep(2)
            logger.info(f"Candidatura ENVIADA: {vaga['titulo']} @ {vaga['empresa']}")
            _finalizar_pos_envio(page, vaga)
            return "enviada"
    except Exception as e:
        logger.error(f"Erro ao clicar em Enviar: {e}")
        return "erro"

    return "enviada"


def _fechar_modal(page: Page) -> None:
    """Fecha o modal Easy Apply, lidando com o overlay de confirmação de descarte."""
    try:
        # 1) Se o overlay de confirmação de descarte JÁ está visível, descarta direto
        #    (evita o timeout de 30s tentando clicar atrás dele)
        overlay = page.query_selector(
            "[data-test-modal-id='data-test-easy-apply-discard-confirmation']"
        )
        if overlay:
            btn_descartar = overlay.query_selector(
                "button[aria-label='Descartar'], button[aria-label='Discard'], "
                "button[data-test-dialog-primary-btn]"
            )
            if btn_descartar:
                btn_descartar.click(timeout=3000)
                return

        # 2) Tenta fechar normalmente (X / Fechar)
        btn = page.query_selector(SEL_BTN_FECHAR)
        if btn:
            btn.click(timeout=5000)
            time.sleep(0.8)
            # 3) Se apareceu o overlay de descarte após clicar em Fechar, confirma
            overlay2 = page.query_selector(
                "[data-test-modal-id='data-test-easy-apply-discard-confirmation']"
            )
            if overlay2:
                btn2 = overlay2.query_selector(
                    "button[aria-label='Descartar'], button[aria-label='Discard'], "
                    "button[data-test-dialog-primary-btn]"
                )
                if btn2:
                    btn2.click(timeout=3000)
    except Exception as e:
        logger.debug(f"_fechar_modal: {e}")


def _clicar_botao_confirmacao(page: Page, textos: tuple) -> str | None:
    """Clica no primeiro botão/link visível cujo texto ou aria-label confirme o diálogo."""
    try:
        for b in page.query_selector_all("button, a[role='button'], a"):
            try:
                if not b.is_visible():
                    continue
                t = normalizar_texto(b.inner_text() or "")
                al = normalizar_texto(b.get_attribute("aria-label") or "")
                for alvo in textos:
                    bate = (t == alvo or al == alvo
                            or (len(alvo) > 3 and (t.startswith(alvo) or al.startswith(alvo))))
                    if bate:
                        b.click()
                        return alvo
            except Exception:
                continue
    except Exception:
        pass
    return None


def _finalizar_pos_envio(page: Page, vaga: dict) -> None:
    """
    Trata o diálogo que o LinkedIn mostra DEPOIS de enviar a candidatura:
    clica em 'Sim'/'Concluído'/'OK' para confirmar e garantir que a vaga fique
    registrada como enviada (evita repetir). Tira screenshot e verifica o estado.
    """
    time.sleep(2)
    _dump_erro(page, f"pos_envio_{vaga['job_id']}")  # screenshot para conferência

    # 1) Confirma o diálogo (clicar 'Sim' conforme pedido; cobre PT e EN)
    clicado = _clicar_botao_confirmacao(
        page, ("sim", "yes", "concluido", "done", "ok", "entendi", "got it")
    )
    if clicado:
        logger.info(f"  Pós-envio: cliquei em '{clicado}' para confirmar a candidatura.")
        time.sleep(1)

    # 2) Fecha qualquer modal/sugestão remanescente
    _fechar_modal(page)
    time.sleep(1)

    # 3) Verifica o sinal nativo: a vaga deve aparecer como 'Candidatura enviada'
    if _ja_candidatado(page):
        logger.info("  Confirmado: LinkedIn marca a vaga como 'Candidatura enviada'.")
    else:
        logger.warning(
            "  Não detectei a marca 'Candidatura enviada' após o envio. "
            "Confira logs/pos_envio_*.png para ver o diálogo."
        )
