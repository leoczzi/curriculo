"""
Navega pelo fluxo Gupy completo e extrai a estrutura HTML das perguntas
para ajustar os seletores do handler.
"""
import sys, time, json
from pathlib import Path
from urllib.parse import urlparse, parse_qs, unquote
BASE_DIR = Path(__file__).parent
sys.path.insert(0, str(BASE_DIR))
from playwright.sync_api import sync_playwright
from src.gupy import _fechar_popups, _clicar_candidatar_gupy, _fazer_login_gupy, SEL_BTN_CONTINUAR

SESSION_DIR = BASE_DIR / "session"
LOGS = BASE_DIR / "logs"
LI_URL = "https://www.linkedin.com/jobs/view/4411814911/"

pw = sync_playwright().start()
ctx = pw.chromium.launch_persistent_context(
    user_data_dir=str(SESSION_DIR), headless=False,
    viewport={"width":1280,"height":900}, locale="pt-BR",
    args=["--disable-blink-features=AutomationControlled"],
)
page = ctx.new_page()

# URL Gupy conhecida (extraída do LinkedIn em execuções anteriores)
gupy_url = "https://atentoti.gupy.io/jobs/11253574?jobBoardSource=linkedin"
print(f"2. URL Gupy (direta): {gupy_url}")

print("3. Abrindo Gupy...")
perfil = {}
try:
    import yaml
    perfil = yaml.safe_load(open("config/perfil.yaml", encoding="utf-8")) or {}
except: pass

page.goto(gupy_url, wait_until="domcontentloaded", timeout=30000)
time.sleep(3)
_fechar_popups(page)

# Login se necessário
if "signin" in page.url or "login" in page.url:
    print("4. Login necessário - tentando SSO LinkedIn...")
    _fazer_login_gupy(page, perfil, {})
    time.sleep(3)
    page.goto(gupy_url, wait_until="domcontentloaded", timeout=30000)
    time.sleep(3)
    _fechar_popups(page)

# Clica Candidatar-se
print("5. Clicando Candidatar-se...")
_clicar_candidatar_gupy(page)
time.sleep(3)

# Navega pelos passos até chegar nas perguntas da empresa
print("6. Navegando pelos passos...")
for passo in range(20):
    _fechar_popups(page)
    url_atual = page.url
    titulo = page.evaluate("() => { const h = document.querySelector('h1,h2,h3'); return h ? h.innerText.trim() : ''; }")
    print(f"   Passo {passo+1}: {url_atual[-70:]} | '{titulo[:60]}'")

    # Login detectado — usa LinkedIn SSO
    if "signin" in url_atual or "login" in url_atual:
        print("   -> Login detectado! Tentando LinkedIn SSO...")
        # Clica no botão LinkedIn
        btn_li = page.query_selector("#linkedinSignInButton, button:has-text('LinkedIn'), a:has-text('LinkedIn')")
        if btn_li and btn_li.is_visible():
            btn_li.click()
            time.sleep(3)
            # Clica "Entrar" na página OAuth do LinkedIn
            for _ in range(8):
                if "linkedin.com" in page.url:
                    for sel_li in ["button[type='submit']", "button:has-text('Entrar')", "button:has-text('Sign in')"]:
                        btn_e = page.query_selector(sel_li)
                        if btn_e and btn_e.is_visible():
                            print(f"   -> OAuth LinkedIn: clicando '{btn_e.inner_text().strip()[:20]}'")
                            btn_e.click()
                            time.sleep(2)
                            break
                    break
                time.sleep(0.5)
            # Aguarda voltar ao Gupy
            for _ in range(20):
                time.sleep(0.5)
                if "gupy.io" in page.url and "signin" not in page.url:
                    print(f"   -> Logado! URL: {page.url[-60:]}")
                    break
            _fechar_popups(page)
            # Volta à vaga e clica Candidatar-se
            page.goto(gupy_url, wait_until="domcontentloaded", timeout=30000)
            time.sleep(3)
            _fechar_popups(page)
            _clicar_candidatar_gupy(page)
            time.sleep(3)
            continue

    # Se chegou nas perguntas da empresa, extrai estrutura
    if any(k in titulo.lower() for k in ("pergunta", "question", "eliminat", "empresa")):
        print("\n=== PÁGINA DE PERGUNTAS ENCONTRADA ===")
        break

    # Tenta avançar (exclui botões de login para não clicar "Acessar conta")
    clicou = False
    SELS_NAV = [s for s in SEL_BTN_CONTINUAR if "submit" not in s.lower()]
    SELS_NAV.append("button[type='submit']")  # submit por último
    for sel in SELS_NAV:
        try:
            btn = page.query_selector(sel)
            if btn and btn.is_visible() and btn.is_enabled():
                txt = btn.inner_text().strip()[:30]
                # Não clica botões de login/signup
                if any(k in txt.lower() for k in ("acessar conta", "criar conta", "entrar com", "sign in", "google")):
                    continue
                print(f"   -> Clicando: '{txt}'")
                btn.click()
                time.sleep(2.5)
                clicou = True
                break
        except Exception as e:
            pass
    if not clicou:
        print("   -> Nenhum botão de navegação encontrado.")
        break

