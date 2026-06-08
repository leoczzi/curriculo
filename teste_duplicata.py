"""
Testa a prevenção de candidaturas duplicadas (rastreamento.ja_aplicou_semelhante).
Usa um banco temporário para não tocar o real.
"""
import sys, io, sqlite3, tempfile, os
from pathlib import Path
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
BASE_DIR = Path(__file__).parent
sys.path.insert(0, str(BASE_DIR))

from src import rastreamento

# Redireciona o DB para um arquivo temporário
tmp = Path(tempfile.gettempdir()) / "teste_aplicadas.db"
if tmp.exists():
    tmp.unlink()
rastreamento.DB_PATH = tmp
rastreamento._conn = None

# Já enviei uma candidatura
rastreamento.registrar("111", "Senior Data Scientist", "Nubank", "enviada")
# E uma que foi apenas pulada (não conta como duplicata)
rastreamento.registrar("222", "Data Engineer", "iFood", "pulada")

casos = [
    # (titulo, empresa, deve_detectar_duplicata?)
    ("Senior Data Scientist", "Nubank", True),          # idêntica (outro id)
    ("Sr. Data Scientist", "Nubank", True),             # variação de título
    ("Senior Data Scientist - Remote", "Nubank", True), # sufixo extra
    ("Senior Data Scientist", "Stone", False),          # empresa diferente
    ("Machine Learning Engineer", "Nubank", False),     # função diferente, mesma empresa
    ("Data Engineer", "iFood", False),                  # só foi 'pulada', não conta
    ("Junior Data Scientist", "Nubank", False),         # NÍVEL diferente (júnior) - não é dup
    ("Pleno Data Scientist", "Nubank", False),          # NÍVEL diferente (pleno) - não é dup
]

falhas = 0
for titulo, empresa, esperado in casos:
    dup = rastreamento.ja_aplicou_semelhante(titulo, empresa)
    detectou = dup is not None
    ok = (detectou == esperado)
    if not ok:
        falhas += 1
    info = (f"-> bate com '{dup['titulo']}' @ {dup['empresa']} "
            f"(tit {dup['score_titulo']}%, emp {dup['score_empresa']}%)") if dup else "-> nenhuma"
    print(f"[{'OK ' if ok else 'FALHA'}] '{titulo}' @ {empresa} | duplicata={detectou} (esperado {esperado}) {info}")

rastreamento.fechar()
if tmp.exists():
    tmp.unlink()

print("\n" + "=" * 60)
print("[OK] TODOS OS CASOS PASSARAM" if falhas == 0 else f"[FALHA] {falhas} caso(s)")
sys.exit(1 if falhas else 0)
