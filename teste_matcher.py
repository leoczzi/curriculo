"""
Testa o matcher inteligente:
  1) canonicalizar() — forma canônica language-neutral
  2) buscar_resposta() com a base real (8 casos: tipo + gate de compatibilidade)
"""
import sys, io, yaml
from pathlib import Path
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
BASE_DIR = Path(__file__).parent
sys.path.insert(0, str(BASE_DIR))

from src import matcher
from src.matcher import canonicalizar

# ── 1) Testes unitários de canonicalizar() ────────────────────────────────────
print("=== canonicalizar() ===\n")

canon_casos = [
    # (descrição, entrada EN, entrada PT equivalente ou None, canônico esperado)
    ("anos + python (PT)",
     "Quantos anos de experiência com Python?",
     None, "anos python"),
    ("anos + python (EN) — mesmo canônico que PT",
     "How many years of experience with Python?",
     None, "anos python"),
    ("autorização brasil (PT)",
     "Você tem autorização para trabalhar no Brasil?",
     None, "autorizacao brasil trabalhar"),
    ("autorização brasil (EN) — mesmo canônico que PT",
     "Are you authorized to work in Brazil?",
     None, "autorizacao brasil trabalhar"),
    ("nível inglês (PT)",
     "Qual seu nível de inglês?",
     None, "ingles nivel"),
    ("nível inglês (EN) — mesmo canônico que PT",
     "What is your English proficiency level?",
     None, "ingles nivel"),
    ("localização atual (EN)",
     "What is your current location?",
     None, "atual localizacao"),
    ("todos tokens são stopwords → string vazia",
     "How do you have the",
     None, ""),
    ("idempotência: canônico de canônico == canônico",
     "anos python",
     None, "anos python"),
    ("deduplicação: token repetido após SINONIMOS",
     "years of experience and more experience",
     None, "anos"),
    ("empresa atual (EN/PT cross-lang)",
     "What is the name of your current company?",
     None, "atual empresa nome"),
]

falhas_canon = 0
for desc, entrada, _, esperado in canon_casos:
    resultado = canonicalizar(entrada)
    ok = resultado == esperado
    if not ok:
        falhas_canon += 1
    print(f"[{'OK ' if ok else 'FALHA'}] {desc}")
    if not ok:
        print(f"        entrada   : {entrada!r}")
        print(f"        resultado : {resultado!r}")
        print(f"        esperado  : {esperado!r}")
    else:
        print(f"        '{entrada[:55]}' → '{resultado}'")
    print()

# Verifica que EN e PT idênticos semanticamente produzem o mesmo canônico
pares_bilinguais = [
    ("anos python",
     "Quantos anos de experiência com Python?",
     "How many years of experience with Python?"),  # experiencia é stopword: ambos → "anos python"
    ("autorização brasil",
     "Você tem autorização para trabalhar no Brasil?",
     "Are you authorized to work in Brazil?"),
    ("nível inglês",
     "Qual seu nível de inglês?",
     "What is your English proficiency level?"),
]
print("--- Verificação bilíngue (EN == PT) ---\n")
for desc, pt, en in pares_bilinguais:
    c_pt = canonicalizar(pt)
    c_en = canonicalizar(en)
    ok = c_pt == c_en
    if not ok:
        falhas_canon += 1
    print(f"[{'OK ' if ok else 'FALHA'}] {desc}")
    print(f"        PT: {c_pt!r}")
    print(f"        EN: {c_en!r}")
    print()

print("=" * 60)
print(f"canonicalizar(): {'[OK] TODOS PASSARAM' if falhas_canon == 0 else f'[FALHA] {falhas_canon} caso(s)'}\n")

# ── 2) Testes de buscar_resposta() com a base real ────────────────────────────
print("\n=== buscar_resposta() — base real ===\n")

base = yaml.safe_load(open(BASE_DIR / "config" / "respostas.yaml", encoding="utf-8")) or {}
print(f"Base carregada: {len(base)} perguntas/respostas\n")

THR = 80

casos = [
    ("PT numérico - python",
     "Quantos anos de experiência com Python?", None, "numerico", True, "7"),
    ("EN numérico - sql (cross-idioma via núcleo)",
     "How many years of experience do you have with SQL?", None, "numerico", True, "6"),
    ("SIM/NÃO não deve receber número (seu exemplo do '8')",
     "Are you comfortable working with Python?", None, "booleano", False, None),
    ("SIM/NÃO numérico reverso - não usar 'Sim' em pergunta de anos",
     "How many years of experience with AWS?", None, "numerico", False, None),
    ("booleano PT - disponibilidade mudança",
     "Você tem disponibilidade para mudança de cidade?", None, "booleano", True, "Não"),
    ("escolha com opções sim/não",
     "Você concorda com os termos?", ["Sim", "Não"], "booleano", True, "Sim"),
    ("escolha com opções de nível",
     "Qual seu nível de inglês?", ["Básico", "Avançado", "Fluente"], "escolha", True, "Avançado"),
    ("booleano EN - autorização",
     "Are you authorized to work in Brazil?", None, "booleano", True, "Sim"),
]

falhas_base = 0
for desc, pergunta, opcoes, tipo_exp, deve, esperado_resp in casos:
    tipo_calc = matcher.tipo_esperado(pergunta, opcoes)
    res = matcher.buscar_resposta(pergunta, base, opcoes=opcoes, threshold=THR)
    resp = res["resposta"] if res else None

    ok_tipo = (tipo_calc == tipo_exp)
    ok_resp = (deve and resp == esperado_resp) or (not deve and resp is None)
    status = "OK " if (ok_tipo and ok_resp) else "FALHA"
    if not (ok_tipo and ok_resp):
        falhas_base += 1

    print(f"[{status}] {desc}")
    print(f"        pergunta : {pergunta}")
    print(f"        tipo     : calc={tipo_calc} | esperado={tipo_exp}")
    if res:
        print(f"        match    : '{res['chave']}' score={res['score']} -> '{resp}'")
        for ch, rp, tr, sc in res.get("rejeitados", []):
            print(f"          x descartado (tipo {tr}): '{ch}'={rp} (score {sc})")
    else:
        print(f"        match    : NENHUM compatível -> perguntaria ao usuário")
    print(f"        resultado: obtido={resp!r} | esperado={esperado_resp!r}\n")

print("=" * 60)
falhas_total = falhas_canon + falhas_base
if falhas_total == 0:
    print("[OK] TODOS OS CASOS PASSARAM")
else:
    print(f"[FALHA] {falhas_total} caso(s) falharam (canon={falhas_canon}, base={falhas_base})")
    sys.exit(1)