# Clica "Responder agora" para revelar o formulário de perguntas (carrega via AJAX)
print("\n7. Procurando 'Responder agora'...")
btn_resp = page.query_selector("button:has-text('Responder agora'), button:has-text('Answer now')")
if btn_resp and btn_resp.is_visible():
    print("   -> Clicando 'Responder agora' e aguardando AJAX...")
    btn_resp.click()
    time.sleep(5)
    _fechar_popups(page)
else:
    print("   -> 'Responder agora' não encontrado (talvez já no formulário).")

print(f"URL atual: {page.url}")
print(f"Título: {page.evaluate('() => { const h=document.querySelector(\"h1,h2,h3\"); return h?h.innerText.trim():\"\"; }')}")

# Espera ate aparecer algum input radio (até 10s)
for _ in range(20):
    n = page.evaluate("() => document.querySelectorAll(\"input[type='radio'],input[type='text'],textarea\").length")
    if n > 0:
        break
    time.sleep(0.5)

# Extrai estrutura completa AGRUPANDO radios por name + perguntas
print("\n=== ESTRUTURA DO FORMULÁRIO DE PERGUNTAS ===")
estrutura = page.evaluate("""() => {
    const out = {radios: {}, texts: [], selects: [], botoes: []};

    // Radio groups
    document.querySelectorAll("input[type='radio']").forEach(r => {
        const name = r.name || r.id || '?';
        if (!out.radios[name]) out.radios[name] = {opcoes: [], pergunta: ''};
        let opt = '';
        if (r.id) { const l = document.querySelector("label[for='"+r.id+"']"); if (l) opt = l.innerText.trim(); }
        if (!opt) { const l = r.closest('label'); if (l) opt = l.innerText.trim(); }
        if (!opt && r.parentElement) opt = r.parentElement.innerText.trim();
        out.radios[name].opcoes.push({id: r.id, value: r.value, checked: r.checked, texto: opt.slice(0,40)});
    });
    // Pergunta de cada grupo de radio
    Object.entries(out.radios).forEach(([name, g]) => {
        const first = document.getElementById(g.opcoes[0]?.id) || document.querySelector("input[name='"+name+"']");
        if (!first) return;
        let p = first.parentElement;
        for (let i=0; i<15 && p; i++, p=p.parentElement) {
            let sib = p.previousElementSibling;
            while (sib) {
                const t = sib.innerText ? sib.innerText.trim() : '';
                if (t.length > 8 && !sib.querySelector('input,button')) { g.pergunta = t.slice(0,150); return; }
                sib = sib.previousElementSibling;
            }
        }
    });

    // Text inputs / textareas
    document.querySelectorAll("input[type='text'],input[type='number'],textarea").forEach(inp => {
        if (!inp.offsetParent) return;
        let label = '';
        if (inp.id) { const l = document.querySelector("label[for='"+inp.id+"']"); if (l) label = l.innerText.trim(); }
        if (!label) {
            let p = inp.parentElement;
            for (let i=0; i<8 && p; i++, p=p.parentElement) {
                const prev = p.previousElementSibling;
                if (prev && prev.innerText && prev.innerText.trim().length > 8 && !prev.querySelector('input')) { label = prev.innerText.trim(); break; }
            }
        }
        out.texts.push({type: inp.type||'textarea', id: inp.id, name: inp.name, label: label.slice(0,100), placeholder: inp.placeholder});
    });

    // Selects
    document.querySelectorAll("select").forEach(s => {
        if (!s.offsetParent) return;
        let label = '';
        if (s.id) { const l = document.querySelector("label[for='"+s.id+"']"); if (l) label = l.innerText.trim(); }
        out.selects.push({id: s.id, name: s.name, label: label.slice(0,100), opcoes: Array.from(s.options).map(o=>o.text.trim()).slice(0,8)});
    });

    // Botões
    document.querySelectorAll("button").forEach(b => {
        if (!b.offsetParent) return;
        const t = b.innerText ? b.innerText.trim() : '';
        if (t) out.botoes.push(t.slice(0,30));
    });

    return out;
}""")

