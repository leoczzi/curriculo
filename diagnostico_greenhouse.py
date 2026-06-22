"""
Navega LinkedIn -> Greenhouse e extrai a estrutura do formulário de candidatura
para ajustar os seletores do handler (src/greenhouse.py).

Uso: python diagnostico_greenhouse.py [URL_LINKEDIN]
"""
import sys, time, json
from pathlib import Path
from urllib.parse import urlparse, parse_qs, unquote

BASE_DIR = Path(__file__).parent
sys.path.insert(0, str(BASE_DIR))
from playwright.sync_api import sync_playwright

SESSION_DIR = BASE_DIR / "session"
LOGS = BASE_DIR / "logs"
LOGS.mkdir(exist_ok=True)

LI_URL = sys.argv[1] if len(sys.argv) > 1 else "https://www.linkedin.com/jobs/view/4415598742/"

ATS_DOMAINS = ("greenhouse.io", "grnh.se")


def extrair_url_external(href: str):
    if not href:
        return None
    if "linkedin.com" not in href:
        return href if href.startswith("http") else None
    try:
        params = parse_qs(urlparse(href).query)
        url = params.get("url", [None])[0]
        if url:
            url = unquote(url)
            if "linkedin.com" not in url:
                return url
    except Exception:
        pass
    return None


pw = sync_playwright().start()
ctx = pw.chromium.launch_persistent_context(
    user_data_dir=str(SESSION_DIR), headless=False,
    viewport={"width": 1280, "height": 900}, locale="pt-BR",
    args=["--disable-blink-features=AutomationControlled"],
)
page = ctx.new_page()

print("1. Abrindo LinkedIn...")
page.goto(LI_URL, wait_until="domcontentloaded", timeout=30000)
time.sleep(4)

# ── Extrai URL Greenhouse ──────────────────────────────────────────────────
gh_url = None
SELS_APPLY = (
    "a.jobs-apply-button", "button.jobs-apply-button",
    "a[aria-label*='Candidatar']", "a[aria-label*='Apply']",
    ".jobs-apply-button--top-card a",
)

# Estratégia 1: href do botão de candidatura
for sel in SELS_APPLY:
    btn = page.query_selector(sel)
    if btn:
        href = btn.get_attribute("href") or ""
        u = extrair_url_external(href)
        if u and any(d in u for d in ATS_DOMAINS):
            gh_url = u
            print(f"2. URL Greenhouse (href botão): {gh_url}")
            break

# Estratégia 2: qualquer safety redirect com greenhouse
if not gh_url:
    for a in page.query_selector_all("a[href*='safety/go'], a[href*='greenhouse']"):
        u = extrair_url_external(a.get_attribute("href") or "")
        if u and any(d in u for d in ATS_DOMAINS):
            gh_url = u
            print(f"2. URL Greenhouse (safety redirect): {gh_url}")
            break

# Estratégia 3: clica e detecta nova aba
if not gh_url:
    print("2. href não encontrado — clicando botão e aguardando nova aba/redirect...")
    for sel in SELS_APPLY:
        btn = page.query_selector(sel)
        if btn and btn.is_visible():
            url_antes = page.url
            try:
                btn.click()
            except Exception:
                pass
            time.sleep(4)
            tabs = [p for p in ctx.pages if p.url and "linkedin.com" not in p.url and p.url != "about:blank"]
            if tabs:
                page = tabs[-1]
                gh_url = page.url
                print(f"   Nova aba: {gh_url}")
            elif "linkedin.com" not in page.url:
                gh_url = page.url
                print(f"   Redirect mesma aba: {gh_url}")
            break

if not gh_url:
    print("URL Greenhouse não encontrada! Passe a URL do Greenhouse direto como argumento.")
    print(f"   (ou inspecione logs/li_page.png)")
    page.screenshot(path=str(LOGS / "li_page.png"))
    ctx.close(); pw.stop(); sys.exit(1)

# ── Abre o Greenhouse ───────────────────────────────────────────────────────
print("3. Abrindo formulário Greenhouse...")
if page.url != gh_url:
    page.goto(gh_url, wait_until="domcontentloaded", timeout=30000)
time.sleep(4)

# Alguns Greenhouse têm botão "Apply" / "Apply for this job" antes do form
for sel in ("a:has-text('Apply for this job')", "button:has-text('Apply')",
            "a:has-text('Apply')", "#apply_button", "a[href*='#app']"):
    b = page.query_selector(sel)
    if b and b.is_visible():
        try:
            print(f"   Clicando '{b.inner_text().strip()[:30]}' para revelar o form...")
            b.click()
            time.sleep(3)
        except Exception:
            pass
        break

print(f"URL atual: {page.url}")
print(f"Título: {page.evaluate('() => document.title')}")

