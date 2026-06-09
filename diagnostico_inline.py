"""
Diagnostica formulários inline que aparecem na página após clicar em Candidatar-se.
Salva screenshot e HTML do estado após o clique + scroll.
"""
import sys, time
from pathlib import Path
BASE_DIR = Path(__file__).parent
sys.path.insert(0, str(BASE_DIR))
from playwright.sync_api import sync_playwright

SESSION_DIR = BASE_DIR / "session"
LOGS = BASE_DIR / "logs"
JOB_URL = "https://www.linkedin.com/jobs/view/4411814911/"

SELS_BTN = [
    "a[aria-label*='Candidatar']",
    "button[aria-label*='Candidatar']",
    "a.jobs-apply-button",
    "button.jobs-apply-button",
]

pw = sync_playwright().start()
ctx = pw.chromium.launch_persistent_context(
    user_data_dir=str(SESSION_DIR), headless=False,
    viewport={"width":1366,"height":900}, locale="pt-BR",
    args=["--disable-blink-features=AutomationControlled"],
)
page = ctx.new_page()
print(f"Abrindo: {JOB_URL}")
page.goto(JOB_URL, wait_until="domcontentloaded", timeout=30000)
time.sleep(4)

# Screenshot ANTES
page.screenshot(path=str(LOGS/"inline_antes.png"))
print("Screenshot ANTES salvo.")

# Conta inputs visíveis antes
inputs_antes = [i for i in page.query_selector_all("input,select,textarea") if i.is_visible()]
print(f"Inputs visíveis ANTES: {len(inputs_antes)}")

# Clica no botão
for sel in SELS_BTN:
    btn = page.query_selector(sel)
    if btn and btn.is_visible():
        print(f"Clicando: {sel} | aria-label={btn.get_attribute('aria-label')}")
        print(f"  href={btn.get_attribute('href')}")
        btn.click()
        break

# Scroll e espera
time.sleep(2)
for _ in range(4):
    page.evaluate("window.scrollBy(0, 600)")
    time.sleep(0.8)
time.sleep(2)

# Screenshot DEPOIS
page.screenshot(path=str(LOGS/"inline_depois.png"), full_page=True)
print(f"\nURL após clique: {page.url}")

# Conta inputs visíveis depois
inputs_depois = [i for i in page.query_selector_all("input,select,textarea") if i.is_visible()]
print(f"Inputs visíveis DEPOIS: {len(inputs_depois)}")

# Mostra labels dos novos inputs
for inp in inputs_depois:
    try:
        inp_id = inp.get_attribute("id") or ""
        lbl = page.query_selector(f'label[for="{inp_id}"]') if inp_id else None
        label = lbl.inner_text().strip() if lbl else inp.get_attribute("placeholder") or inp.get_attribute("name") or "?"
        tipo = inp.get_attribute("type") or inp.evaluate("el => el.tagName")
        print(f"  [{tipo}] {label}")
    except Exception:
        pass

# Salva HTML
(LOGS/"inline_depois.html").write_text(page.evaluate("() => document.body.innerHTML"), encoding="utf-8")
print("\nlogs/inline_depois.png e inline_depois.html salvos.")
time.sleep(5)
ctx.close(); pw.stop()