print(f"\n--- RADIO GROUPS ({len(estrutura['radios'])}) ---")
for name, g in estrutura["radios"].items():
    print(f"\n  PERGUNTA: {g['pergunta']!r}")
    print(f"  name={name}")
    for op in g["opcoes"]:
        print(f"    [{'X' if op['checked'] else ' '}] {op['texto']!r} (id={op['id']}, value={op['value']})")

print(f"\n--- TEXT/TEXTAREA ({len(estrutura['texts'])}) ---")
for t in estrutura["texts"]:
    print(f"  [{t['type']}] label={t['label']!r} placeholder={t['placeholder']!r} id={t['id']}")

print(f"\n--- SELECTS ({len(estrutura['selects'])}) ---")
for s in estrutura["selects"]:
    print(f"  label={s['label']!r} opcoes={s['opcoes']}")

print(f"\n--- BOTÕES ---")
print(f"  {estrutura['botoes']}")

# Salva HTML do container do formulário (não a página inteira)
frag = page.evaluate("""() => {
    // tenta achar o container das perguntas
    const sels = ['form', 'main', '[class*="question"]', '[class*="application"]', '[class*="step"]'];
    for (const s of sels) {
        const el = document.querySelector(s);
        if (el && el.querySelector('input,textarea,select')) return el.outerHTML;
    }
    return document.body.innerHTML;
}""")
(LOGS/"gupy_form.html").write_text(frag, encoding="utf-8")
page.screenshot(path=str(LOGS/"gupy_form.png"), full_page=True)
print(f"\nlogs/gupy_form.html ({len(frag)} chars) e gupy_form.png salvos")
print(f"URL final: {page.url}")

# ── TESTE DE PREENCHIMENTO REAL ────────────────────────────────────────────
# Mock do resp_mod: responde com base em palavras-chave da pergunta
print("\n=== TESTE: chamando _preencher_passo com respostas fixas ===")
class _MockResp:
    def resolver(self, pergunta, opcoes=None, tipo="texto"):
        p = pergunta.lower()
        if "experi" in p or "machine learning" in p or "modelagem" in p:
            return "SIM"
        if "ingl" in p or "english" in p:
            return "Sim"
        if "salar" in p or "pretens" in p:
            return "A combinar"
        print(f"   [mock] pergunta sem regra: {pergunta[:70]!r} opcoes={opcoes}")
        return None

from src.gupy import _preencher_passo
_preencher_passo(page, perfil, {"comportamento": {}}, _MockResp())
time.sleep(2)

# Verifica o que ficou marcado/preenchido
estado = page.evaluate("""() => {
    const radios = [];
    document.querySelectorAll("input[type='radio']").forEach(r => {
        if (r.checked) {
            const lbl = r.closest('label');
            radios.push((lbl ? lbl.innerText.trim() : r.value));
        }
    });
    const texts = [];
    document.querySelectorAll("input, textarea").forEach(i => {
        const t = (i.getAttribute('type')||'text').toLowerCase();
        if (['radio','checkbox','file','submit','button','hidden'].includes(t)) return;
        if (i.value && i.value.trim()) texts.push(i.value.trim());
    });
    return {radios, texts};
}""")
print(f"   Radios marcados: {estado['radios']}")
print(f"   Textos preenchidos: {estado['texts']}")
page.screenshot(path=str(LOGS/"gupy_preenchido.png"), full_page=True)
print("   Screenshot: logs/gupy_preenchido.png")

time.sleep(10)
ctx.close(); pw.stop()
