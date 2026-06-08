"""Abre o modal de Candidatura Simplificada e despeja sua estrutura (SEM enviar)."""
import sys, time, json
from pathlib import Path
BASE_DIR = Path(__file__).parent
sys.path.insert(0, str(BASE_DIR))
from playwright.sync_api import sync_playwright

SESSION_DIR = BASE_DIR / "session"
LOGS = BASE_DIR / "logs"
JOB_URL = "https://www.linkedin.com/jobs/view/4420152289/"

SEL_APPLY = "a[aria-label*='andidatura simplificada'], button[aria-label*='andidatura simplificada']"

pw = sync_playwright().start()
ctx = pw.chromium.launch_persistent_context(
    user_data_dir=str(SESSION_DIR), headless=False,
    viewport={"width": 1366, "height": 900}, locale="pt-BR",
    args=["--disable-blink-features=AutomationControlled"],
)
page = ctx.new_page()
page.goto(JOB_URL, wait_until="domcontentloaded", timeout=30000)
time.sleep(5)

btn = page.query_selector(SEL_APPLY)
print(f">>> Botão Easy Apply encontrado: {btn is not None}")
if not btn:
    print("!!! abortando"); ctx.close(); pw.stop(); sys.exit()

btn.click()
time.sleep(4)

print("\n=== CONTAINERS DE MODAL ===")
for sel in ["div[role='dialog']", "div.artdeco-modal", "div.jobs-easy-apply-modal",
            "[data-test-modal]", "div.artdeco-modal-overlay"]:
    print(f"  {len(page.query_selector_all(sel))}  {sel}")

modal = page.query_selector("div[role='dialog']") or page.query_selector("div.artdeco-modal")
if not modal:
    print("!!! Modal não encontrado"); page.screenshot(path=str(LOGS/'diag5_nomodal.png')); ctx.close(); pw.stop(); sys.exit()

print("\n=== CAMPOS DO MODAL (passo 1) ===")
for sel in ["input", "input[type='text']", "input[type='tel']", "input[type='radio']",
            "input[type='checkbox']", "input[type='file']", "select", "textarea",
            "fieldset", "label"]:
    print(f"  {len(modal.query_selector_all(sel))}  {sel}")

print("\n=== LABELS VISÍVEIS ===")
for lb in modal.query_selector_all("label")[:15]:
    t = (lb.inner_text() or "").strip().replace("\n"," ")[:60]
    fr = lb.get_attribute("for") or ""
    if t: print(f"  for='{fr}' :: {t}")

print("\n=== BOTÕES DO MODAL (rodapé/navegação) ===")
for b in modal.query_selector_all("button"):
    al = (b.get_attribute("aria-label") or "")[:50]
    tx = (b.inner_text() or "").strip().replace("\n"," ")[:30]
    if al or tx: print(f"  ARIA='{al}' | TXT='{tx}'")

(LOGS/"diag5_modal.html").write_text(modal.evaluate("el=>el.outerHTML"), encoding="utf-8")
page.screenshot(path=str(LOGS/"diag5_modal.png"))
print("\n>>> logs/diag5_modal.html e diag5_modal.png salvos")
time.sleep(2)
ctx.close(); pw.stop()
print(">>> Concluído (nada foi enviado).")
