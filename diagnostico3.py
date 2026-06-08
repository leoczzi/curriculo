"""Inspeciona os botões da página de uma vaga para achar o seletor do Easy Apply."""
import sys, time
from pathlib import Path
BASE_DIR = Path(__file__).parent
sys.path.insert(0, str(BASE_DIR))
from playwright.sync_api import sync_playwright

SESSION_DIR = BASE_DIR / "session"
LOGS = BASE_DIR / "logs"
JOB_URL = "https://www.linkedin.com/jobs/view/4420152289/"

pw = sync_playwright().start()
ctx = pw.chromium.launch_persistent_context(
    user_data_dir=str(SESSION_DIR), headless=False,
    viewport={"width": 1366, "height": 900}, locale="pt-BR",
    args=["--disable-blink-features=AutomationControlled"],
)
page = ctx.new_page()
print(f">>> Abrindo {JOB_URL}")
page.goto(JOB_URL, wait_until="domcontentloaded", timeout=30000)
time.sleep(6)  # espera maior

print("\n=== TODOS OS BOTÕES (texto / aria-label / classes) ===")
for b in page.query_selector_all("button"):
    try:
        txt = (b.inner_text() or "").strip().replace("\n", " ")[:35]
        al  = (b.get_attribute("aria-label") or "")[:55]
        cls = (b.get_attribute("class") or "")[:60]
        idv = b.get_attribute("id") or ""
        # Só mostra os relevantes
        low = (txt + al).lower()
        if any(k in low for k in ["candidat", "apply", "simplific", "enviar", "salvar", "save"]):
            print(f"  TXT='{txt}' | ARIA='{al}' | ID='{idv}' | CLASS='{cls}'")
    except Exception:
        pass

print("\n=== TESTE DE SELETORES PARA O BOTÃO EASY APPLY ===")
candidatos = [
    "button.jobs-apply-button",
    "button.jobs-apply-button--top-card",
    ".jobs-apply-button--top-card",
    "button[aria-label*='Candidatura simplificada']",
    "button[aria-label*='andidatura simplificada']",
    "div.jobs-apply-button--top-card button",
    "div.jobs-s-apply button",
    ".jobs-apply-button",
    "button:has-text('Candidatura simplificada')",
]
for sel in candidatos:
    try:
        n = len(page.query_selector_all(sel))
    except Exception as e:
        n = f"ERRO {e}"
    print(f"  {n!s:>4}  {sel}")

# Salva HTML da top-card
tc = page.query_selector(".jobs-unified-top-card, .job-details-jobs-unified-top-card__container--two-pane, .jobs-details__main-content")
if tc:
    (LOGS / "diag_topcard.html").write_text(tc.evaluate("el => el.outerHTML"), encoding="utf-8")
    print("\n>>> top-card HTML salvo em logs/diag_topcard.html")

page.screenshot(path=str(LOGS / "diag_job.png"))
print(">>> screenshot logs/diag_job.png")
time.sleep(3)
ctx.close(); pw.stop()
print(">>> Concluído.")
