#!/usr/bin/env python3
"""
Sistema de Envio Automático de Currículos — LinkedIn
Uso: python src/main.py [--dry-run] [--max N] [--keywords "..."] [--paralelo N]
"""
import argparse
import sys
import time
import threading
import uuid
import yaml
import logging
from pathlib import Path
from rich.console import Console
from rich.table import Table

BASE_DIR = Path(__file__).parent.parent
sys.path.insert(0, str(BASE_DIR))

from src.utils import configurar_logging, aguardar, WEB_MODE, write_web_msg
from src.utils import register_tab, unregister_tab, set_tab_context, abas_aguardando_intervencao
from src.utils import set_live_page, iniciar_screenshot_worker, parar_screenshot_worker, send_screenshot
from src.browser import criar_contexto, fechar as fechar_browser
from src.login import garantir_login
from src import rastreamento
from src import fila as fila_mod
from src import busca as busca_mod
from src.candidatura import candidatar_com_page

console = Console()
STOP_FLAG = BASE_DIR / "data" / ".stop_flag"


def carregar_config(dry_run: bool = False, max_cand: int = 0,
                    keywords: str = "", paralelo: int = 0) -> dict:
    config_path = BASE_DIR / "config" / "config.yaml"
    with open(config_path, encoding="utf-8") as f:
        config = yaml.safe_load(f)
    if dry_run:
        config["candidatura"]["modo"] = "dry_run"
    if max_cand:
        config["candidatura"]["max_por_execucao"] = max_cand
    if keywords:
        config["busca"]["palavras_chave"] = [keywords]
    if paralelo:
        config["candidatura"]["max_paralelo"] = paralelo
    return config


def verificar_pre_requisitos() -> None:
    curriculo = BASE_DIR / "data" / "curriculo.pdf"
    perfil    = BASE_DIR / "config" / "perfil.yaml"
    config_p  = BASE_DIR / "config" / "config.yaml"
    erros = []
    if not curriculo.exists():
        erros.append(f"Currículo não encontrado: {curriculo}")
    if not perfil.exists():
        erros.append(f"Perfil não encontrado: {perfil}")
    if not config_p.exists():
        erros.append(f"Config não encontrada: {config_p}")
    if erros:
        for e in erros:
            logging.getLogger("bot_curriculo").error(e)
        sys.exit(1)
    with open(perfil, encoding="utf-8") as f:
        pd = yaml.safe_load(f) or {}
    if pd.get("nome_completo", "").startswith("Seu Nome"):
        if WEB_MODE:
            logging.getLogger("bot_curriculo").warning(
                "Perfil ainda tem dados de exemplo — configure na aba Perfil."
            )
        else:
            console.print("[yellow]AVISO: perfil.yaml ainda tem dados de exemplo.[/yellow]")
            if input("Continuar? (s/N) > ").strip().lower() != "s":
                sys.exit(0)


def exibir_resumo(resultados: dict) -> None:
    table = Table(title="Resumo da Sessão")
    table.add_column("Status", style="cyan")
    table.add_column("Quantidade", justify="right", style="bold")
    for status, qtd in resultados.items():
        cor = {"enviada": "green", "dry_run": "yellow", "pulada": "dim",
               "ja_candidatado": "cyan", "redirecionado": "yellow",
               "duplicada": "magenta", "erro": "red"}.get(status, "white")
        table.add_row(f"[{cor}]{status}[/{cor}]", str(qtd))
    console.print(table)
    historico = rastreamento.listar(10)
    if historico:
        ht = Table(title="Últimas 10 candidaturas")
        for col in ("Data", "Status", "Título", "Empresa"):
            ht.add_column(col)
        for h in historico:
            ht.add_row(h["data"], h["status"], h["titulo"], h["empresa"])
        console.print(ht)


# ── Worker para browsers headless (jobs 2..N) ─────────────────────────────────

