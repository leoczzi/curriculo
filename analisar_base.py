"""
Analisa a base de respostas (config/respostas.yaml):
  1) Perguntas muito parecidas (candidatas a duplicata) — similaridade >= threshold;
  2) Inconsistências de tipo (ex.: pergunta parece numérica mas a resposta é Sim/Não);
  3) Resumo por tipo esperado e por tipo de resposta.

Uso:
  python analisar_base.py            (threshold de duplicata = 85)
  python analisar_base.py 90         (threshold custom)
"""
import sys, io, yaml
from pathlib import Path
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")
BASE_DIR = Path(__file__).parent
sys.path.insert(0, str(BASE_DIR))

from rapidfuzz import fuzz
from rich.console import Console
from rich.table import Table
from src import matcher

console = Console()

DUP_THRESHOLD = int(sys.argv[1]) if len(sys.argv) > 1 else 85

base = yaml.safe_load(open(BASE_DIR / "config" / "respostas.yaml", encoding="utf-8")) or {}
itens = list(base.items())
console.print(f"\n[bold]Base:[/bold] {len(itens)} perguntas/respostas | threshold duplicata = {DUP_THRESHOLD}\n")


def score(a: str, b: str) -> int:
    pa, pb = matcher._preparar(a), matcher._preparar(b)
    sf = fuzz.token_sort_ratio(pa, pb)
    sc = fuzz.token_set_ratio(matcher._nucleo(pa), matcher._nucleo(pb))
    return max(sf, int(sc * 0.95))


# 1) Perguntas parecidas
pares = []
for i in range(len(itens)):
    for j in range(i + 1, len(itens)):
        s = score(itens[i][0], itens[j][0])
        if s >= DUP_THRESHOLD:
            pares.append((s, itens[i], itens[j]))
pares.sort(reverse=True, key=lambda x: x[0])

t1 = Table(title=f"1) Perguntas muito parecidas (>= {DUP_THRESHOLD}%)")
t1.add_column("Sim%", justify="right", style="bold")
t1.add_column("Pergunta A"); t1.add_column("Resp A", style="cyan")
t1.add_column("Pergunta B"); t1.add_column("Resp B", style="cyan")
t1.add_column("Resp iguais?", justify="center")
for s, (ka, va), (kb, vb) in pares:
    iguais = "sim" if matcher.normalizar_texto(str(va)) == matcher.normalizar_texto(str(vb)) else "[red]NÃO[/red]"
    t1.add_row(str(s), ka, str(va), kb, str(vb), iguais)
console.print(t1 if pares else "[dim]1) Nenhum par acima do threshold.[/dim]")
console.print()

# 2) Inconsistências de tipo (pergunta x resposta)
t2 = Table(title="2) Inconsistências de tipo (pergunta espera X, resposta é Y)")
t2.add_column("Pergunta"); t2.add_column("Resposta", style="cyan")
t2.add_column("Espera", justify="center"); t2.add_column("Resp tipo", justify="center")
suspeitas = 0
for k, v in itens:
    esperado = matcher.tipo_esperado(k)
    tr = matcher.tipo_resposta(v)
    conflito = (
        (esperado == "numerico" and tr == "booleano")
        or (esperado == "booleano" and tr == "numerico")
    )
    if conflito:
        suspeitas += 1
        t2.add_row(k, str(v), f"[yellow]{esperado}[/yellow]", f"[red]{tr}[/red]")
console.print(t2 if suspeitas else "[dim]2) Nenhuma inconsistência de tipo encontrada.[/dim]")
console.print()

# 3) Resumo
from collections import Counter
c_esp = Counter(matcher.tipo_esperado(k) for k, _ in itens)
c_resp = Counter(matcher.tipo_resposta(v) for _, v in itens)
t3 = Table(title="3) Resumo")
t3.add_column("Categoria"); t3.add_column("Contagem", justify="right")
for tipo, n in sorted(c_esp.items()):
    t3.add_row(f"pergunta espera: {tipo}", str(n))
for tipo, n in sorted(c_resp.items()):
    t3.add_row(f"resposta é: {tipo}", str(n))
console.print(t3)

console.print(f"\n[bold]Total:[/bold] {len(pares)} par(es) parecido(s), {suspeitas} inconsistência(s) de tipo.")
console.print("[dim]Dica: pares com respostas iguais podem ser unificados; com respostas diferentes, revise.[/dim]")
