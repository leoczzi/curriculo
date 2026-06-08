"""
Diagnóstico do modal de Candidatura Simplificada (Easy Apply).
Usa a busca corrigida para pegar 1 vaga real, abre, clica em candidatar
e despeja a estrutura do modal (botões, campos, labels).
"""
import sys, time, yaml
from pathlib import Path

BASE_DIR = Path(__file__).parent
sys.path.insert(0, str(BASE_DIR))

from playwright.sync_api import sync_playwright
from src.busca import coletar_vagas

SESSION_DIR = BASE_DIR / "session"
LOGS = BASE_DIR / "logs"

BTN_CANDIDATURA = [
    "button.jobs-apply-button",
    "button[aria-label*='Candidatura simplificada']",
    "button[aria-label*='Easy Apply']",
    ".jobs-apply-button--top-card button",
]


def main():
    config = yaml.safe_load(open(BASE_DIR / "config" / "config.yaml", encoding="utf-8"))
    # Busca rápida: só 1 keyword, 1 página
    config["busca"]["palavras_chave"] = ["Data Scientist"]

    pw = sync_playwright().start()
    ctx = pw.chromium.launch_persistent_context(
        user_data_dir=str(SESSION_DIR), headless=False,
        viewport={"width": 1366, "height": 900}, locale="pt-BR",
        args=["--disable-blink-features=AutomationControlled"],
    )
    page = ctx.new_page()

    vagas = coletar_vagas(page, config)
    if not vagas:
        print("!!! Nenhuma vaga coletada — não dá para testar o modal.")
        ctx.close(); pw.stop(); return

    vaga = vagas[0]
    print(f"\n>>> Testando candidatura: {vaga['titulo']} @ {vaga['empresa']}")
    print(f">>> {vaga['url']}")
    page.goto(vaga["url"], wait_until="domcontentloaded", timeout=30000)
    time.sleep(3)

    # Procura botão de candidatura
    print("\n=== BOTÃO DE CANDIDATURA ===")
    btn = None
    for sel in BTN_CANDIDATURA:
        el = page.query_selector(sel)
        existe = el is not None
        print(f"  [{'OK' if existe else '..'}] {sel}" + (f" -> '{el.inner_text().strip()[:40]}'" if existe else ""))
        if existe and not btn:
            btn = el

    if not btn:
        print("!!! Nenhum botão de candidatura encontrado.")
        page.screenshot(path=str(LOGS / "diag_apply_nobtn.png"))
        ctx.close(); pw.stop(); return

    print("\n>>> Clicando no botão de candidatura...")
    btn.click()
    time.sleep(3)

    # Inspeciona o modal
    print("\n=== MODAL ===")
    for sel in ["div.jobs-easy-apply-modal", "div[data-test-modal]",
                "div.artdeco-modal", "div[role='dialog']"]:
        n = len(page.query_selector_all(sel))
        print(f"  {n}  {sel}")

    modal = (page.query_selector("div.jobs-easy-apply-modal")
             or page.query_selector("div[role='dialog']"))
    if modal:
        print("\n=== CAMPOS DO MODAL (1º passo) ===")
        for sel in ["input[type='text']", "input[type='tel']", "input[type='number']",
                    "input[type='radio']", "input[type='checkbox']", "input[type='file']",
                    "select", "fieldset", "label", "textarea",
                    "div[data-test-text-entity-list-form-component]",
                    "div.fb-dash-form-element"]:
            n = len(modal.query_selector_all(sel))
            print(f"  {n}  {sel}")

        print("\n=== BOTÕES DO MODAL ===")
        for b in modal.query_selector_all("button"):
            al = b.get_attribute("aria-label") or ""
            txt = b.inner_text().strip()[:30]
            if al or txt:
                print(f"  aria-label='{al[:45]}' | texto='{txt}'")

        (LOGS / "diag_modal.html").write_text(modal.evaluate("el => el.outerHTML"), encoding="utf-8")
        print("\n>>> HTML do modal salvo em logs/diag_modal.html")

    page.screenshot(path=str(LOGS / "diag_modal.png"))
    print(">>> Screenshot salvo em logs/diag_modal.png")
    print("\n>>> Mantendo aberto 8s...")
    time.sleep(8)
    ctx.close(); pw.stop()
    print(">>> Concluído.")


if __name__ == "__main__":
    main()