def _worker_bg(vaga: dict, config: dict, dry_run: bool,
               storage_state: dict, results: dict, results_lock: threading.Lock) -> None:
    """Roda em thread própria com browser VISÍVEL — abre uma nova janela ao lado do principal."""
    from playwright.sync_api import sync_playwright

    tab_id = uuid.uuid4().hex[:8]
    resp_q = register_tab(tab_id)
    set_tab_context(tab_id, resp_q)

    pw = page = ctx = browser = None
    try:
        pw = sync_playwright().start()
        browser = pw.chromium.launch(
            headless=False,   # visível — o usuário vê o que está acontecendo
            args=["--disable-blink-features=AutomationControlled"],
        )
        ctx = browser.new_context(
            storage_state=storage_state,
            viewport={"width": 1280, "height": 900},
            locale="pt-BR",
            timezone_id="America/Sao_Paulo",
        )
        ctx.add_init_script(
            "Object.defineProperty(navigator, 'webdriver', {get: () => undefined})"
        )
        page = ctx.new_page()
        status = candidatar_com_page(page, vaga, config, dry_run=dry_run)
    except Exception as e:
        logging.getLogger("bot_curriculo").exception(
            f"Worker BG ({vaga.get('titulo','?')[:30]}): {e}"
        )
        status = "erro"
    finally:
        unregister_tab(tab_id)
        with results_lock:
            results[vaga["job_id"]] = status
        for obj, m in [(page, "close"), (ctx, "close"), (pw, "stop")]:
            try:
                if obj: getattr(obj, m)()
            except Exception:
                pass


# ── Modo paralelo ─────────────────────────────────────────────────────────────

def _executar_paralelo(pw_main, context_main, page_main,
                        vagas: list, config: dict, dry_run: bool,
                        limite: int, max_paralelo: int) -> dict:
    """
    Executa candidaturas em paralelo.
    - Job 1: usa o browser visível já aberto (page_main).
    - Jobs 2..N: threads com browsers headless usando storage_state.
    - max_paralelo: máximo de jobs simultâneos (inclui o job 1).
    """
    logger = logging.getLogger("bot_curriculo")
    results: dict = {}
    results_lock = threading.Lock()

    # Exporta sessão para os workers headless ANTES de fechar qualquer coisa
    storage_state = context_main.storage_state()
    logger.info("Sessão exportada para workers headless.")

    # Thread do job 1 (browser visível já aberto)
    tab_id_1 = uuid.uuid4().hex[:8]
    resp_q_1 = register_tab(tab_id_1)

    def _job1():
        set_tab_context(tab_id_1, resp_q_1)
        try:
            status = candidatar_com_page(page_main, vagas[0], config, dry_run=dry_run)
        except Exception as e:
            logger.exception(f"Job 1 erro: {e}")
            status = "erro"
        finally:
            unregister_tab(tab_id_1)
            with results_lock:
                results[vagas[0]["job_id"]] = status

    t1 = threading.Thread(target=_job1, daemon=True, name="worker-job1")
    t1.start()

    # Scheduler: gerencia jobs 2..N em background
    active_bg: list[threading.Thread] = []
    vaga_idx = 1   # jobs a partir do índice 1

    while True:
        active_bg = [t for t in active_bg if t.is_alive()]

        if STOP_FLAG.exists():
            STOP_FLAG.unlink(missing_ok=True)
            logger.info("Parada solicitada — aguardando workers terminarem.")
            if WEB_MODE:
                write_web_msg({"type": "log",
                               "message": "Parada suave — aguardando candidaturas em andamento.",
                               "level": "warning"})
            break

        with results_lock:
            done = sum(1 for s in results.values() if s in ("enviada", "dry_run"))

        job1_alive = t1.is_alive()
        total_active = len(active_bg) + (1 if job1_alive else 0)

        # Condição de saída: todos terminaram E não há mais vagas
        if not job1_alive and not active_bg and (vaga_idx >= len(vagas) or done >= limite):
            break

        # Abre nova janela APENAS quando alguma aba está aguardando resposta do usuário
        aguardando = abas_aguardando_intervencao()
        pode_abrir = (
            aguardando > 0                  # só abre quando há intervenção pendente
            and total_active < max_paralelo # respeita o limite de abas simultâneas
            and vaga_idx < len(vagas)
            and done < limite
        )
        if pode_abrir:
            vaga = vagas[vaga_idx]
            vaga_idx += 1
            t = threading.Thread(
                target=_worker_bg,
                args=(vaga, config, dry_run, storage_state, results, results_lock),
                daemon=True,
                name=f"worker-{vaga['job_id']}",
            )
            t.start()
            active_bg.append(t)
            logger.info(
                f"Nova janela aberta ({aguardando} aba(s) aguardando resposta): "
                f"{vaga['titulo'][:40]} @ {vaga['empresa']}"
            )
        else:
            time.sleep(0.4)

    # Aguarda tudo terminar
    t1.join(timeout=3600)
    for t in active_bg:
        t.join(timeout=3600)

    return results


