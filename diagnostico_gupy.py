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

print("1. Abrindo LinkedIn...")
page.goto(LI_URL, wait_until="domcontentloaded", timeout=30000)
time.sleep(4)

# Extrai URL Gupy do href do botão
gupy_url = None
for sel in ["a[aria-label*='Candidatar']", "a.jobs-apply-button"]:
    btn = page.query_selector(sel)
    if btn:
        href = btn.get_attribute("href") or ""
        params = parse_qs(urlparse(href).query)
        url = params.get("url", [None])[0]
        if url:
            gupy_url = unquote(url)
            print(f"2. URL Gupy: {gupy_url}")
            break

if not gupy_url:
    print("URL Gupy não encontrada!")
    ctx.close(); pw.stop(); sys.exit(1)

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

# Extrai estrutura completa dos inputs da página atual
print("\n=== INPUTS VISÍVEIS ===")
inputs_info = page.evaluate("""() => {
    const result = [];
    document.querySelectorAll('input, select, textarea, button[type]').forEach(el => {
        if (el.offsetParent === null && el.type !== 'radio' && el.type !== 'checkbox') return;
        const id = el.id || '';
        const name = el.name || '';
        const type = el.type || el.tagName;
        const value = el.value || '';
        const checked = el.checked || false;
        const visible = el.offsetParent !== null || el.type === 'radio' || el.type === 'checkbox';

        // Label
        let label = '';
        if (id) {
            const lbl = document.querySelector('label[for="' + id + '"]');
            if (lbl) label = lbl.innerText.trim().slice(0, 80);
        }

        // Texto próximo (para radios sem label[for])
        let nearby = '';
        if (!label && (type === 'radio' || type === 'checkbox')) {
            let p = el.parentElement;
            for (let i = 0; i < 8 && p; i++, p = p.parentElement) {
                const prev = p.previousElementSibling;
                if (prev && prev.innerText) {
                    nearby = prev.innerText.trim().slice(0, 80);
                    break;
                }
            }
        }

        result.push({type, id: id.slice(0,30), name: name.slice(0,30), label, nearby, value: value.slice(0,20), checked, visible});
    });
    return result;
}""")

for inp in inputs_info:
    if not inp['visible']: continue
    lbl = inp['label'] or inp['nearby'] or ''
    print(f"  [{inp['type']:8}] name={inp['name']:20} id={inp['id']:20} checked={inp['checked']} label='{lbl[:60]}'")

# Salva HTML completo
html = page.content()
(LOGS/"gupy_perguntas.html").write_text(html, encoding="utf-8")
page.screenshot(path=str(LOGS/"gupy_perguntas.png"), full_page=True)
print(f"\nlogs/gupy_perguntas.html e .png salvos ({len(html)} chars)")
print(f"URL final: {page.url}")

time.sleep(8)
ctx.close(); pw.stop()
