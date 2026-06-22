import yaml
import logging
import threading
from pathlib import Path
from rapidfuzz import process, fuzz


class PularVaga(BaseException):
    """Sinaliza que o usuário quer pular a VAGA inteira (não só a pergunta).
    Herda de BaseException para não ser capturada pelos blocos
    'except Exception' espalhados em candidatura.py.

    marcar_como_candidatado=True → registra 'ja_candidatado' no banco,
    bloqueando a vaga permanentemente (não aparece em execuções futuras).
    """
    def __init__(self, marcar_como_candidatado: bool = False):
        self.marcar_como_candidatado = marcar_como_candidatado

from .utils import normalizar_texto, WEB_MODE, write_web_msg, read_web_response, intervencao_iniciada, intervencao_finalizada
from . import matcher

_write_lock = threading.Lock()   # serializa escritas em _respostas e no YAML

BASE_DIR = Path(__file__).parent.parent
RESPOSTAS_PATH = BASE_DIR / "config" / "respostas.yaml"
PERFIL_PATH = BASE_DIR / "config" / "perfil.yaml"
CONFIG_PATH = BASE_DIR / "config" / "config.yaml"

logger = logging.getLogger("bot_curriculo")

_respostas: dict = {}
_perfil: dict = {}
_threshold: int | None = None


def _carregar():
    global _respostas, _perfil, _threshold
    if RESPOSTAS_PATH.exists():
        with open(RESPOSTAS_PATH, encoding="utf-8") as f:
            _respostas = yaml.safe_load(f) or {}
    if PERFIL_PATH.exists():
        with open(PERFIL_PATH, encoding="utf-8") as f:
            _perfil = yaml.safe_load(f) or {}
    # Pretensão salarial vem do perfil (aba Perfil) — injeta na chave canônica
    # "salario" para que TODOS os handlers (Gupy/Greenhouse/Easy Apply) a usem
    # via o caminho normal do resolver (Layer 1, O(1)). O perfil é a fonte da
    # verdade: sobrescreve qualquer valor que esteja em respostas.yaml.
    salario = str(_perfil.get("pretensao_salarial", "") or "").strip()
    if salario:
        _respostas["salario"] = salario
    # threshold de similaridade (config.yaml > matching > threshold)
    _threshold = matcher.DEFAULT_THRESHOLD
    if CONFIG_PATH.exists():
        try:
            with open(CONFIG_PATH, encoding="utf-8") as f:
                cfg = yaml.safe_load(f) or {}
            _threshold = int(cfg.get("matching", {}).get("threshold", matcher.DEFAULT_THRESHOLD))
        except Exception:
            pass


def _salvar_resposta(pergunta_normalizada: str, resposta: str) -> None:
    with _write_lock:
        _respostas[pergunta_normalizada] = resposta
        with open(RESPOSTAS_PATH, "w", encoding="utf-8") as f:
            yaml.dump(_respostas, f, allow_unicode=True, default_flow_style=False, sort_keys=True)
    logger.info(f"Nova resposta salva: '{pergunta_normalizada}' -> '{resposta}'")


def tem_resposta(pergunta: str) -> bool:
    """Retorna True se já existe resposta salva para esta pergunta."""
    if not _respostas:
        _carregar()
    canonical = matcher.canonicalizar(pergunta)
    if canonical and canonical in _respostas:
        return True
    pergunta_norm = normalizar_texto(pergunta)
    if pergunta_norm in _respostas:
        return True
    res = matcher.buscar_resposta(pergunta, _respostas,
                                  threshold=_threshold or matcher.DEFAULT_THRESHOLD)
    return res is not None


def atualizar_resposta(pergunta: str, novo_valor: str) -> None:
    """Corrige a resposta salva para uma pergunta (usa chave canônica)."""
    if not _respostas:
        _carregar()
    chave = matcher.canonicalizar(pergunta) or normalizar_texto(pergunta)
    if chave:
        _salvar_resposta(chave, novo_valor)


