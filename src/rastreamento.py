import re
import sqlite3
import logging
import threading
from datetime import date, datetime
from pathlib import Path

from rapidfuzz import fuzz
from .utils import normalizar_texto

# Níveis de senioridade — títulos com níveis diferentes NÃO são a mesma vaga.
NIVEIS = {
    "junior": ("junior", "jr", "trainee", "estagiario", "estagio", "intern"),
    "pleno": ("pleno", "mid", "intermediate", "intermediario"),
    "senior": ("senior", "sr", "especialista", "specialist", "staff", "principal", "lead"),
}


def _nivel(titulo_norm: str) -> str | None:
    for nivel, palavras in NIVEIS.items():
        if any(re.search(rf"\b{p}\b", titulo_norm) for p in palavras):
            return nivel
    return None

BASE_DIR = Path(__file__).parent.parent
DB_PATH = BASE_DIR / "data" / "aplicadas.db"

logger = logging.getLogger("bot_curriculo")

# Status que contam como "candidatura realmente enviada" (para evitar duplicatas)
STATUS_ENVIADOS = ("enviada", "ja_candidatado")

_conn: sqlite3.Connection | None = None
_db_lock = threading.Lock()   # protege acesso ao SQLite em modo multi-thread


def _get_conn() -> sqlite3.Connection:
    global _conn
    if _conn is None:
        DB_PATH.parent.mkdir(exist_ok=True)
        _conn = sqlite3.connect(str(DB_PATH), check_same_thread=False)
        _criar_tabela(_conn)
    return _conn


def _criar_tabela(conn: sqlite3.Connection) -> None:
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS candidaturas (
            job_id      TEXT PRIMARY KEY,
            titulo      TEXT,
            empresa     TEXT,
            status      TEXT,
            data        TEXT,
            timestamp   TEXT DEFAULT (datetime('now','localtime'))
        )
        """
    )
    conn.commit()


def ja_aplicou(job_id: str) -> bool:
    with _db_lock:
        conn = _get_conn()
        row = conn.execute(
            "SELECT 1 FROM candidaturas WHERE job_id = ?", (job_id,)
        ).fetchone()
        return row is not None


def _dias_desde(data_str: str) -> float | None:
    """Quantos dias desde a data registrada (YYYY-MM-DD). None se inválida."""
    if not data_str:
        return None
    try:
        d = datetime.strptime(data_str[:10], "%Y-%m-%d").date()
        return (date.today() - d).days
    except Exception:
        return None


def ja_aplicou_semelhante(
    titulo: str, empresa: str, limiar_titulo: int = 88, limiar_empresa: int = 90,
    meses_reaplicar: float = 0,
) -> dict | None:
    """
    Verifica se já houve candidatura ENVIADA para a mesma empresa com um título
    muito semelhante (mesma função reposta com outro job_id, possivelmente em
    OUTRO site/ATS). Evita candidatar duas vezes à mesma vaga.

    meses_reaplicar > 0: candidaturas mais antigas que esse número de meses são
    IGNORADAS — ou seja, a vaga é tratada como nova e pode ser reaplicada.

    Retorna o registro encontrado (dict) ou None.
    """
    if not titulo or not empresa:
        return None
    emp_n = normalizar_texto(empresa)
    tit_n = normalizar_texto(titulo)
    limite_dias = meses_reaplicar * 30 if meses_reaplicar and meses_reaplicar > 0 else None
    placeholders = ",".join("?" for _ in STATUS_ENVIADOS)
    with _db_lock:
        conn = _get_conn()
        rows = conn.execute(
            f"SELECT job_id, titulo, empresa, status, data FROM candidaturas "
            f"WHERE status IN ({placeholders})",
            STATUS_ENVIADOS,
        ).fetchall()

    nivel_novo = _nivel(tit_n)
    for jid, t, e, st, d in rows:
        # Janela de reaplicação: candidatura antiga não conta como duplicata
        if limite_dias is not None:
            dias = _dias_desde(d)
            if dias is not None and dias > limite_dias:
                continue
        # empresa precisa ser (quase) a mesma.
        # token_set_ratio reconhece subconjuntos ("Atento" ⊂ "Atento TI" = 100),
        # comum quando o mesmo empregador aparece com nome diferente entre sites.
        e_n = normalizar_texto(e)
        score_emp = max(
            fuzz.token_sort_ratio(e_n, emp_n),
            fuzz.token_set_ratio(e_n, emp_n),
        )
        if score_emp < limiar_empresa:
            continue
        # níveis de senioridade diferentes => vagas distintas (não é duplicata)
        nivel_base = _nivel(normalizar_texto(t))
        if nivel_novo and nivel_base and nivel_novo != nivel_base:
            continue
        # título precisa ser muito parecido — token_set_ratio ignora palavras
        # extras (ex.: "Senior Data Scientist - Remote" ~ "Senior Data Scientist")
        score_tit = fuzz.token_set_ratio(normalizar_texto(t), tit_n)
        if score_tit >= limiar_titulo:
            return {
                "job_id": jid, "titulo": t, "empresa": e, "status": st,
                "data": d, "score_titulo": score_tit, "score_empresa": score_emp,
                "dias_atras": _dias_desde(d),
            }
    return None


def registrar(job_id: str, titulo: str, empresa: str, status: str) -> None:
    with _db_lock:
        conn = _get_conn()
        conn.execute(
            """
            INSERT OR REPLACE INTO candidaturas (job_id, titulo, empresa, status, data)
            VALUES (?, ?, ?, ?, ?)
            """,
            (job_id, titulo, empresa, status, str(date.today())),
        )
        conn.commit()
    logger.info(f"Registrado: [{status}] {titulo} @ {empresa} (id={job_id})")


def candidaturas_hoje() -> int:
    with _db_lock:
        conn = _get_conn()
        row = conn.execute(
            "SELECT COUNT(*) FROM candidaturas WHERE data = ? AND status = 'enviada'",
            (str(date.today()),),
        ).fetchone()
        return row[0] if row else 0


def listar(limite: int = 20) -> list[dict]:
    with _db_lock:
        conn = _get_conn()
        rows = conn.execute(
            "SELECT job_id, titulo, empresa, status, data FROM candidaturas ORDER BY timestamp DESC LIMIT ?",
            (limite,),
        ).fetchall()
    return [
        {"job_id": r[0], "titulo": r[1], "empresa": r[2], "status": r[3], "data": r[4]}
        for r in rows
    ]


def remover(job_id: str) -> bool:
    """Remove um job_id do banco para permitir nova tentativa."""
    with _db_lock:
        conn = _get_conn()
        n = conn.execute("DELETE FROM candidaturas WHERE job_id = ?", (job_id,)).rowcount
        conn.commit()
    return n > 0


def fechar() -> None:
    global _conn
    if _conn:
        _conn.close()
        _conn = None
