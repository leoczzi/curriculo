"""
Teste OFFLINE (sem LinkedIn, sem sessão) do tratamento de <select> e combobox.
Valida: extração de opções, detecção de placeholder, auto-seleção de opção única,
e aplicação da resposta. Monkeypatcha respostas.resolver para capturar as opções.
"""
import sys
from pathlib import Path
BASE_DIR = Path(__file__).parent
sys.path.insert(0, str(BASE_DIR))

from playwright.sync_api import sync_playwright
from src import respostas, candidatura

HTML = """
<html><body>
<div class="jobs-easy-apply-modal">
  <div class="fb-dash-form-element">
    <label for="q1">Qual seu nível de inglês?</label>
    <select id="q1" class="fb-dash-form-element__select-dropdown">
      <option value="Selecionar opção">Selecionar opção</option>
      <option value="basico">Básico</option>
      <option value="avancado">Avançado</option>
      <option value="fluente">Fluente</option>
    </select>
  </div>
  <div class="fb-dash-form-element">
    <label for="q2">E-mail</label>
    <select id="q2" class="fb-dash-form-element__select-dropdown">
      <option value="Selecionar opção">Selecionar opção</option>
      <option value="leoczzi@yahoo.com">leoczzi@yahoo.com</option>
    </select>
  </div>
</div>
</body></html>
"""

# Captura o que é enviado ao resolver e responde "Avançado" para a 1ª pergunta
chamadas = []
def fake_resolver(pergunta, opcoes=None, tipo="texto"):
    chamadas.append({"pergunta": pergunta, "opcoes": opcoes, "tipo": tipo})
    if "ingl" in pergunta.lower():
        return "Avançado"
    return None
respostas.resolver = fake_resolver

config = {"comportamento": {"digitar_devagar": False, "atraso_min": 0, "atraso_max": 0}}

pw = sync_playwright().start()
browser = pw.chromium.launch(headless=True)
page = browser.new_page()
page.set_content(HTML)

candidatura._preencher_passo_atual(page, config)

# Verificações
print("\n=== CHAMADAS AO RESOLVER ===")
for c in chamadas:
    print(f"  pergunta='{c['pergunta']}' tipo={c['tipo']} opcoes={c['opcoes']}")

v1 = page.query_selector("#q1").input_value()
v2 = page.query_selector("#q2").input_value()
print(f"\n#q1 (inglês) selecionado = '{v1}'  (esperado: 'avancado')")
print(f"#q2 (e-mail, única opção) = '{v2}'  (esperado: 'leoczzi@yahoo.com')")

ok = True
# A pergunta de inglês deve ter recebido opções SEM placeholder
ingl = next((c for c in chamadas if "ingl" in c["pergunta"].lower()), None)
assert ingl, "resolver não foi chamado para a pergunta de inglês"
assert ingl["opcoes"] == ["Básico", "Avançado", "Fluente"], f"opções erradas: {ingl['opcoes']}"
assert "Selecionar opção" not in (ingl["opcoes"] or []), "placeholder vazou nas opções!"
assert v1 == "avancado", f"select de inglês não aplicado: {v1}"
# O e-mail (1 opção) deve ter sido auto-selecionado SEM chamar o resolver
assert not any("mail" in c["pergunta"].lower() for c in chamadas), "e-mail não deveria perguntar (auto)"
assert v2 == "leoczzi@yahoo.com", f"e-mail não auto-selecionado: {v2}"

print("\n[OK] TODOS OS CHECKS PASSARAM")
browser.close(); pw.stop()
