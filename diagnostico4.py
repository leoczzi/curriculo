"""Encontra o elemento exato do botão 'Candidatura simplificada' via JS."""
import sys, time, json
from pathlib import Path
BASE_DIR = Path(__file__).parent
sys.path.insert(0, str(BASE_DIR))
from playwright.sync_api import sync_playwright

SESSION_DIR = BASE_DIR / "session"
JOB_URL = "https://www.linkedin.com/jobs/view/4420152289/"

pw = sync_playwright().start()
ctx = pw.chromium.launch_persistent_context(
    user_data_dir=str(SESSION_DIR), headless=False,
    viewport={"width": 1366, "height": 900}, locale="pt-BR",
    args=["--disable-blink-features=AutomationControlled"],
)
page = ctx.new_page()
page.goto(JOB_URL, wait_until="domcontentloaded", timeout=30000)
time.sleep(6)

# Encontra todos os elementos cujo texto contém "Candidatura simplificada"
info = page.evaluate("""() => {
    const alvo = 'Candidatura simplificada';
    const out = [];
    const all = document.querySelectorAll('*');
    for (const el of all) {
        // texto direto (sem descer demais)
        const own = Array.from(el.childNodes)
            .filter(n => n.nodeType === 3)
            .map(n => n.textContent).join('').trim();
        const al = el.getAttribute && el.getAttribute('aria-label') || '';
        if (own.includes(alvo) || al.includes(alvo)) {
            out.push({
                tag: el.tagName,
                role: el.getAttribute('role') || '',
                aria: al.slice(0, 70),
                cls: (el.className && el.className.toString ? el.className.toString() : '').slice(0,70),
                id: el.id || '',
                ownText: own.slice(0, 40),
                clickableParent: (() => {
                    let p = el;
                    for (let i=0;i<4 && p;i++){
                        if (p.tagName==='BUTTON'||p.tagName==='A'||p.getAttribute('role')==='button')
                            return p.tagName + '#' + (p.id||'') + '.' + (p.className&&p.className.toString?p.className.toString().slice(0,50):'') + ' aria=' + (p.getAttribute('aria-label')||'').slice(0,40);
                        p = p.parentElement;
                    }
                    return 'nenhum';
                })()
            });
        }
    }
    return out;
}""")

print("=== ELEMENTOS COM 'Candidatura simplificada' ===")
for e in info:
    print(json.dumps(e, ensure_ascii=False, indent=2))

# Testa get_by_role
print("\n=== get_by_role('button', name='Candidatura simplificada') ===")
try:
    loc = page.get_by_role("button", name="Candidatura simplificada")
    print(f"  count: {loc.count()}")
except Exception as ex:
    print(f"  ERRO: {ex}")

print("\n=== get_by_text('Candidatura simplificada') ===")
try:
    loc = page.get_by_text("Candidatura simplificada", exact=False)
    print(f"  count: {loc.count()}")
except Exception as ex:
    print(f"  ERRO: {ex}")

time.sleep(2)
ctx.close(); pw.stop()
print(">>> Concluído.")