# ── Extrai estrutura completa do formulário ─────────────────────────────────
print("\n=== ESTRUTURA DO FORMULÁRIO GREENHOUSE ===")
estrutura = page.evaluate(r"""() => {
    const out = {inputs: [], textareas: [], selects: [], files: [], radios: {}, botoes: [], framework: ''};

    // Detecta versão (clássica vs novo job-boards React)
    out.framework = document.querySelector("#application_form, #main_fields") ? 'classico'
                  : (document.querySelector("[class*='application']") ? 'novo/react' : 'desconhecido');

    const labelOf = (el) => {
        if (el.id) {
            const l = document.querySelector("label[for='" + CSS.escape(el.id) + "']");
            if (l) return l.innerText.trim();
        }
        // sobe procurando label/aria
        let p = el.parentElement;
        for (let i=0; i<6 && p; i++, p=p.parentElement) {
            const l = p.querySelector('label');
            if (l && l.innerText.trim()) return l.innerText.trim();
        }
        return el.getAttribute('aria-label') || el.getAttribute('placeholder') || '';
    };

    document.querySelectorAll("input").forEach(i => {
        const t = (i.getAttribute('type') || 'text').toLowerCase();
        if (t === 'hidden') return;
        if (!i.offsetParent && t !== 'file') return;
        const info = {type: t, id: i.id, name: i.name, required: i.required || i.getAttribute('aria-required')==='true',
                      label: labelOf(i).slice(0,90), placeholder: i.placeholder || '',
                      role: i.getAttribute('role') || '', autocomplete: i.getAttribute('aria-autocomplete') || ''};
        if (t === 'file') out.files.push(info);
        else if (t === 'radio') {
            const n = i.name || '?';
            if (!out.radios[n]) out.radios[n] = {pergunta: labelOf(i).slice(0,120), opcoes: []};
            const lbl = i.closest('label');
            out.radios[n].opcoes.push({value: i.value, texto: (lbl?lbl.innerText.trim():'').slice(0,40)});
        }
        else out.inputs.push(info);
    });

    document.querySelectorAll("textarea").forEach(t => {
        if (!t.offsetParent) return;
        out.textareas.push({id: t.id, name: t.name, label: labelOf(t).slice(0,90), required: t.required});
    });

    document.querySelectorAll("select").forEach(s => {
        if (!s.offsetParent) return;
        out.selects.push({id: s.id, name: s.name, label: labelOf(s).slice(0,90),
                          required: s.required || s.getAttribute('aria-required')==='true',
                          opcoes: Array.from(s.options).map(o=>o.text.trim()).slice(0,12)});
    });

    document.querySelectorAll("button, [role='button'], input[type='submit']").forEach(b => {
        if (!b.offsetParent) return;
        const t = (b.innerText || b.value || '').trim();
        if (t) out.botoes.push(t.slice(0,40));
    });

    return out;
}""")

print(f"\nFramework detectado: {estrutura['framework']}")

print(f"\n--- INPUTS DE TEXTO ({len(estrutura['inputs'])}) ---")
for i in estrutura["inputs"]:
    req = " *" if i["required"] else ""
    extra = f" role={i['role']}" if i["role"] else ""
    print(f"  [{i['type']}]{req} label={i['label']!r} id={i['id']!r} name={i['name']!r} ph={i['placeholder']!r}{extra}")

print(f"\n--- TEXTAREAS ({len(estrutura['textareas'])}) ---")
for t in estrutura["textareas"]:
    req = " *" if t["required"] else ""
    print(f"  {req} label={t['label']!r} id={t['id']!r} name={t['name']!r}")

print(f"\n--- SELECTS ({len(estrutura['selects'])}) ---")
for s in estrutura["selects"]:
    req = " *" if s["required"] else ""
    print(f"  {req} label={s['label']!r} id={s['id']!r} name={s['name']!r}")
    print(f"      opcoes={s['opcoes']}")

print(f"\n--- RADIO GROUPS ({len(estrutura['radios'])}) ---")
for name, g in estrutura["radios"].items():
    print(f"  PERGUNTA: {g['pergunta']!r} (name={name})")
    for o in g["opcoes"]:
        print(f"    - {o['texto']!r} (value={o['value']})")

print(f"\n--- FILE INPUTS ({len(estrutura['files'])}) ---")
for f in estrutura["files"]:
    print(f"  label={f['label']!r} id={f['id']!r} name={f['name']!r}")

print(f"\n--- BOTÕES ---")
print(f"  {estrutura['botoes']}")

# Salva HTML do form + screenshot
frag = page.evaluate(r"""() => {
    const sels = ['#application_form','form','[class*="application"]','main'];
    for (const s of sels) { const el = document.querySelector(s);
        if (el && el.querySelector('input,select,textarea')) return el.outerHTML; }
    return document.body.innerHTML;
}""")
(LOGS / "greenhouse_form.html").write_text(frag, encoding="utf-8")
page.screenshot(path=str(LOGS / "greenhouse_form.png"), full_page=True)
(LOGS / "greenhouse_estrutura.json").write_text(json.dumps(estrutura, ensure_ascii=False, indent=2), encoding="utf-8")
print(f"\nSalvos: logs/greenhouse_form.html ({len(frag)} chars), greenhouse_form.png, greenhouse_estrutura.json")
print(f"URL final: {page.url}")

time.sleep(8)
ctx.close(); pw.stop()
