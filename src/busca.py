import time
import random
import re
import logging
from pathlib import Path
from urllib.parse import urlencode
from playwright.sync_api import Page

from .utils import normalizar_texto

logger = logging.getLogger("bot_curriculo")

BASE_DIR = Path(__file__).parent.parent
LOGS_DIR = BASE_DIR / "logs"

# Parâmetros de data de publicação para a URL do LinkedIn
DATA_MAP = {
    "24h": "r86400",
    "semana": "r604800",
    "mes": "r2592000",
    "": "",
}

# Seletor do container de cada vaga (confirmado via diagnóstico em 2026-06)
SEL_CARD = "li.scaffold-layout__list-item"
SEL_TITULO = "a.job-card-container__link, a.job-card-list__title--link"
SEL_EMPRESA = ".artdeco-entity-lockup__subtitle, .job-card-container__primary-description"

# Seletores de botão Easy Apply (para distinguir EA de candidatura externa)
_SEL_BTN_EA = (
    "a[aria-label*='andidatura simplificada'], "
    "button[aria-label*='andidatura simplificada'], "
    "a[aria-label*='asy Apply'], "
    "button[aria-label*='asy Apply']"
)

# Domínios de ATS externos conhecidos
_ATS_DOMAINS = (
    "greenhouse.io", "gupy.io", "lever.co", "workday.com",
    "smartrecruiters.com", "taleo.net", "icims.com",
    "breezy.hr", "recruitee.com", "bamboohr.com",
    "abler.com.br", "jobs.kenoby.com", "inhire.io",
)

# Mapeamento de domínio → rótulo legível para a coluna "Fonte"
_FONTE_MAP = {
    "gupy.io":            "Gupy",
    "greenhouse.io":      "Greenhouse",
    "lever.co":           "Lever",
    "inhire.io":          "Inhire",
    "workday.com":        "Workday",
    "smartrecruiters.com":"SmartRecruiters",
    "taleo.net":          "Taleo",
    "icims.com":          "iCIMS",
    "breezy.hr":          "Breezy HR",
    "recruitee.com":      "Recruitee",
    "bamboohr.com":       "BambooHR",
    "abler.com.br":       "Abler",
    "kenoby.com":         "Kenoby",
}


def _extrair_fonte(url_externa: str | None) -> str:
    """Mapeia URL externa para nome legível da plataforma."""
    if not url_externa:
        return "LinkedIn EA"
    try:
        from urllib.parse import urlparse
        netloc = urlparse(url_externa).netloc.lower()
        for domain, label in _FONTE_MAP.items():
            if domain in netloc:
                return label
        parts = netloc.split(".")
        return ".".join(parts[-2:]) if len(parts) >= 2 else netloc
    except Exception:
        return "externo"


def _montar_url(keyword: str, config: dict, pagina: int = 0,
                localizacao_override: str | None = None,
                f_wt_override: str | None = None) -> str:
    busca = config.get("busca", {})
    formatos = config.get("formatos_candidatura", {})
    params = {
        "keywords": keyword,
        "start": str(pagina * 25),
    }
    # Adiciona filtro Easy Apply apenas se configurado (default: sim)
    if formatos.get("easy_apply", True) and not formatos.get("buscar_sem_easy_apply", False):
        params["f_AL"] = "true"
    localizacao = localizacao_override or busca.get("localizacao", "Brasil")
    if localizacao:
        params["location"] = localizacao

    data_pub = DATA_MAP.get(busca.get("data_publicacao", "semana"), "r604800")
    if data_pub:
        params["f_TPR"] = data_pub

    if f_wt_override:
        params["f_WT"] = f_wt_override
    elif busca.get("apenas_remoto"):          # fallback legado
        params["f_WT"] = "2"

    return "https://www.linkedin.com/jobs/search/?" + urlencode(params)


def _extrair_job_id(url: str) -> str | None:
    m = re.search(r"(?:jobs/view/|currentJobId=)(\d+)", url)
    return m.group(1) if m else None


