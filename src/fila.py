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
import hashlib
from pathlib import Path
from datetime import date
from urllib.parse import urlparse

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
              url_externa: str | None = None, fonte: str | None = None) -> bool:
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
        if fonte:
            entry["fonte"] = fonte
        fila.append(entry)
        _gravar(fila)
    logger.info(f"Fila: '{vaga['titulo']}' adicionada ({motivo})")
    return True


def adicionar_aprovada(vaga: dict, motivo: str,
                       url_externa: str | None = None, fonte: str | None = None) -> bool:
    """Adiciona vaga diretamente como 'aprovado' (Fila de Execução). Retorna False se já existe."""
    with _lock:
        fila = _ler()
        if any(str(e["job_id"]) == str(vaga["job_id"]) for e in fila):
            return False
        entry = {
            "job_id":          str(vaga["job_id"]),
            "titulo":          vaga["titulo"],
            "empresa":         vaga["empresa"],
            "url":             vaga.get("url", f"https://www.linkedin.com/jobs/view/{vaga['job_id']}/"),
            "status":          "aprovado",
            "data_adicionado": str(date.today()),
            "motivo":          motivo,
        }
        if url_externa:
            entry["url_externa"] = url_externa
        if fonte:
            entry["fonte"] = fonte
        fila.append(entry)
        _gravar(fila)
    logger.info(f"Fila (execução): '{vaga['titulo']}' adicionada ({motivo})")
    return True


def listar(status: str | None = None, dominios: list | None = None) -> list:
    with _lock:
        fila = _ler()
    items = [e for e in fila if e["status"] == status] if status else fila
    if dominios:
        def _match(item):
            fonte = (item.get("fonte") or item.get("url_externa") or "").lower()
            return any(d.lower() in fonte for d in dominios)
        items = [e for e in items if _match(e)]
    return items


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


# Domínios suportados para automação e seus rótulos
_FORMATOS_SUPORTADOS = {
    "greenhouse.io": "Greenhouse",
    "grnh.se":       "Greenhouse",
    "gupy.io":       "Gupy",
}

# Domínios reconhecidos mas ainda sem automação (aceita na fila, avisa usuário)
_FORMATOS_CONHECIDOS = {
    "lever.co":           "Lever",
    "workday.com":        "Workday",
    "smartrecruiters.com":"SmartRecruiters",
    "icims.com":          "iCIMS",
    "inhire.io":          "Inhire",
    "bamboohr.com":       "BambooHR",
    "recruitee.com":      "Recruitee",
    "breezy.hr":          "Breezy HR",
    "kenoby.com":         "Kenoby",
    "abler.com.br":       "Abler",
}


def detectar_formato(url: str) -> dict:
    """
    Verifica se a URL é de um ATS suportado.
    Retorna dict com:
      formato: nome legível ("Greenhouse", "Gupy", …)
      suportado: True se há automação implementada
      empresa: nome extraído da URL (melhor esforço)
    Lança ValueError se o formato não for reconhecido.
    """
    try:
        parsed = urlparse(url if url.startswith("http") else "https://" + url)
        netloc = parsed.netloc.lower()
    except Exception:
        raise ValueError("URL inválida.")

    for dominio, nome in _FORMATOS_SUPORTADOS.items():
        if dominio in netloc:
            empresa = _extrair_empresa(netloc, parsed.path, dominio)
            return {"formato": nome, "suportado": True, "empresa": empresa}

    for dominio, nome in _FORMATOS_CONHECIDOS.items():
        if dominio in netloc:
            empresa = _extrair_empresa(netloc, parsed.path, dominio)
            return {"formato": nome, "suportado": False, "empresa": empresa}

    raise ValueError(
        f"Formato não reconhecido. Suportados: "
        f"{', '.join(sorted(set(_FORMATOS_SUPORTADOS.values())))}."
    )


def _extrair_empresa(netloc: str, path: str, dominio: str) -> str:
    """Extrai nome da empresa da URL com melhor esforço."""
    # Gupy: atentoti.gupy.io → "Atentoti"
    sub = netloc.replace(dominio, "").strip(".")
    if sub and sub not in ("job-boards", "boards", "boards.eu", "www"):
        return sub.replace("-", " ").title()
    # Greenhouse: /arc4/jobs/... → "Arc4"
    partes = [p for p in path.split("/") if p and p not in ("jobs", "job", "apply")]
    if partes:
        return partes[0].replace("-", " ").title()
    return ""


def adicionar_url_manual(url: str) -> dict:
    """
    Adiciona uma URL manualmente à fila com roteamento automático:
      - Domínio suportado (Gupy, Greenhouse) → Fila de Execução (aprovado), topo
      - Domínio reconhecido mas sem automação → Fila de Aprovação (pendente), topo
      - Formato desconhecido → lança ValueError
    Verifica duplicatas na fila e no banco de candidaturas enviadas.
    Retorna dict com formato, fila destino e flags de duplicata/já enviado.
    """
    info = detectar_formato(url)  # lança ValueError se não reconhecido

    # job_id derivado do hash da URL
    job_id = "manual_" + hashlib.md5(url.encode()).hexdigest()[:10]

    # 1. Verifica se já foi enviado currículo (banco SQLite)
    try:
        from . import rastreamento
        if rastreamento.ja_aplicou(job_id):
            return {**info, "job_id": job_id, "ja_enviado": True, "duplicata": False}
    except Exception:
        pass

    with _lock:
        fila = _ler()

        # 2. Verifica duplicata na fila
        existente = next((e for e in fila if e.get("job_id") == job_id), None)
        if existente:
            return {**info, "job_id": job_id, "duplicata": True,
                    "fila_destino": "execucao" if existente["status"] == "aprovado" else "aprovacao",
                    "ja_enviado": False}

        empresa = info.get("empresa") or info["formato"]

        # 3. Roteamento: suportado → Execução; reconhecido → Aprovação
        if info["suportado"]:
            status = "aprovado"
            fila_destino = "execucao"
            motivo = "adicionado manualmente"
        else:
            status = "pendente"
            fila_destino = "aprovacao"
            motivo = f"formato {info['formato']} sem automação — revisão manual"

        entry = {
            "job_id":          job_id,
            "titulo":          f"[Manual] {empresa}",
            "empresa":         empresa,
            "url":             url,
            "url_externa":     url,
            "status":          status,
            "data_adicionado": str(date.today()),
            "motivo":          motivo,
            "fonte":           info["formato"],
        }
        fila.insert(0, entry)   # topo da lista
        _gravar(fila)

    destino_label = "Fila de Execução" if fila_destino == "execucao" else "Fila de Aprovação"
    logger.info(f"Fila (manual): '{empresa}' → {destino_label} ({info['formato']})")
    return {**info, "job_id": job_id, "duplicata": False, "ja_enviado": False,
            "fila_destino": fila_destino}


def contagem() -> dict:
    with _lock:
        fila = _ler()
    return {
        "pendente": sum(1 for e in fila if e["status"] == "pendente"),
        "aprovado": sum(1 for e in fila if e["status"] == "aprovado"),
        "total":    len(fila),
    }