def resolver(pergunta: str, opcoes: list[str] | None = None, tipo: str = "texto") -> str | None:
    """
    Tenta resolver a resposta para uma pergunta de triagem.
    - pergunta: texto da pergunta como aparece no formulário
    - opcoes: lista de opções disponíveis (para selects/radios)
    - tipo: "texto", "select", "radio", "checkbox", "numero"

    Retorna a resposta ou None se não encontrada.
    Se não encontrar, pausa e pergunta ao usuário (que decide e salva).
    """
    if not _respostas:
        _carregar()

    # Campo marcado como opcional sem resposta salva → pula silenciosamente
    _p_lower = pergunta.lower()
    _e_opcional = "opcional" in _p_lower or "optional" in _p_lower

    # Layer 1: O(1) — chave canônica language-neutral (novo formato)
    canonical = matcher.canonicalizar(pergunta)
    if canonical and canonical in _respostas:
        resposta = str(_respostas[canonical])
        logger.info(f"  Resposta (canônica): '{pergunta}' -> '{resposta}'  [key: {canonical!r}]")
        return _ajustar_resposta(resposta, opcoes)

    # Layer 2: backward-compat — chave normalizada legada (antes da migração)
    pergunta_norm = normalizar_texto(pergunta)
    if pergunta_norm in _respostas:
        resposta = str(_respostas[pergunta_norm])
        logger.info(f"  Resposta (legada): '{pergunta}' -> '{resposta}'")
        return _ajustar_resposta(resposta, opcoes)

    # Layer 3: fuzzy — fallback para casos parciais ou não mapeados
    res = matcher.buscar_resposta(pergunta, _respostas, opcoes=opcoes,
                                  threshold=_threshold or matcher.DEFAULT_THRESHOLD)
    if res:
        logger.info(
            f"  Resposta (similar {res['score']}%, esperado={res['esperado']}): "
            f"'{pergunta}' ~ '{res['chave']}' -> '{res['resposta']}'"
        )
        if res.get("rejeitados"):
            for ch, rp, tr, sc in res["rejeitados"]:
                logger.info(f"    (descartado por tipo {tr}: '{ch}'={rp} score={sc})")
        return res["resposta"]

    # Campo opcional sem resposta mapeada → pula silenciosamente sem perguntar
    if _e_opcional:
        logger.info(f"  Campo opcional sem resposta: '{pergunta[:60]}' — pulando.")
        return None

    # Nada compatível — pergunta ao usuário e salva com chave canônica
    chave_salvar = canonical if canonical else pergunta_norm
    logger.info(f"  Sem correspondência para: '{pergunta}' — perguntando ao usuário. [key: {chave_salvar!r}]")
    return _perguntar_usuario(pergunta, chave_salvar, opcoes, tipo)


def _ajustar_resposta(resposta: str, opcoes: list[str] | None) -> str:
    """
    Se há opções disponíveis, tenta encontrar a opção mais próxima da resposta.
    """
    if not opcoes:
        return resposta
    opcoes_norm = [normalizar_texto(o) for o in opcoes]
    resp_norm = normalizar_texto(resposta)
    resultado = process.extractOne(
        resp_norm, opcoes_norm, scorer=fuzz.token_sort_ratio, score_cutoff=60
    )
    if resultado:
        _, _, idx = resultado
        return opcoes[idx]
    # Retorna a resposta original e deixa o preenchimento tentar
    return resposta


def _perguntar_usuario(
    pergunta: str, pergunta_norm: str, opcoes: list[str] | None, tipo: str
) -> str | None:
    if WEB_MODE:
        intervencao_iniciada()   # sinaliza ao scheduler: esta aba aguarda o usuário
        try:
            write_web_msg({
                "type": "intervention",
                "question": pergunta,
                "options": opcoes or [],
                "field_type": tipo,
            })
            resp = read_web_response()
        finally:
            intervencao_finalizada()  # aba voltou a trabalhar
        if resp.get("action") == "skip_field":
            return None
        if resp.get("action") == "skip":
            raise PularVaga(marcar_como_candidatado=False)
        if resp.get("action") == "skip_applied":
            raise PularVaga(marcar_como_candidatado=True)
        if resp.get("action") == "read_from_screen":
            # Bot vai ler o valor diretamente do elemento na página
            return "__READ_FROM_SCREEN__"
        resposta = resp.get("value", "").strip()
        if resposta:
            _salvar_resposta(pergunta_norm, resposta)
        return resposta or None

    # modo terminal
    print("\n" + "=" * 60)
    print("PERGUNTA NÃO MAPEADA — Sua resposta é necessária")
    print("=" * 60)
    print(f"Pergunta: {pergunta}")
    if opcoes:
        print("Opções disponíveis:")
        for i, op in enumerate(opcoes, 1):
            print(f"  {i}. {op}")
        print("\nDigite o número da opção ou o texto da resposta:")
    else:
        print(f"Tipo: {tipo}")
        print("Digite sua resposta:")

    resposta = input("> ").strip()

    if opcoes and resposta.isdigit():
        idx = int(resposta) - 1
        if 0 <= idx < len(opcoes):
            resposta = opcoes[idx]

    if resposta:
        _salvar_resposta(pergunta_norm, resposta)
        print(f"Resposta salva: '{resposta}'\n")
        return resposta

    print("Nenhuma resposta fornecida — campo será pulado.\n")
    return None


def telefone_formatado() -> dict:
    """Retorna dados de telefone do perfil."""
    if not _perfil:
        _carregar()
    tel = _perfil.get("telefone", {})
    return {
        "codigo_pais": tel.get("codigo_pais", "+55"),
        "numero": (tel.get("ddd", "") + tel.get("numero", "")).replace(" ", ""),
    }