# Padrões que indicam vaga exclusiva para grupo específico (PCD, mulheres, etc.)
# Verificados contra o título normalizado (sem acento, minúsculas).
_PADROES_EXCLUSIVA = (
    # PCD / deficiência
    "exclusiva para pcd",
    "exclusiva para pessoas com deficiencia",
    "exclusivo para pcd",
    "vaga exclusiva pcd",
    "apenas pcd",
    "somente pcd",
    "so para pcd",
    "for people with disabilities",
    "disability exclusive",
    "exclusive for pcd",
    "exclusive pcd",
    "pessoas com deficiencia",
    # Mulheres
    "exclusiva para mulheres",
    "exclusiva para mulher",
    "exclusivo para mulheres",
    "vaga para mulheres",
    "vaga feminina",
    "women only",
    "for women",
    "exclusive for women",
    "exclusively for women",
)


# Tokens que devem aparecer no título para que a vaga seja processada automaticamente.
# Se nenhum aparecer, a vaga vai para a fila de aprovação.
_TOKENS_ESCOPO = {
    # dados / data science
    "cientista", "dados", "data", "scientist", "ciencia", "science",
    "analytics", "analista", "analyst",
    # machine learning / IA
    "ml", "machine", "learning", "inteligencia", "artificial", "ai",
    "llm", "nlp", "deep",
    # engenharia de dados
    "engenheiro", "engineer", "arquiteto", "architect",
    # especialista genérico de tech (filtragem ampla pra não perder vagas relevantes)
    "especialista", "specialist",
}


def _tem_palavra_blacklist(titulo: str, blacklist: list[str]) -> str | None:
    """Retorna a palavra da blacklist encontrada no título, ou None."""
    t = normalizar_texto(titulo)
    for palavra in blacklist:
        if normalizar_texto(palavra) in t:
            return palavra
    return None


def _e_fora_dos_termos(titulo: str) -> bool:
    """True se o título não contém nenhum token de domínio de dados/ciência."""
    t = normalizar_texto(titulo)
    return not any(tok in t for tok in _TOKENS_ESCOPO)


def _e_vaga_exclusiva(titulo: str) -> str | None:
    """Retorna o padrão encontrado se a vaga for exclusiva para grupo específico, senão None."""
    t = normalizar_texto(titulo)
    for padrao in _PADROES_EXCLUSIVA:
        if padrao in t:
            return padrao
    return None


def _dump_diagnostico(page: Page, nome: str) -> None:
    """Salva screenshot + HTML para análise posterior quando algo der errado."""
    try:
        LOGS_DIR.mkdir(exist_ok=True)
        png = LOGS_DIR / f"{nome}.png"
        html = LOGS_DIR / f"{nome}.html"
        page.screenshot(path=str(png))
        html.write_text(page.content(), encoding="utf-8")
        logger.info(f"Diagnóstico salvo: {png.name} e {html.name}")
    except Exception as e:
        logger.debug(f"Falha ao salvar diagnóstico: {e}")


def _scroll_lista(page: Page) -> None:
    """Faz scroll na lista de resultados para forçar o carregamento lazy dos cards."""
    try:
        for _ in range(8):
            page.mouse.wheel(0, 1000)
            time.sleep(0.5)
        page.mouse.wheel(0, -6000)
        time.sleep(0.6)
    except Exception as e:
        logger.debug(f"Erro no scroll: {e}")


def _extrair_card(card) -> dict | None:
    """Extrai job_id, título e empresa de um card. Retorna None se não tiver job_id."""
    try:
        job_id = (
            card.get_attribute("data-occludable-job-id")
            or card.get_attribute("data-job-id")
        )
        if not job_id:
            inner = card.query_selector("[data-job-id]")
            if inner:
                job_id = inner.get_attribute("data-job-id")
        if not job_id:
            link = card.query_selector("a[href*='/jobs/view/']")
            if link:
                job_id = _extrair_job_id(link.get_attribute("href") or "")
        if not job_id:
            return None

        titulo = "Sem título"
        tit_el = card.query_selector(SEL_TITULO)
        if tit_el:
            titulo = (
                tit_el.get_attribute("aria-label")
                or tit_el.inner_text().strip().split("\n")[0]
                or "Sem título"
            ).strip()

        empresa = "Empresa desconhecida"
        emp_el = card.query_selector(SEL_EMPRESA)
        if emp_el:
            empresa = (emp_el.inner_text().strip().split("\n")[0]) or empresa

        padrao = _e_vaga_exclusiva(titulo)
        if padrao:
            logger.info(f"  Ignorada (vaga exclusiva '{padrao}'): {titulo}")
            return None

        return {
            "job_id": job_id,
            "titulo": titulo,
            "empresa": empresa,
            "url": f"https://www.linkedin.com/jobs/view/{job_id}/",
        }
    except Exception as e:
        logger.debug(f"Erro ao extrair card: {e}")
        return None


