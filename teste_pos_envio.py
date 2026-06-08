"""Teste OFFLINE do pós-envio: detecção de 'já candidatado' e clique de confirmação."""
import sys, io
from pathlib import Path
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
BASE_DIR = Path(__file__).parent
sys.path.insert(0, str(BASE_DIR))

from playwright.sync_api import sync_playwright
from src import candidatura as c

pw = sync_playwright().start()
browser = pw.chromium.launch(headless=True)
page = browser.new_page()
falhas = 0

# --- 1) _ja_candidatado ---
page.set_content("<main><h1>Vaga X</h1><a aria-label='Usar a candidatura simplificada'>Candidatura simplificada</a></main>")
r = c._ja_candidatado(page)
ok = (r == False)
falhas += 0 if ok else 1
print(f"[{'OK ' if ok else 'FALHA'}] botão 'Candidatura simplificada' NÃO é 'já candidatado' -> {r}")

page.set_content("<main><h1>Vaga X</h1><div>Candidatura enviada há 2 dias</div></main>")
r = c._ja_candidatado(page)
ok = (r == True)
falhas += 0 if ok else 1
print(f"[{'OK ' if ok else 'FALHA'}] 'Candidatura enviada' detectada -> {r}")

page.set_content("<main><h1>Job X</h1><div>You have applied 3 days ago</div></main>")
r = c._ja_candidatado(page)
ok = (r == True)
falhas += 0 if ok else 1
print(f"[{'OK ' if ok else 'FALHA'}] EN 'You have applied' detectada -> {r}")

# --- 2) _clicar_botao_confirmacao ---
page.set_content("""<div>
  <button onclick="this.dataset.c=1" aria-label="Salvar vaga">Salvar</button>
  <button onclick="this.dataset.c=1" id="done">Concluído</button>
</div>""")
clicado = c._clicar_botao_confirmacao(page, ("sim","yes","concluido","done","ok"))
ok = (clicado == "concluido")
falhas += 0 if ok else 1
print(f"[{'OK ' if ok else 'FALHA'}] clica 'Concluído' (ignora 'Salvar') -> {clicado!r}")

page.set_content("""<div>
  <button>Não</button>
  <button id="s">Sim</button>
</div>""")
clicado = c._clicar_botao_confirmacao(page, ("sim","yes","concluido","done","ok"))
ok = (clicado == "sim")
falhas += 0 if ok else 1
print(f"[{'OK ' if ok else 'FALHA'}] clica 'Sim' -> {clicado!r}")

page.set_content("<div><button>Salvar</button><button>Cancelar</button></div>")
clicado = c._clicar_botao_confirmacao(page, ("sim","yes","concluido","done","ok"))
ok = (clicado is None)
falhas += 0 if ok else 1
print(f"[{'OK ' if ok else 'FALHA'}] nenhum botão de confirmação -> {clicado!r}")

browser.close(); pw.stop()
print("\n" + "="*55)
print("[OK] TODOS OS CASOS PASSARAM" if falhas==0 else f"[FALHA] {falhas} caso(s)")
sys.exit(1 if falhas else 0)
