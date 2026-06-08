"""
Fila de aprovação de vagas.

Vagas fora dos termos de busca (ex.: "Physics Tutor", "FBS Analyst") são adicionadas
aqui com status 'pendente'. O usuário aprova ou rejeita pela UI.
Aprovadas são processadas pelo bot no início da próxima execução.

Statuses:
  pendente  → aguardando decisão do usuário
  aprovado  → usuário disse SIM, aguardando processamento
  rejeitado → usuário disse NÃO, removido permanentemente
"""
import yaml
import threading
import logging
from pathlib import Path
from datetime import date

BASE_DIR  = Path(__file__).parent.parent
FILA_PATH = BASE_DIR / "data" / "fila_aprovacao.yaml"

_lock  = threading.Lock()
logger = logging.getLogger("bot_curriculo")


def _ler() -> list:
    if not FILA_PATH.exists():
        return []
    return yaml.safe_load(FILA_PATH.read_text(encoding="utf-8")) or []


def _gravar(fila: list) -> None:
    FILA_PATH.parent.mkdir(exist_ok=True)
    with open(FILA_PATH, "w", encoding="utf-8") as f:
        yaml.dump(fila, f, allow_unicode=True, default_flow_style=False, sort_keys=False)


def adicionar(vaga: dict, motivo: str = "fora dos termos de busca",
              url_externa: str | None = None) -> bool:
    """Adiciona vaga à fila como 'pendente'. Retorna False se já existe."""
    with _lock:
        fila = _ler()
        if any(str(e["job_id"]) == str(vaga["job_id"]) for e in fila):
            return False
        entry = {
            "job_id":          str(vaga["job_id"]),
            "titulo":          vaga["titulo"],
            "empresa":         vaga["empresa"],
            "url":             vaga.get("url", f"https://www.linkedin.com/jobs/view/{vaga['job_id']}/"),
            "status":          "pendente",
            "data_adicionado": str(date.today()),
            "motivo":          motivo,
        }
        if url_externa:
            entry["url_externa"] = url_externa
        fila.append(entry)
        _gravar(fila)
    logger.info(f"Fila: '{vaga['titulo']}' adicionada ({motivo})")
    return True


def listar(status: str | None = None) -> list:
    with _lock:
        fila = _ler()
    return [e for e in fila if e["status"] == status] if status else fila


def aprovar(job_id: str) -> bool:
    with _lock:
        fila = _ler()
        for e in fila:
            if str(e["job_id"]) == str(job_id) and e["status"] == "pendente":
                e["status"] = "aprovado"
                _gravar(fila)
                return True
    return False


def rejeitar(job_id: str) -> bool:
    """Remove da fila permanentemente."""
    with _lock:
        fila = _ler()
        nova = [e for e in fila if str(e["job_id"]) != str(job_id)]
        if len(nova) < len(fila):
            _gravar(nova)
            return True
    return False


def marcar_processado(job_id: str) -> None:
    """Remove da fila após candidatura bem-sucedida."""
    with _lock:
        fila = _ler()
        nova = [e for e in fila if str(e["job_id"]) != str(job_id)]
        _gravar(nova)


def aprovar_todas() -> int:
    with _lock:
        fila = _ler()
        count = sum(1 for e in fila if e["status"] == "pendente")
        for e in fila:
            if e["status"] == "pendente":
                e["status"] = "aprovado"
        _gravar(fila)
    return count


def rejeitar_todas() -> int:
    with _lock:
        fila = _ler()
        pendentes = [e for e in fila if e["status"] == "pendente"]
        nova = [e for e in fila if e["status"] != "pendente"]
        _gravar(nova)
    return len(pendentes)


def contagem() -> dict:
    with _lock:
        fila = _ler()
    return {
        "pendente": sum(1 for e in fila if e["status"] == "pendente"),
        "aprovado": sum(1 for e in fila if e["status"] == "aprovado"),
        "total":    len(fila),
    }
