import time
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
    "pessoas com deficiencia",   # quando aparece entre parênteses no título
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
_TOKENS_ESCOPO = {"cientista", "dados", "data", "scientist", "ciencia", "science", "ml", "analytics"}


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
        # job_id: o <li> tem data-occludable-job-id (disponível mesmo sem render);
        # o card interno tem data-job-id quando renderizado.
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

        # Título: prioriza aria-label (limpo), senão primeira linha do texto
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

        # Descarta vagas exclusivas para grupos específicos (PCD, mulheres, etc.)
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


def coletar_vagas(page: Page, config: dict) -> list[dict]:
    """
    Percorre palavras-chave e modalidades de trabalho (remoto → híbrido → presencial).
    Só passa para a próxima modalidade se a anterior retornar poucas vagas.
    """
    busca = config.get("busca", {})
    palavras = busca.get("palavras_chave", [])
    blacklist = busca.get("palavras_blacklist", [])
    vagas: dict[str, dict] = {}
    vistos_te: set[str] = set()

    max_exec = (config.get("candidatura", {}).get("max_por_execucao") or 10)
    limite_coleta = max(max_exec * 3, 30)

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

            while sem_resultado < 2 and pagina < 40 and len(vagas) < limite_coleta:
                url = _montar_url(keyword, config, pagina,
                                  localizacao_override=localizacao, f_wt_override=f_wt)
            logger.info(f"  Carregando página {pagina + 1}: {url}")

            # goto com 1 retry (o LinkedIn às vezes aborta a 1ª navegação)
            carregou = False
            for tentativa in range(2):
                try:
                    page.goto(url, timeout=30000, wait_until="domcontentloaded")
                    carregou = True
                    break
                except Exception as e:
                    logger.warning(f"  Tentativa {tentativa + 1} falhou ao carregar: {e}")
                    time.sleep(2)
            if not carregou:
                logger.warning(f"  Desistindo da página {pagina + 1} após 2 tentativas.")
                break

            time.sleep(2.5)

            # Detecta redirecionamento para login/authwall
            if "login" in page.url or "authwall" in page.url:
                logger.error("Sessão expirou (redirecionado para login). Refaça o login.")
                _dump_diagnostico(page, f"erro_login_{kw_idx}")
                return list(vagas.values())

            # Aguarda os cards aparecerem
            try:
                page.wait_for_selector(SEL_CARD, timeout=12000)
            except Exception:
                logger.info(f"  Nenhum card ({SEL_CARD}) na página {pagina + 1}.")
                if pagina == 0:
                    _dump_diagnostico(page, f"sem_cards_{kw_idx}_{keyword[:15].replace(' ', '_')}")
                sem_resultado += 1
                pagina += 1
                continue

            _scroll_lista(page)

            cards = page.query_selector_all(SEL_CARD)
            logger.info(f"  {len(cards)} cards encontrados no DOM.")

            if not cards:
                sem_resultado += 1
                pagina += 1
                continue

            sem_resultado = 0
            novos = 0
            fora_dos_termos = 0
            for card in cards:
                vaga = _extrair_card(card)
                if not vaga or vaga["job_id"] in vagas:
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

                # Vaga fora dos termos de busca → fila de aprovação, não processa agora
                if _e_fora_dos_termos(vaga["titulo"]):
                    from . import fila as fila_mod
                    from .utils import WEB_MODE, write_web_msg
                    adicionada = fila_mod.adicionar(vaga, motivo="fora dos termos de busca")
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

            extra = f" | {fora_dos_termos} p/ fila" if fora_dos_termos else ""

            logger.info(f"  Página {pagina + 1}: {novos} vagas novas (total: {len(vagas)}){extra}")

            # Se a página não trouxe nenhuma vaga nova, provavelmente acabaram os resultados
            if novos == 0:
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

    logger.info(f"Total de vagas encontradas (deduplicadas): {len(vagas)}")
    if not vagas:
        logger.warning(
            "Nenhuma vaga coletada. Verifique os screenshots em logs/ "
            "(sem_cards_*.png) para diagnosticar."
        )
    return list(vagas.values())
