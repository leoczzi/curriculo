"""Testa preenchimento de combobox react-select do novo Greenhouse (ao vivo)."""
import sys, time
from pathlib import Path
BASE_DIR = Path(__file__).parent
sys.path.insert(0, str(BASE_DIR))
from playwright.sync_api import sync_playwright

GH_URL = "https://job-boards.greenhouse.io/arc4/jobs/5997374004"
SESSION_DIR = BASE_DIR / "session"
LOGS = BASE_DIR / "logs"

pw = sync_playwright().start()
ctx = pw.chromium.launch_persistent_context(
    user_data_dir=str(SESSION_DIR), headless=False,
    viewport={"width": 1280, "height": 900}, locale="pt-BR",
    args=["--disable-blink-features=AutomationControlled"],
)
page = ctx.new_page()
page.goto(GH_URL, wait_until="domcontentloaded", timeout=30000)
time.sleep(4)

# Revela o form se necessário
for sel in ("a:has-text('Apply')", "button:has-text('Apply')", "#apply_button"):
    b = page.query_selector(sel)
    if b and b.is_visible():
        try: b.click(); time.sleep(2)
        except: pass
        break

print("=== TESTE COMBOBOX: País -> Brasil ===")
inp = page.query_selector("#country")
if not inp:
    print("input #country não encontrado"); ctx.close(); pw.stop(); sys.exit(1)

inp.scroll_into_view_if_needed()
inp.click()
time.sleep(0.6)
# digita devagar
for ch in "Brasil":
    inp.type(ch, delay=90)
time.sleep(1.2)

# Dump das opções que apareceram
opcoes = page.evaluate(r"""() => {
    const sels = ["[role='option']", ".select__option", "[id*='-option-']"];
    let els = [];
    for (const s of sels) { els = Array.from(document.querySelectorAll(s)); if (els.length) break; }
    return els.map(e => ({id: e.id, role: e.getAttribute('role'), cls: e.className.slice(0,40), texto: e.innerText.trim().slice(0,40)}));
}""")
print(f"Opções visíveis ({len(opcoes)}):")
for o in opcoes[:10]:
    print(f"  {o}")

# Clica a primeira opção que casa "Bra"
clicado = page.evaluate(r"""(alvo) => {
    const els = Array.from(document.querySelectorAll("[role='option'], .select__option"));
    for (const e of els) {
        if (e.innerText.trim().toLowerCase().includes(alvo.toLowerCase())) { e.click(); return e.innerText.trim(); }
    }
    return null;
}""", "Bra")
time.sleep(1)
print(f"Opção clicada: {clicado!r}")

# Verifica valor selecionado
valor = page.evaluate(r"""() => {
    const sv = document.querySelector(".select__single-value");
    return sv ? sv.innerText.trim() : (document.querySelector('#country') ? document.querySelector('#country').value : '?');
}""")
print(f"Valor selecionado no combobox: {valor!r}")

page.screenshot(path=str(LOGS / "gh_combobox_teste.png"))
print("Screenshot: logs/gh_combobox_teste.png")
time.sleep(5)
ctx.close(); pw.stop()