def _e_easy_apply_card(card) -> bool:
    """Heurístico: True se o card contém texto indicando Candidatura Simplificada."""
    try:
        texto = card.inner_text().lower()
        if not texto:
            return True  # Sem texto: assume EA (conservador)
        return "candidatura simplificada" in texto or "easy apply" in texto
    except Exception:
        return True  # Erro: assume EA (conservador)


def _extrair_url_externa_pagina(page: Page) -> str | None:
    """Extrai URL externa do botão Candidatar-se sem clicar (leitura de hrefs)."""
    from urllib.parse import urlparse, parse_qs, unquote

    def _decode_safety(href: str) -> str | None:
        if not href:
            return None
        if "linkedin.com" not in href:
            return href if href.startswith("http") else None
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

    SELS = [
        "a.jobs-apply-button",
        "button.jobs-apply-button",
        ".jobs-apply-button--top-card a",
        "a[data-tracking-control-name*='apply']",
        "a[aria-label*='Candidatar']",
        "button[aria-label*='Candidatar']",
        "a[aria-label*='Apply']",
        "button[aria-label*='Apply']",
    ]

    # Estratégia 1: lê href dos botões de candidatura
    for sel in SELS:
        try:
            btn = page.query_selector(sel)
            if btn and btn.is_visible():
                href = btn.get_attribute("href") or ""
                url_ext = _decode_safety(href)
                if url_ext:
                    return url_ext
        except Exception:
            pass

    # Estratégia 2: links de ATS conhecidos na página
    for domain in _ATS_DOMAINS:
        try:
            el = page.query_selector(f"a[href*='{domain}']")
            if el:
                href = el.get_attribute("href") or ""
                url_ext = _decode_safety(href) or href
                if url_ext and "linkedin.com" not in url_ext:
                    return url_ext
        except Exception:
            pass

    # Estratégia 3: safety redirects com ATS
    try:
        for a in page.query_selector_all("a[href*='safety/go']"):
            href = a.get_attribute("href") or ""
            url_ext = _decode_safety(href)
            if url_ext and any(d in url_ext for d in _ATS_DOMAINS):
                return url_ext
    except Exception:
        pass

    return None


# Palavras genéricas ignoradas ao extrair tokens de keywords para matching de cargo
_STOPWORDS_CARGO = {
    "developer", "desenvolvedor", "engineer", "engenheiro", "senior", "senior",
    "specialist", "especialista", "manager", "gerente", "lead", "junior", "pleno",
    "staff", "principal", "analyst", "analista", "architect", "arquiteto",
}


def _tem_keywords(titulo: str, keywords: list) -> bool:
    """
    True se o título tem tokens relevantes de qualquer palavra-chave configurada.
    Usa dois critérios:
    1. Tokens de domínio (_TOKENS_ESCOPO) presentes no título.
    2. Tokens não-genéricos das keywords presentes no título.
    """
    if not titulo:
        return False
    # Critério 1: tokens de domínio (rápido, sem falso positivo)
    if not _e_fora_dos_termos(titulo):
        return True
    # Critério 2: tokens específicos das keywords configuradas
    if not keywords:
        return False
    titulo_tokens = set(normalizar_texto(titulo).split())
    for kw in keywords:
        kw_tokens = set(normalizar_texto(kw).split()) - _STOPWORDS_CARGO
        if kw_tokens & titulo_tokens:
            return True
    return False


