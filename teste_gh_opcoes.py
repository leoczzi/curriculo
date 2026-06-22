"""Sonda quantas opções cada combobox react-select do Greenhouse mostra ao focar."""
import sys, time
from pathlib import Path
BASE_DIR = Path(__file__).parent
sys.path.insert(0, str(BASE_DIR))
from playwright.sync_api import sync_playwright

GH_URL = "https://job-boards.greenhouse.io/arc4/jobs/5997374004"
SESSION_DIR = BASE_DIR / "session"

pw = sync_playwright().start()
ctx = pw.chromium.launch_persistent_context(
    user_data_dir=str(SESSION_DIR), headless=False,
    viewport={"width": 1280, "height": 900}, locale="pt-BR",
    args=["--disable-blink-features=AutomationControlled"],
)
page = ctx.new_page()
page.goto(GH_URL, wait_until="domcontentloaded", timeout=30000)
time.sleep(4)

# lista comboboxes (id + label)
combos = page.evaluate(r"""() => {
    const out=[];
    document.querySelectorAll("input[role='combobox']").forEach(el=>{
        if(!el.id) return;
        const lblId=el.getAttribute('aria-labelledby');
        let lbl='';
        if(lblId){const l=document.getElementById(lblId.split(' ')[0]);if(l)lbl=l.innerText.trim();}
        out.push({id:el.id, label:lbl.slice(0,45)});
    });
    return out;
}""")
print(f"{len(combos)} comboboxes encontrados\n")

for cb in combos:
    el = page.query_selector(f"#{cb['id']}")
    if not el:
        continue
    try:
        el.scroll_into_view_if_needed()
        el.click()
        time.sleep(0.7)
        opts = page.evaluate("() => Array.from(document.querySelectorAll('.select__option')).map(e=>e.innerText.trim())")
        amostra = opts[:8]
        print(f"[{cb['id']}] {cb['label']!r}")
        print(f"   ao FOCAR: {len(opts)} opcoes | amostra={amostra}")
        # tenta digitar 1 letra pra ver se é typeahead
        el.type("a", delay=60)
        time.sleep(0.7)
        opts2 = page.evaluate("() => Array.from(document.querySelectorAll('.select__option')).map(e=>e.innerText.trim())")
        print(f"   apos 'a': {len(opts2)} opcoes | amostra={opts2[:6]}")
        try: page.keyboard.press("Escape")
        except: pass
        time.sleep(0.2)
    except Exception as e:
        print(f"[{cb['id']}] erro: {e}")
    print()

ctx.close(); pw.stop()