# ── Main ──────────────────────────────────────────────────────────────────────

def main() -> None:
    parser = argparse.ArgumentParser(description="Bot de Currículo — Envio de Currículos")
    parser.add_argument("--dry-run", action="store_true",
                        help="Preenche formulários mas NÃO envia")
    parser.add_argument("--max", type=int, default=0, metavar="N",
                        help="Máximo de candidaturas nesta execução")
    parser.add_argument("--keywords", type=str, default="", metavar="TERMO",
                        help='Busca apenas este termo')
    parser.add_argument("--paralelo", type=int, default=0, metavar="N",
                        help="Número de abas em paralelo (0 = usa o config)")
    parser.add_argument("--debug-url", type=str, default="", metavar="URL",
                        help="Debug: testa uma URL específica (preenche mas aguarda aprovação)")
    parser.add_argument("--buscar-apenas", action="store_true",
                        help="Só busca e enfileira vagas externas — sem automação")
    parser.add_argument("--executar-fila", action="store_true",
                        help="Processa itens aprovados da fila (Greenhouse/Gupy) sem busca no LinkedIn")
    parser.add_argument("--dominios", type=str, default="",
                        help="Domínios a processar na fila, separados por vírgula (ex: gupy,greenhouse)")
    parser.add_argument("--apenas-simp", action="store_true",
                        help="Candidatura Simplificada apenas — não processa fila prévia")
    args = parser.parse_args()

    logger = configurar_logging()

    console.print("\n[bold blue]Sistema de Envio de Currículos — LinkedIn[/bold blue]")
    if args.dry_run:
        console.print("[yellow]Modo DRY-RUN ativo.[/yellow]\n")

    verificar_pre_requisitos()

    # ── Modo busca apenas: coleta links externos sem automação ────────────────
    if args.buscar_apenas:
        config = carregar_config(max_cand=args.max, keywords=args.keywords)
        config.setdefault("formatos_candidatura", {})["buscar_sem_easy_apply"] = True
        pw = context = page = None
        try:
            pw, context, page = criar_contexto()
            set_live_page(page)
            iniciar_screenshot_worker(intervalo=3.0)
            garantir_login(page)
            logger.info("Executar Busca: coletando links externos...")
            if WEB_MODE:
                write_web_msg({"type": "log",
                               "message": "Executar Busca: coletando vagas...", "level": "info"})
            busca_mod.coletar_vagas(page, config)
            contagem = fila_mod.contagem()
            if WEB_MODE:
                write_web_msg({"type": "fila_atualizada", "contagem": contagem})
                write_web_msg({"type": "busca_concluida", "contagem": contagem})
        except Exception as e:
            logger.exception(f"Erro na busca: {e}")
            if WEB_MODE:
                write_web_msg({"type": "log",
                               "message": f"Erro na busca: {e}", "level": "error"})
        finally:
            parar_screenshot_worker()
            rastreamento.fechar()
            if pw and context:
                fechar_browser(pw, context)
        return

    # ── Modo executar fila: processa aprovados com filtro de domínio ──────────
    if args.executar_fila:
        dominios = [d.strip() for d in args.dominios.split(",") if d.strip()] if args.dominios else []
        config = carregar_config(dry_run=args.dry_run, max_cand=args.max)
        pw = context = page = None
        try:
            pw, context, page = criar_contexto()
            set_live_page(page)
            iniciar_screenshot_worker(intervalo=3.0)
            aprovadas = fila_mod.listar(status="aprovado", dominios=dominios or None)
            logger.info(f"Executar Fila: {len(aprovadas)} item(s) aprovados"
                        + (f" [{', '.join(dominios)}]" if dominios else ""))
            if WEB_MODE:
                write_web_msg({"type": "log",
                               "message": f"Executar Fila: {len(aprovadas)} vaga(s) para processar"
                                          + (f" ({', '.join(dominios)})" if dominios else ""),
                               "level": "info"})
            resultados: dict = {}
            tab_id_f = uuid.uuid4().hex[:8]
            set_tab_context(tab_id_f, register_tab(tab_id_f))
            with open(BASE_DIR / "config" / "perfil.yaml", encoding="utf-8") as _pf:
                _perfil_fila = yaml.safe_load(_pf) or {}
            from src.greenhouse import e_greenhouse, candidatar_greenhouse
            from src.gupy import e_gupy, candidatar_gupy
            for item in aprovadas:
                if STOP_FLAG.exists():
                    break
                url_ext = item.get("url_externa") or item.get("url") or ""
                titulo = item.get("titulo", "")
                empresa = item.get("empresa", "")
                logger.info(f"  Fila: {titulo} @ {empresa} → {url_ext[:60]}")
                if WEB_MODE:
                    write_web_msg({"type": "log",
                                   "message": f"Processando: {titulo} @ {empresa}",
                                   "level": "info"})

                # Dedup cross-ATS: já apliquei a essa função/empresa em qualquer fonte?
                if config.get("anti_duplicata", {}).get("por_similaridade_titulo", True):
                    _meses = config.get("anti_duplicata", {}).get("meses_para_reaplicar", 2)
                    _dup = rastreamento.ja_aplicou_semelhante(titulo, empresa, meses_reaplicar=_meses)
                    if _dup:
                        logger.info(f"  Fila: DUPLICATA cross-ATS — já enviei para "
                                    f"'{_dup['titulo']}' @ {_dup['empresa']} em {_dup['data']}. Pulando.")
                        if WEB_MODE:
                            write_web_msg({"type": "log",
                                           "message": f"Pulando duplicata: {titulo} (já enviado em {_dup['data']})",
                                           "level": "warning"})
                        resultados["duplicada"] = resultados.get("duplicada", 0) + 1
                        fila_mod.marcar_processado(item["job_id"])
                        continue

                try:
                    if e_greenhouse(url_ext):
                        st = candidatar_greenhouse(page, url_ext, _perfil_fila, config,
                                                   dry_run=args.dry_run)
                    elif e_gupy(url_ext):
                        st = candidatar_gupy(page, url_ext, _perfil_fila, config,
                                             dry_run=args.dry_run,
                                             sem_linkedin_sso=True)
                    else:
                        st = "erro"
                        logger.warning(f"  Domínio não suportado: {url_ext[:60]}")
                except Exception as _e:
                    st = "erro"
                    logger.error(f"  Erro ao processar {url_ext[:60]}: {_e}")
                resultados[st] = resultados.get(st, 0) + 1
                send_screenshot(page)
                if st == "enviada":
                    # Registra no banco para dedup cross-ATS futuro
                    if not args.dry_run:
                        rastreamento.registrar(item["job_id"], titulo, empresa, "enviada")
                    fila_mod.marcar_processado(item["job_id"])
                elif st == "dry_run":
                    fila_mod.marcar_processado(item["job_id"])
                if st not in ("pulada", "duplicada"):
                    aguardar(config, extra=True, page=page)
            unregister_tab(tab_id_f)
            if WEB_MODE:
                write_web_msg({"type": "fila_atualizada", "contagem": fila_mod.contagem()})
                write_web_msg({"type": "done", "results": resultados})
        except Exception as e:
            logger.exception(f"Erro no executar fila: {e}")
        finally:
            parar_screenshot_worker()
            rastreamento.fechar()
            if pw and context:
                fechar_browser(pw, context)
        return

    config = carregar_config(dry_run=args.dry_run, max_cand=args.max,
                             keywords=args.keywords, paralelo=args.paralelo)

    max_exec      = config["candidatura"].get("max_por_execucao", 10)
    max_dia       = config["candidatura"].get("max_por_dia", 20)
    max_paralelo  = config["candidatura"].get("max_paralelo", 1)
    dry_run       = config["candidatura"].get("modo") == "dry_run"

    hoje = rastreamento.candidaturas_hoje()
    if hoje >= max_dia and not dry_run:
        msg = f"Limite diário atingido ({hoje}/{max_dia}). Bot encerrado."
        logger.warning(msg)
        if WEB_MODE:
            write_web_msg({"type": "log", "message": msg, "level": "warning"})
            write_web_msg({"type": "done", "results": {}})
        sys.exit(0)

    disponivel_hoje = max_dia - hoje
    limite = min(max_exec, disponivel_hoje) if not dry_run else max_exec
    if limite <= 0:
        msg = f"Limite diário atingido ({hoje}/{max_dia}). Bot encerrado."
        logger.warning(msg)
        if WEB_MODE:
            write_web_msg({"type": "log", "message": msg, "level": "warning"})
            write_web_msg({"type": "done", "results": {}})
        sys.exit(0)

    logger.info(f"Limite: {limite} candidaturas | Paralelo: {max_paralelo} aba(s)")

    pw = context = page = None
    resultados = {"enviada": 0, "dry_run": 0, "pulada": 0, "ja_candidatado": 0,
                  "redirecionado": 0, "duplicada": 0, "ban_easy_apply": 0, "erro": 0}
    candidatadas = 0

    try:
        pw, context, page = criar_contexto()
        set_live_page(page)
        iniciar_screenshot_worker(intervalo=3.0)

        # ── Modo debug: testa uma URL específica ──────────────────────────────
        if args.debug_url:
            import re as _re
            from src.greenhouse import e_greenhouse, candidatar_greenhouse
            from src.gupy import e_gupy, candidatar_gupy

            debug_url = args.debug_url.strip()

            # URL de ATS direto → NÃO abre o LinkedIn (evita ban)
            _ats_direto = e_greenhouse(debug_url) or e_gupy(debug_url)
            if not _ats_direto:
                garantir_login(page)
            tab_id_d = uuid.uuid4().hex[:8]
            set_tab_context(tab_id_d, register_tab(tab_id_d))

            # Carrega perfil (necessário para handlers de ATS)
            _perfil_path = BASE_DIR / "config" / "perfil.yaml"
            with open(_perfil_path, encoding="utf-8") as _f:
                _perfil = yaml.safe_load(_f) or {}

            # URL direta de ATS (Greenhouse / Gupy) → chama o handler diretamente,
            # sem passar pelo LinkedIn (evita ban e é mais rápido para testar)
            if e_greenhouse(debug_url):
                logger.info(f"Modo DEBUG (Greenhouse direto): {debug_url}")
                if WEB_MODE:
                    write_web_msg({"type": "log",
                                   "message": f"Debug Greenhouse: {debug_url}",
                                   "level": "info"})
                status = candidatar_greenhouse(page, debug_url, _perfil, config,
                                               dry_run=False, debug_mode=True)
                send_screenshot(page)

            elif e_gupy(debug_url):
                logger.info(f"Modo DEBUG (Gupy direto): {debug_url}")
                if WEB_MODE:
                    write_web_msg({"type": "log",
                                   "message": f"Debug Gupy: {debug_url}",
                                   "level": "info"})
                status = candidatar_gupy(page, debug_url, _perfil, config,
                                         dry_run=False, debug_mode=True)
                send_screenshot(page)

            else:
                # URL do LinkedIn (comportamento original)
                m = _re.search(r'currentJobId=(\d+)|/jobs/view/(\d+)', debug_url)
                job_id = (m.group(1) or m.group(2)) if m else "debug"
                vaga_debug = {
                    "job_id": job_id,
                    "titulo": f"[DEBUG] job {job_id}",
                    "empresa": "Debug",
                    "url": f"https://www.linkedin.com/jobs/view/{job_id}/",
                }
                logger.info(f"Modo DEBUG (LinkedIn): testando job_id={job_id}")
                if WEB_MODE:
                    write_web_msg({"type": "log",
                                   "message": f"Debug: testando {vaga_debug['url']}",
                                   "level": "info"})
                status = candidatar_com_page(page, vaga_debug, config,
                                              dry_run=False, debug_mode=True)

            unregister_tab(tab_id_d)
            logger.info(f"Debug concluído: status={status}")
            if WEB_MODE:
                write_web_msg({"type": "done", "results": {status: 1}})
            return   # encerra sem busca normal

        # Fluxo normal: verifica login do LinkedIn antes de buscar vagas
        garantir_login(page)

        # --apenas-simp: força f_AL=true e desativa detecção de externos
        if args.apenas_simp:
            fmt = config.setdefault("formatos_candidatura", {})
            fmt["easy_apply"] = True
            fmt["buscar_sem_easy_apply"] = False

        # ── Processa vagas aprovadas da fila primeiro (não em modo --apenas-simp) ──
        aprovadas = [] if args.apenas_simp else fila_mod.listar(status="aprovado")
        if aprovadas:
            logger.info(f"Processando {len(aprovadas)} vaga(s) aprovadas da fila...")
            if WEB_MODE:
                write_web_msg({"type": "log",
                               "message": f"Processando {len(aprovadas)} vaga(s) aprovadas da fila...",
                               "level": "info"})
            tab_id_fila = uuid.uuid4().hex[:8]
            resp_q_fila = register_tab(tab_id_fila)
            set_tab_context(tab_id_fila, resp_q_fila)
            for item in aprovadas:
                if STOP_FLAG.exists():
                    break
                if candidatadas >= limite:
                    break
                status = candidatar_com_page(page, item, config, dry_run=dry_run)
                resultados[status] = resultados.get(status, 0) + 1
                if status == "enviada":
                    fila_mod.marcar_processado(item["job_id"])
                    candidatadas += 1
                elif status == "dry_run":
                    fila_mod.marcar_processado(item["job_id"])
                    candidatadas += 1
                if status not in ("pulada", "duplicada"):
                    aguardar(config, extra=True)
            unregister_tab(tab_id_fila)
            if WEB_MODE:
                write_web_msg({"type": "fila_atualizada", "contagem": fila_mod.contagem()})

        # ── Busca normal ───────────────────────────────────────────────────────
        console.print("\n[bold]Buscando vagas...[/bold]")
        vagas = busca_mod.coletar_vagas(page, config)

        if not vagas:
            try:
                console.print("[yellow]Nenhuma vaga encontrada.[/yellow]")
            except Exception:
                logger.info("Nenhuma vaga encontrada.")
            return

        try:
            console.print(f"\n[green]{len(vagas)} vagas encontradas.[/green] Iniciando...\n")
        except Exception:
            logger.info(f"{len(vagas)} vagas encontradas. Iniciando...")

        if max_paralelo > 1 and len(vagas) > 1:
            # ── Modo paralelo ─────────────────────────────────────────────────
            raw = _executar_paralelo(pw, context, page, vagas, config,
                                     dry_run, limite, max_paralelo)
            for status in raw.values():
                resultados[status] = resultados.get(status, 0) + 1
        else:
            # ── Modo sequencial (padrão) ───────────────────────────────────────
            # Registra tab para o roteador de stdin funcionar em WEB_MODE
            tab_id = uuid.uuid4().hex[:8]
            resp_q = register_tab(tab_id)
            set_tab_context(tab_id, resp_q)

            # candidatadas já inicializado antes — preserva o que foi enviado pela fila
            for vaga in vagas:
                if STOP_FLAG.exists():
                    STOP_FLAG.unlink(missing_ok=True)
                    logger.info("Parada solicitada.")
                    if WEB_MODE:
                        write_web_msg({"type": "log",
                                       "message": "Parada suave concluída.", "level": "warning"})
                    break

                if candidatadas >= limite:
                    break

                status = candidatar_com_page(page, vaga, config, dry_run=dry_run)
                resultados[status] = resultados.get(status, 0) + 1
                send_screenshot(page)

                if status in ("enviada", "dry_run"):
                    candidatadas += 1
                if status not in ("pulada", "duplicada"):
                    aguardar(config, extra=True, page=page)

            unregister_tab(tab_id)

    except KeyboardInterrupt:
        console.print("\n[yellow]Interrompido.[/yellow]")
    except Exception as e:
        logger.exception(f"Erro fatal: {e}")
    finally:
        parar_screenshot_worker()
        rastreamento.fechar()
        if pw and context:
            fechar_browser(pw, context)

    exibir_resumo(resultados)
    if WEB_MODE:
        write_web_msg({"type": "done", "results": resultados})


if __name__ == "__main__":
    main()
