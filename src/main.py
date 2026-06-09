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
    args = parser.parse_args()

    logger = configurar_logging()

    console.print("\n[bold blue]Sistema de Envio de Currículos — LinkedIn[/bold blue]")
    if args.dry_run:
        console.print("[yellow]Modo DRY-RUN ativo.[/yellow]\n")

    verificar_pre_requisitos()
    config = carregar_config(dry_run=args.dry_run, max_cand=args.max,
                             keywords=args.keywords, paralelo=args.paralelo)

    max_exec      = config["candidatura"].get("max_por_execucao", 10)
    max_dia       = config["candidatura"].get("max_por_dia", 20)
    max_paralelo  = config["candidatura"].get("max_paralelo", 1)
    dry_run       = config["candidatura"].get("modo") == "dry_run"

    hoje = rastreamento.candidaturas_hoje()
    if hoje >= max_dia and not dry_run:
        console.print(f"[yellow]Limite diário atingido ({hoje}/{max_dia}).[/yellow]")
        sys.exit(0)

    disponivel_hoje = max_dia - hoje
    limite = min(max_exec, disponivel_hoje) if not dry_run else max_exec
    if limite <= 0:
        console.print("[yellow]Limite diário atingido.[/yellow]")
        sys.exit(0)

    logger.info(f"Limite: {limite} candidaturas | Paralelo: {max_paralelo} aba(s)")

    pw = context = page = None
    resultados = {"enviada": 0, "dry_run": 0, "pulada": 0, "ja_candidatado": 0,
                  "redirecionado": 0, "duplicada": 0, "ban_easy_apply": 0, "erro": 0}
    candidatadas = 0

    try:
        pw, context, page = criar_contexto()
        garantir_login(page)

        # ── Modo debug: testa uma URL específica ──────────────────────────────
        if args.debug_url:
            import re as _re
            m = _re.search(r'currentJobId=(\d+)|/jobs/view/(\d+)', args.debug_url)
            job_id = (m.group(1) or m.group(2)) if m else "debug"
            vaga_debug = {
                "job_id": job_id,
                "titulo": f"[DEBUG] job {job_id}",
                "empresa": "Debug",
                "url": f"https://www.linkedin.com/jobs/view/{job_id}/",
            }
            logger.info(f"Modo DEBUG: testando job_id={job_id}")
            if WEB_MODE:
                write_web_msg({"type": "log",
                               "message": f"Debug: testando {vaga_debug['url']}",
                               "level": "info"})
            tab_id_d = uuid.uuid4().hex[:8]
            set_tab_context(tab_id_d, register_tab(tab_id_d))
            status = candidatar_com_page(page, vaga_debug, config,
                                          dry_run=False, debug_mode=True)
            unregister_tab(tab_id_d)
            logger.info(f"Debug concluído: status={status}")
            if WEB_MODE:
                write_web_msg({"type": "done", "results": {status: 1}})
            return   # encerra sem busca normal

        # ── Processa vagas aprovadas da fila primeiro ─────────────────────────
        aprovadas = fila_mod.listar(status="aprovado")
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
            console.print("[yellow]Nenhuma vaga encontrada.[/yellow]")
            return

        console.print(f"\n[green]{len(vagas)} vagas encontradas.[/green] Iniciando...\n")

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

                if status in ("enviada", "dry_run"):
                    candidatadas += 1
                if status not in ("pulada", "duplicada"):
                    aguardar(config, extra=True)

            unregister_tab(tab_id)

    except KeyboardInterrupt:
        console.print("\n[yellow]Interrompido.[/yellow]")
    except Exception as e:
        logger.exception(f"Erro fatal: {e}")
    finally:
        rastreamento.fechar()
        if pw and context:
            fechar_browser(pw, context)

    exibir_resumo(resultados)
    if WEB_MODE:
        write_web_msg({"type": "done", "results": resultados})


if __name__ == "__main__":
    main()