def _processar_card_externo(page: Page, vaga: dict, config: dict) -> bool:
    """
    Navega até a página da vaga, verifica se é não-EA, extrai URL externa e enfileira.
    Retorna False se for Easy Apply (vaga deve ir para lista principal de processamento).
    Retorna True se foi tratada como candidatura externa (já enfileirada ou erro).
    """
    from . import fila as fila_mod
    from .utils import WEB_MODE, write_web_msg

    try:
        page.goto(vaga["url"], timeout=20000, wait_until="domcontentloaded")
        time.sleep(1.5)

        # Verifica se tem botão Easy Apply — se sim, reclassifica como EA
        for sel in _SEL_BTN_EA.split(", "):
            try:
                btn = page.query_selector(sel.strip())
                if btn and btn.is_visible():
                    logger.debug(f"  [externo] Reclassificado como EA: {vaga['titulo']}")
                    return False
            except Exception:
                pass

        url_ext = _extrair_url_externa_pagina(page)

        palavras = config.get("busca", {}).get("palavras_chave", [])

        fonte = _extrair_fonte(url_ext)
        if url_ext:
            motivo = f"ATS externo: {fonte}"
        else:
            motivo = "candidatura externa"
            fonte = "externo"

        if _tem_keywords(vaga["titulo"], palavras):
            adicionada = fila_mod.adicionar_aprovada(vaga, motivo, url_ext, fonte=fonte)
            nivel = "processamento"
        else:
            adicionada = fila_mod.adicionar(vaga, motivo, url_ext, fonte=fonte)
            nivel = "aprovação"

        if adicionada:
            logger.info(f"  [externo→{nivel}] {vaga['titulo']} @ {vaga['empresa']}")
            if WEB_MODE:
                write_web_msg({"type": "fila_atualizada", "contagem": fila_mod.contagem()})

        return True
    except Exception as e:
        logger.debug(f"Erro ao processar externo '{vaga.get('titulo', '?')}': {e}")
        return False  # fallback: adiciona à lista principal


def _buscar_com_ui(page: Page, keyword: str, localizacao: str,
                   f_wt: str | None, config: dict) -> bool:
    """
    Abre o LinkedIn Jobs, digita o keyword e localização na caixa de busca,
    pressiona Enter e clica nos filtros (Candidatura Simplificada, Remoto) visualmente.
    Retorna True se conseguiu; False se falhou (caller usa URL direto como fallback).
    """
    c = config.get("comportamento", {})
    delay = c.get("delay_por_caractere", 0.05)

    def _digitar(sel_lista: list, texto: str) -> bool:
        for sel in sel_lista:
            try:
                inp = page.query_selector(sel)
                if inp and inp.is_visible():
                    inp.scroll_into_view_if_needed()
                    inp.click()
                    time.sleep(random.uniform(0.2, 0.4))
                    try:
                        inp.triple_click()
                        time.sleep(0.15)
                    except Exception:
                        pass
                    for char in texto:
                        d = max(0.02, delay + random.uniform(-delay * 0.3, delay * 0.8))
                        inp.type(char, delay=int(d * 1000))
                    time.sleep(random.uniform(0.4, 0.7))
                    return True
            except Exception:
                pass
        return False

    try:
        logger.info(f"  Abrindo LinkedIn Jobs e digitando '{keyword}'...")
        page.goto("https://www.linkedin.com/jobs/", wait_until="domcontentloaded", timeout=30000)
        time.sleep(random.uniform(1.5, 2.5))

        # Campo de keyword — LinkedIn usa aria-label variável conforme idioma
        SEL_KW = [
            "input[aria-label*='Pesquisar cargo']",
            "input[aria-label*='Pesquisar cargos']",
            "input[aria-label*='Search jobs']",
            "input[aria-label*='Job title']",
            "input[aria-label*='buscar']",
            "[id*='jobs-search-box-keyword'] input",
            "input[id*='jobs-search-box-keyword']",
            ".jobs-search-box__text-input[name='keywords']",
        ]
        SEL_LOC = [
            "input[aria-label*='Pesquisar por local']",
            "input[aria-label*='Cidade, estado']",
            "input[aria-label*='City, state']",
            "input[aria-label*='Location']",
            "input[aria-label*='Local']",
            "[id*='jobs-search-box-location'] input",
            "input[id*='jobs-search-box-location']",
            ".jobs-search-box__text-input[name='location']",
        ]

        digitou_kw = _digitar(SEL_KW, keyword)
        if not digitou_kw:
            logger.warning("  Campo de busca não encontrado — usando URL direto.")
            return False

        _digitar(SEL_LOC, localizacao)

        # Pressiona Enter para buscar
        page.keyboard.press("Enter")
        logger.info("  Enter pressionado — aguardando resultados...")
        time.sleep(random.uniform(3, 4.5))

        # Clica no filtro "Candidatura Simplificada"
        SEL_FILTRO_EA = [
            "button[aria-label='Candidatura simplificada filter']",
            "button[aria-label='Easy Apply filter']",
            "button[aria-label*='andidatura simplificada']",
            "button[aria-label*='asy Apply']",
            "button:has-text('Candidatura simplificada')",
            "button:has-text('Easy Apply')",
        ]
        for sel in SEL_FILTRO_EA:
            try:
                btn = page.query_selector(sel)
                if btn and btn.is_visible():
                    # Verifica se já está ativo (evita desativar ao clicar)
                    aria_pressed = btn.get_attribute("aria-pressed") or ""
                    if aria_pressed.lower() == "true":
                        logger.info("  Filtro 'Candidatura Simplificada' já ativo.")
                    else:
                        btn.click()
                        logger.info("  Filtro 'Candidatura Simplificada' ativado via clique.")
                    time.sleep(random.uniform(1.5, 2.5))
                    break
            except Exception:
                pass

        # Clica no filtro de modalidade (Remoto = f_WT=2)
        if f_wt == "2":
            SEL_FILTRO_REMOTO = [
                "button[aria-label*='Remote']",
                "button[aria-label*='Remoto']",
                "button:has-text('Remoto')",
            ]
            for sel in SEL_FILTRO_REMOTO:
                try:
                    btn = page.query_selector(sel)
                    if btn and btn.is_visible():
                        aria_pressed = btn.get_attribute("aria-pressed") or ""
                        if aria_pressed.lower() != "true":
                            btn.click()
                            logger.info("  Filtro 'Remoto' ativado via clique.")
                        time.sleep(random.uniform(1, 1.5))
                        break
                except Exception:
                    pass

        return True

    except Exception as e:
        logger.warning(f"  Busca via UI falhou ({e}) — usando URL direto.")
        return False


