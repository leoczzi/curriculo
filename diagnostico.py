"""
Diagnóstico do DOM do LinkedIn — usa a sessão logada para inspecionar a
estrutura atual da página de busca e do modal de candidatura.

Gera:
  logs/diag_search.png   — screenshot da busca
  logs/diag_search.html  — HTML do container de resultados
  saída no terminal       — contagem de cada seletor candidato
"""
import sys
import time
from pathlib import Path

BASE_DIR = Path(__file__).parent
sys.path.insert(0, str(BASE_DIR))

from playwright.sync_api import sync_playwright

SESSION_DIR = BASE_DIR / "session"
LOGS = BASE_DIR / "logs"
LOGS.mkdir(exist_ok=True)

# URL de busca simples (1 keyword) para inspecionar
URL = ("https://www.linkedin.com/jobs/search/?keywords=Data%20Scientist"
       "&f_AL=true&location=Brasil")

# Seletores candidatos para os CARDS de vaga
CARD_SELECTORS = [
    "li.scaffold-layout__list-item",
    "li.jobs-search-results__list-item",
    "div.job-card-container",
    "div.job-card-container--clickable",
    "div.job-card-job-posting-card-wrapper",
    "[data-job-id]",
    "[data-occludable-job-id]",
    "ul.scaffold-layout__list-container > li",
    "div.jobs-search-results-list",
    "ul.jobs-search__results-list > li",
    "a.job-card-container__link",
    "a.job-card-list__title",
    "a.job-card-list__title--link",
    "a[href*='/jobs/view/']",
]


def main():
    pw = sync_playwright().start()
    ctx = pw.chromium.launch_persistent_context(
        user_data_dir=str(SESSION_DIR),
        headless=False,
        viewport={"width": 1366, "height": 900},
        locale="pt-BR",
        args=["--disable-blink-features=AutomationControlled"],
    )
    page = ctx.new_page()

    print(f"\n>>> Navegando para: {URL}")
    page.goto(URL, wait_until="domcontentloaded", timeout=30000)
    time.sleep(4)

    print(f">>> URL final: {page.url}")
    print(f">>> Título: {page.title()}")

    if "login" in page.url or "authwall" in page.url:
        print("!!! REDIRECIONADO PARA LOGIN — sessão expirada. Faça login novamente.")
        ctx.close(); pw.stop(); return

    # Scroll para forçar carregamento lazy dos cards
    print(">>> Fazendo scroll para carregar cards...")
    for i in range(6):
        page.mouse.wheel(0, 1200)
        time.sleep(0.8)
    page.mouse.wheel(0, -3000)
    time.sleep(1)

    print("\n=== CONTAGEM DE SELETORES (CARDS) ===")
    for sel in CARD_SELECTORS:
        try:
            n = len(page.query_selector_all(sel))
        except Exception as e:
            n = f"ERRO: {e}"
        marca = "  <<<" if isinstance(n, int) and n > 0 else ""
        print(f"  {n!s:>5}  {sel}{marca}")

    # Inspeciona o primeiro elemento com data-job-id (estrutura interna)
    print("\n=== ESTRUTURA DO PRIMEIRO CARD (data-job-id) ===")
    card = page.query_selector("[data-job-id]") or page.query_selector("[data-occludable-job-id]")
    if card:
        job_id = card.get_attribute("data-job-id") or card.get_attribute("data-occludable-job-id")
        print(f"  job_id detectado: {job_id}")
        print(f"  tag: {card.evaluate('el => el.tagName')}")
        print(f"  classes: {card.get_attribute('class')}")
        # Procura título e empresa dentro do card
        for sub in ["a.job-card-container__link", "a.job-card-list__title",
                    "a.job-card-list__title--link", ".artdeco-entity-lockup__title",
                    ".job-card-container__primary-description",
                    ".artdeco-entity-lockup__subtitle",
                    ".job-card-container__company-name"]:
            el = card.query_selector(sub)
            txt = (el.inner_text().strip()[:60] if el else "—")
            print(f"    [{ 'OK' if el else '..'}] {sub}: {txt}")
        # HTML do card (limitado)
        html = card.evaluate("el => el.outerHTML")
        (LOGS / "diag_card.html").write_text(html, encoding="utf-8")
        print(f"  -> HTML do card salvo em logs/diag_card.html ({len(html)} chars)")
    else:
        print("  NENHUM card com data-job-id encontrado!")

    # Screenshot + HTML geral
    page.screenshot(path=str(LOGS / "diag_search.png"))
    print(f"\n>>> Screenshot salvo em logs/diag_search.png")

    body = page.content()
    (LOGS / "diag_search.html").write_text(body, encoding="utf-8")
    print(f">>> HTML completo salvo em logs/diag_search.html ({len(body)} chars)")

    print("\n>>> Mantendo navegador aberto por 8s para inspeção visual...")
    time.sleep(8)

    ctx.close()
    pw.stop()
    print(">>> Diagnóstico concluído.")


if __name__ == "__main__":
    main()
