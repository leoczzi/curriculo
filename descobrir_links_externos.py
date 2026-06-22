"""
Abre cada vaga em data/redirecionados.yaml, clica no botão de candidatura
e captura o URL externo para onde redireciona. Atualiza o YAML com o resultado.
"""
import sys, time, yaml
from pathlib import Path

BASE_DIR = Path(__file__).parent
sys.path.insert(0, str(BASE_DIR))

from playwright.sync_api import sync_playwright

SESSION_DIR = BASE_DIR / "session"
REDIR_PATH  = BASE_DIR / "data" / "redirecionados.yaml"

SEL_BTN = (
    "a[aria-label*='andidatura simplificada'], "
    "button[aria-label*='andidatura simplificada'], "
    "a[aria-label*='asy Apply'], "
    "button[aria-label*='asy Apply'], "
    "button.jobs-apply-button"
)

entradas = yaml.safe_load(REDIR_PATH.read_text(encoding="utf-8")) or []
pendentes = [e for e in entradas if e.get("url_externa", "").startswith("(")]
print(f"{len(pendentes)} vagas pendentes de URL externa\n")

pw = sync_playwright().start()
ctx = pw.chromium.launch_persistent_context(
    user_data_dir=str(SESSION_DIR),
    headless=False,
    viewport={"width": 1280, "height": 900},
    locale="pt-BR",
    args=["--disable-blink-features=AutomationControlled"],
)
ctx.add_init_script("Object.defineProperty(navigator, 'webdriver', {get: () => undefined})")
page = ctx.new_page()

# Verifica login
page.goto("https://www.linkedin.com/feed", wait_until="domcontentloaded", timeout=20000)
time.sleep(2)
if "login" in page.url or "authwall" in page.url:
    print("Sessão expirada. Faça login manualmente e tente novamente.")
    ctx.close(); pw.stop(); sys.exit(1)

atualizados = 0
for entrada in entradas:
    if not entrada.get("url_externa", "").startswith("("):
        continue  # já tem URL externa

    url_li = entrada["url_linkedin"]
    titulo = entrada["titulo"][:55]
    print(f"Abrindo: {titulo}...")

    try:
        page.goto(url_li, wait_until="domcontentloaded", timeout=20000)
        time.sleep(3)

        btn = page.query_selector(SEL_BTN)
        if not btn:
            print("  > Botao nao encontrado (vaga pode ter expirado)")
            entrada["url_externa"] = "(botao nao encontrado - vaga pode ter expirado)"
            atualizados += 1
            continue

        url_antes = page.url
        btn.click()
        time.sleep(4)  # aguarda redirect ou modal
        url_depois = page.url

        # Se a URL mudou e saiu do LinkedIn, é redirect externo
        if "linkedin.com" not in url_depois and url_depois != url_antes:
            url_ext = url_depois
        else:
            # Pode ter aberto modal nativo ou não mudado — tenta ver se modal apareceu
            modal = page.query_selector("div.jobs-easy-apply-modal, div[role='dialog']")
            if modal:
                url_ext = "(Easy Apply nativo - modal abriu normalmente)"
                # Fecha o modal
                fechar = page.query_selector("button[aria-label='Fechar'], button[aria-label='Dismiss']")
                if fechar:
                    fechar.click()
                    time.sleep(1)
            else:
                # Verifica se abriu em nova aba
                pages = ctx.pages
                if len(pages) > 1:
                    nova = [p for p in pages if p != page][-1]
                    url_ext = nova.url
                    nova.close()
                else:
                    url_ext = f"(nao redirecionou - url atual: {url_depois[:80]})"

        entrada["url_externa"] = url_ext
        atualizados += 1
        print(f"  > {url_ext[:90]}")
        time.sleep(2)

    except Exception as e:
        err = str(e)[:80].replace('\n', ' ')
        print(f"  > Erro: {err}")
        entrada["url_externa"] = f"(erro: {err[:60]})"
        atualizados += 1

# Salva resultado
with open(REDIR_PATH, "w", encoding="utf-8") as f:
    yaml.dump(entradas, f, allow_unicode=True, default_flow_style=False, sort_keys=False)

print(f"\n{atualizados} entradas atualizadas em {REDIR_PATH.name}")
ctx.close()
pw.stop()