def coletar_vagas(page: Page, config: dict) -> list[dict]:
    """
    Percorre palavras-chave e modalidades de trabalho (remoto → híbrido → presencial).
    Só passa para a próxima modalidade se a anterior retornar poucas vagas.
    Quando buscar_sem_easy_apply=true, detecta vagas não-EA e as enfileira diretamente.
    """
    busca = config.get("busca", {})
    palavras = busca.get("palavras_chave", [])
    blacklist = busca.get("palavras_blacklist", [])
    formatos = config.get("formatos_candidatura", {})
    vagas: dict[str, dict] = {}
    externos_possiveis: dict[str, dict] = {}
    vistos_te: set[str] = set()

    # Detecta vagas externas ao coletar quando busca inclui não-EA
    detectar_externos = formatos.get("buscar_sem_easy_apply", False)

    max_exec = (config.get("candidatura", {}).get("max_por_execucao") or 10)
    # Coleta só um pequeno buffer além do máximo para começar a aplicar rápido.
    # Antes era max(max_exec*3, 30) — com 2 vagas/página isso levava 15+ páginas
    # sem clicar em nada, fazendo o usuário achar que o bot não funcionava.
    limite_coleta = max_exec + 5

    # Modalidades de trabalho (LinkedIn f_WT: 2=Remoto, 3=Híbrido, 1=Presencial)
    mt = config.get("modo_trabalho", {})
    loc_principal   = busca.get("localizacao", "Brasil")
    loc_fallback    = mt.get("localizacao_fallback", loc_principal)
    min_fallback    = mt.get("min_vagas_antes_fallback", 5)

    modos: list[tuple[str, str | None, str]] = []
    if mt.get("remoto", True):
        modos.append(("remoto", "2", loc_principal))
    if mt.get("hibrido", False):
        modos.append(("hibrido", "3", loc_fallback))
    if mt.get("presencial", False):
        modos.append(("presencial", "1", loc_fallback))
    # Compatibilidade: se nenhum modo configurado, usa apenas_remoto legado
    if not modos:
        f_wt = "2" if busca.get("apenas_remoto") else None
        modos = [("busca", f_wt, loc_principal)]

    for modo_nome, f_wt, localizacao in modos:
        vagas_antes_modo = len(vagas)
        logger.info(f"Modalidade: {modo_nome} (f_WT={f_wt}, local='{localizacao}')")

        for kw_idx, keyword in enumerate(palavras):
            if len(vagas) >= limite_coleta:
                logger.info(f"Limite de coleta ({limite_coleta}) atingido.")
                break
            logger.info(f"  Buscando: '{keyword}'")
            pagina = 0
            sem_resultado = 0

            # Primeira página: usa a UI do LinkedIn (digita + clica nos filtros)
            if pagina == 0:
                _buscar_com_ui(page, keyword, localizacao, f_wt, config)

            while sem_resultado < 2 and pagina < 40 and len(vagas) < limite_coleta:
                url = _montar_url(keyword, config, pagina,
                                  localizacao_override=localizacao, f_wt_override=f_wt)
                # Primeira página: já estamos nela via UI — pula o goto
                if pagina > 0:
                    logger.info(f"  Carregando página {pagina + 1}: {url}")
                else:
                    logger.info(f"  Página 1 carregada via UI ({page.url[:80]})")

                # goto com 1 retry (o LinkedIn às vezes aborta a 1ª navegação)
                # Página 1 já foi carregada via UI; páginas 2+ usam URL
                carregou = pagina == 0
                if pagina > 0:
                    for tentativa in range(2):
                        try:
                            page.goto(url, timeout=45000, wait_until="networkidle")
                            carregou = True
                            break
                        except Exception as e:
                            err = str(e).lower()
                            if "closed" in err or "target" in err or "crash" in err:
                                logger.warning("  Chrome fechou inesperadamente — usando vagas já coletadas.")
                                return list(vagas.values())
                            logger.warning(f"  Tentativa {tentativa + 1} falhou ao carregar: {e}")
                            time.sleep(3)
                    if not carregou:
                        logger.warning(f"  Desistindo da página {pagina + 1} após 2 tentativas.")
                        break
                    time.sleep(random.uniform(2.5, 4.0))

                # Detecta redirecionamento para login/authwall
                try:
                    cur_url = page.url
                except Exception:
                    logger.warning("  Página fechou após carregamento — usando vagas já coletadas.")
                    return list(vagas.values())

                if "login" in cur_url or "authwall" in cur_url:
                    logger.error("Sessão expirou (redirecionado para login). Refaça o login.")
                    _dump_diagnostico(page, f"erro_login_{kw_idx}")
                    return list(vagas.values())

                # Aguarda os cards aparecerem
                try:
                    page.wait_for_selector(SEL_CARD, timeout=12000)
                except Exception as e:
                    if "closed" in str(e).lower() or "target" in str(e).lower():
                        logger.warning("  Página fechou ao aguardar cards — usando vagas já coletadas.")
                        return list(vagas.values())
                    logger.info(f"  Nenhum card ({SEL_CARD}) na página {pagina + 1}.")
                    if pagina == 0:
                        _dump_diagnostico(page, f"sem_cards_{kw_idx}_{keyword[:15].replace(' ', '_')}")
                    sem_resultado += 1
                    pagina += 1
                    continue

                try:
                    _scroll_lista(page)
                    cards = page.query_selector_all(SEL_CARD)
                except Exception as e:
                    if "closed" in str(e).lower() or "target" in str(e).lower():
                        logger.warning("  Página fechou durante scroll/coleta — usando vagas já coletadas.")
                        return list(vagas.values())
                    raise
                logger.info(f"  {len(cards)} cards encontrados no DOM.")

                if not cards:
                    sem_resultado += 1
                    pagina += 1
                    continue

                sem_resultado = 0
                novos = 0
                fora_dos_termos = 0
                externos_nesta_pagina = 0
                for card in cards:
                    vaga = _extrair_card(card)
                    if not vaga or vaga["job_id"] in vagas or vaga["job_id"] in externos_possiveis:
                        continue
                    # dedup por função+empresa (mesma vaga vinda de outra palavra-chave/id)
                    chave_te = normalizar_texto(vaga["empresa"]) + "||" + normalizar_texto(vaga["titulo"])
                    if chave_te in vistos_te:
                        logger.debug(f"    ~ ignorada (duplicata): {vaga['titulo']} @ {vaga['empresa']}")
                        continue
                    vistos_te.add(chave_te)

                    # Blacklist — palavras que o usuário não quer ver no título
                    bl_match = _tem_palavra_blacklist(vaga["titulo"], blacklist)
                    if bl_match:
                        logger.info(f"    x Blacklist '{bl_match}': {vaga['titulo']}")
                        continue

                    # Detecta cards possivelmente não-EA para segunda passagem
                    if detectar_externos and not _e_easy_apply_card(card):
                        externos_possiveis[vaga["job_id"]] = vaga
                        externos_nesta_pagina += 1
                        logger.debug(f"    ~ [ext?] {vaga['titulo']} @ {vaga['empresa']}")
                        continue

                    # Vaga fora dos termos de busca → fila de aprovação, não processa agora
                    if _e_fora_dos_termos(vaga["titulo"]):
                        from . import fila as fila_mod
                        from .utils import WEB_MODE, write_web_msg
                        adicionada = fila_mod.adicionar(
                            vaga, motivo="fora dos termos de busca", fonte="LinkedIn EA"
                        )
                        if adicionada:
                            fora_dos_termos += 1
                            logger.info(f"    ? [{vaga['job_id']}] Fila: {vaga['titulo']} @ {vaga['empresa']}")
                            if WEB_MODE:
                                write_web_msg({"type": "fila_atualizada",
                                               "contagem": fila_mod.contagem()})
                        continue

                    vagas[vaga["job_id"]] = vaga
                    novos += 1
                    logger.debug(f"    + [{vaga['job_id']}] {vaga['titulo']} @ {vaga['empresa']}")

                extra_parts = []
                if fora_dos_termos:
                    extra_parts.append(f"{fora_dos_termos} p/ fila")
                if externos_nesta_pagina:
                    extra_parts.append(f"{externos_nesta_pagina} externos")
                extra = " | " + " | ".join(extra_parts) if extra_parts else ""

                logger.info(f"  Página {pagina + 1}: {novos} vagas novas (total: {len(vagas)}){extra}")

                # Se a página não trouxe nada novo, provavelmente acabaram os resultados
                if novos == 0 and externos_nesta_pagina == 0:
                    sem_resultado += 1

                pagina += 1
                time.sleep(1.5)

            # Pausa entre palavras-chave para não parecer robô
            if kw_idx < len(palavras) - 1:
                time.sleep(3)

        # Avalia se deve tentar próxima modalidade (fallback)
        novas_neste_modo = len(vagas) - vagas_antes_modo
        logger.info(f"Modalidade '{modo_nome}': {novas_neste_modo} vagas novas "
                    f"(total: {len(vagas)})")
        if len(vagas) >= limite_coleta:
            break
        if novas_neste_modo >= min_fallback:
            logger.info(f"  {novas_neste_modo} >= {min_fallback} — sem necessidade de fallback.")
            break
        logger.info(f"  Apenas {novas_neste_modo} vagas em '{modo_nome}' "
                    f"— tentando próxima modalidade.")

    # Segunda passagem: navega até cada vaga não-EA detectada, extrai link e enfileira
    if externos_possiveis:
        ext_list = list(externos_possiveis.values())[:20]
        logger.info(f"Verificando {len(ext_list)} possível(is) vaga(s) não-EA (link externo)...")
        for ext_vaga in ext_list:
            e_externo = _processar_card_externo(page, ext_vaga, config)
            if not e_externo:
                # Reclassificado como EA: adiciona à lista principal
                vagas[ext_vaga["job_id"]] = ext_vaga

    total = len(vagas)
    logger.info(f"Coleta concluída: {total} vaga(s) para candidatar. Iniciando candidaturas...")
    from .utils import WEB_MODE, write_web_msg
    if WEB_MODE:
        write_web_msg({"type": "log",
                       "message": f"Coleta concluída: {total} vaga(s). Iniciando candidaturas...",
                       "level": "info"})
    if not total:
        logger.warning(
            "Nenhuma vaga coletada. Verifique os screenshots em logs/ "
            "(sem_cards_*.png) para diagnosticar."
        )
    return list(vagas.values())
