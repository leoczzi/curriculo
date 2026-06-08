"""
Migra config/respostas.yaml: converte chaves do formato normalizado (legado)
para o formato canônico language-neutral (canonicalizar() de src/matcher.py).

Uso:
  python migrar_base.py              # migra e salva in-place
  python migrar_base.py --dry-run    # só mostra o diff, não salva
  python migrar_base.py --backup     # faz backup .yaml.bak antes de sobrescrever
"""
import sys, io, yaml, shutil, argparse
from pathlib import Path
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

BASE_DIR = Path(__file__).parent
sys.path.insert(0, str(BASE_DIR))

from src.matcher import canonicalizar
from src.utils import normalizar_texto

RESPOSTAS_PATH = BASE_DIR / "config" / "respostas.yaml"


def migrar(dry_run: bool = False, backup: bool = False) -> None:
    base_original: dict = yaml.safe_load(RESPOSTAS_PATH.read_text(encoding="utf-8")) or {}
    print(f"Carregadas {len(base_original)} entradas de {RESPOSTAS_PATH}\n")

    nova_base: dict[str, str] = {}
    inalteradas = 0
    convertidas = 0
    colisoes_ok = 0
    colisoes_conflito = 0

    # Ordem determinística para dry-run reproducível
    for chave_original in sorted(base_original.keys()):
        valor = str(base_original[chave_original])
        canonical = canonicalizar(chave_original)
        if not canonical:
            # fallback: canonical vazio → mantém normalizado
            canonical = normalizar_texto(chave_original)
            print(f"  AVISO: canonical vazio para '{chave_original}' → fallback: '{canonical}'")

        if canonical == chave_original:
            inalteradas += 1
        else:
            convertidas += 1

        if canonical in nova_base:
            existing = nova_base[canonical]
            if valor == existing:
                colisoes_ok += 1
                print(f"  [COLISÃO OK]       '{chave_original}'\n"
                      f"                  → '{canonical}' (valor '{valor}' repetido — consolidado)")
            else:
                colisoes_conflito += 1
                print(f"  [COLISÃO CONFLITO] '{chave_original}'\n"
                      f"                  → '{canonical}'\n"
                      f"                     valor novo='{valor}' vs existente='{existing}'\n"
                      f"                     MANTENDO O EXISTENTE — revise manualmente.")
        else:
            nova_base[canonical] = valor

    print(f"\n{'='*65}")
    print(f"Resumo:")
    print(f"  Entradas originais : {len(base_original)}")
    print(f"  Entradas migradas  : {len(nova_base)}")
    print(f"  Inalteradas        : {inalteradas}  (chave já era canônica)")
    print(f"  Convertidas        : {convertidas}")
    print(f"  Colisões OK        : {colisoes_ok}  (valores iguais — consolidadas)")
    print(f"  Colisões conflito  : {colisoes_conflito}  (revisar manualmente!)")

    print(f"\n{'='*65}")
    print("Diff completo (original → canônico):\n")
    for chave_original in sorted(base_original.keys()):
        c = canonicalizar(chave_original) or normalizar_texto(chave_original)
        marcador = "=" if c == chave_original else "→"
        print(f"  {chave_original!r:55s}  {marcador}  {c!r}")

    if dry_run:
        print(f"\n[DRY-RUN] Nenhuma alteração feita.")
        return

    if backup:
        bak = RESPOSTAS_PATH.with_suffix(".yaml.bak")
        shutil.copy2(RESPOSTAS_PATH, bak)
        print(f"\nBackup salvo em: {bak}")

    with open(RESPOSTAS_PATH, "w", encoding="utf-8") as f:
        yaml.dump(nova_base, f, allow_unicode=True, default_flow_style=False, sort_keys=True)
    print(f"\nMigração concluída. {RESPOSTAS_PATH.name} atualizado ({len(nova_base)} entradas).")

    if colisoes_conflito:
        print(f"\nATENÇÃO: {colisoes_conflito} colisão(ões) com valores diferentes foram resolvidas "
              f"mantendo o primeiro valor. Revise o arquivo manualmente.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Migra respostas.yaml para chaves canônicas.")
    parser.add_argument("--dry-run", action="store_true",
                        help="Mostra o diff sem salvar.")
    parser.add_argument("--backup", action="store_true",
                        help="Faz backup .yaml.bak antes de sobrescrever.")
    args = parser.parse_args()
    migrar(dry_run=args.dry_run, backup=args.backup)
