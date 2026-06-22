"""
Matcher inteligente de perguntas de triagem.

Combina três sinais para decidir se uma resposta da base serve para uma pergunta nova:
  1) similaridade textual (texto completo + "núcleo" sem palavras interrogativas/stopwords);
  2) tipo ESPERADO da pergunta (numérico / booleano / escolha / texto), inferido pelos
     padrões "How many / Quantos / Are you / Você tem...";
  3) tipo da RESPOSTA na base (numérico / booleano / texto).

Só usa a resposta se a similaridade ≥ threshold E os tipos forem compatíveis.
Ex.: pergunta sim/não ("Are you comfortable...") NÃO recebe uma resposta numérica ("8"),
mesmo que o texto seja parecido.
"""
import re
from rapidfuzz import fuzz
from .utils import normalizar_texto

DEFAULT_THRESHOLD = 80

BOOLEANOS = {"sim", "nao", "yes", "no", "y", "n", "s"}
_NUM_RE = re.compile(r"^-?\d+([.,]\d+)?$")

# Palavras-chave que indicam pergunta NUMÉRICA (espera um número)
PADROES_NUMERICO = (
    "anos de experiencia", "years of experience", "numero de", "number of",
    "quantos anos", "quantas", "how many years",
)
INTERROG_NUMERICO = ("quantos", "quantas", "quanto", "how many", "how much")

# Frases que indicam pergunta BOOLEANA (sim/não)
PADROES_BOOLEANO = (
    "are you", "do you", "does ", "did you", "have you", "has ", "can you",
    "could you", "will you", "would you", "should ", "is it", "is there",
    "are there", "willing to", "comfortable", "authorized", "are you authorized",
    "voce e ", "voce tem disponibilidade", "voce possui", "voce esta",
    "voce concorda", "voce aceita", "voce ja", "esta disposto", "aceita os",
    "concorda com", "possui disponibilidade", "tem disponibilidade",
    "tem autorizacao", "autorizacao para", "disposto a", "ja trabalhou",
)
AUX_BOOLEANO_INICIO = (
    "are", "is", "do", "does", "did", "have", "has", "can", "could", "will",
    "would", "should", "was", "were", "may", "must",
)

# Stopwords removidas para formar o "núcleo" da pergunta (foca na entidade)
STOPWORDS = {
    "how", "many", "much", "what", "which", "do", "does", "did", "are", "is",
    "you", "your", "have", "has", "with", "the", "of", "an", "to", "for", "on",
    "in", "at", "year", "years", "experience", "and", "or", "be",
    "quantos", "quantas", "quanto", "qual", "quais", "como", "voce", "tem",
    "de", "da", "do", "com", "em", "o", "a", "os", "as", "um", "uma", "para",
    "no", "na", "nos", "nas", "ao", "aos", "e", "ou",
    "anos", "experiencia", "possui", "seu", "sua", "ter",
    # palavras genéricas que não devem dominar a similaridade (o que importa é a entidade)
    "conhecimento", "nivel", "informe", "informacao",
    # EN funcionais ausentes
    "please", "enter", "provide", "specify", "describe",
    "any", "all", "some", "other", "same", "just", "also", "even",
    "use", "using", "used", "based", "related", "if", "when", "where",
    "whether", "need", "require", "first", "last", "previous",
    # PT funcionais ausentes
    "todo", "toda", "todos", "todas", "esse", "essa", "este", "esta",
    "algum", "alguma", "outro", "outra", "muito", "mais", "menos",
    "ja", "ainda", "sempre", "nunca", "tambem", "que", "quem", "onde",
    "quando", "porque", "mas", "nem", "ate", "apenas", "mesmo",
}

# Stopwords para canonicalização — versão conservadora, preserva palavras de domínio,
# MAS remove "experiencia" e "conhecimento" para que:
#   "conhecimento em Airflow" e "experience with Airflow" → ambos → "airflow"
#   "anos de experiência com Python" e "years of experience with Python" → "anos python"
# NOTA: "experiencia" continua em STOPWORDS (para _nucleo() no fuzzy) pois lá é correto removê-la.
STOPWORDS_CANONICAL = {
    # interrogativas EN
    "how", "many", "much", "what", "which",
    # auxiliares EN
    "do", "does", "did", "are", "is", "be", "have", "has",
    "can", "could", "will", "would", "should", "was", "were", "may", "must",
    # pronomes EN
    "you", "your",
    # preposições/artigos EN
    "with", "the", "of", "an", "a", "to", "for", "on", "in", "at",
    "and", "or", "more", "by",
    # pronomes/quantificadores EN adicionais
    "any", "all", "some", "other", "same", "just", "also", "even",
    "who", "whom", "whose", "know", "feel", "use", "using",
    # ruído EN em contextos específicos
    "expectation", "expectations", "expected",  # salary expectation → salario
    "college",                                   # college degree → graduacao (sem "college")
    "degree",                                    # master degree → mestrado; postgraduate degree → pos
    "person",                                    # person with disability → deficiencia
    "someone", "anyone", "anybody", "nobody",    # referral: "referred by someone" → indicacao
    "conducting", "interviews", "interview",     # "comfortable conducting interviews" → confortavel ingles
    "about",
    # interrogativas PT
    "quantos", "quantas", "quanto", "qual", "quais", "como",
    # pronomes PT
    "voce", "seu", "sua",
    # preposições/artigos PT
    "de", "da", "do", "com", "em", "o", "a", "os", "as", "um", "uma",
    "para", "por", "no", "na", "nos", "nas", "ao", "aos", "e", "ou",
    # PT funcionais
    "que", "quem", "onde", "quando", "porque", "mas", "nem", "ate",
    "apenas", "mesmo", "ja", "ainda", "sempre", "nunca", "tambem",
    "todo", "toda", "todos", "todas", "esse", "essa", "este", "esta",
    "algum", "alguma", "outro", "outra", "muito", "mais", "menos",
    # auxiliares PT
    "ter", "tem", "tinha", "tinha", "possui", "posso", "pode", "podem",
    "foi", "era", "sera", "ser", "se", "sente", "sinto",
    "alguem", "ninguem", "todo", "algum",
    # modificadores genéricos de salário
    "expectativa", "pretendido",
    # outros PT funcionais
    "ha", "usa", "confirme", "confirm",
    # palavras que viram ruído em contexto de ferramentas / anos:
    # "conhecimento em Airflow" e "experience with Airflow" → "airflow" (ambas)
    # "anos de experiência com Python" → "anos python" (experiencia some)
    "experiencia", "conhecimento",
}

# Canonicalização bilíngue: mapeia variantes EN/PT a um token comum, para que
# "authorized"~"autorizacao", "work"~"trabalhar", "brazil"~"brasil" casem.
SINONIMOS = {
    # experiência / anos
    "experience": "experiencia", "experiencia": "experiencia",
    "years": "anos", "year": "anos", "ano": "anos",
    # trabalho
    "work": "trabalhar", "working": "trabalhar", "trabalho": "trabalhar",
    "job": "trabalho",
    # autorização
    "authorized": "autorizacao", "authorization": "autorizacao",
    "autorizado": "autorizacao", "autorizada": "autorizacao", "autorizacao": "autorizacao",
    # localização / identidade
    "brazil": "brasil",
    "location": "localizacao", "localizacao": "localizacao",
    "city": "cidade", "cidade": "cidade",
    "state": "estado", "estado": "estado",
    "country": "pais", "pais": "pais",
    "current": "atual", "currently": "atual", "atual": "atual",
    "name": "nome", "nome": "nome",
    "company": "empresa", "empresa": "empresa",
    # disponibilidade
    "available": "disponivel", "availability": "disponivel", "disponibilidade": "disponivel",
    "willing": "disposto", "disposto": "disposto",
    "comfortable": "confortavel",
    # cargo / papel
    "position": "cargo", "role": "cargo", "title": "cargo", "cargo": "cargo",
    # conhecimento / habilidade
    "knowledge": "conhecimento", "experienced": "conhecimento",
    "skill": "habilidade", "habilidade": "habilidade",
    "tool": "ferramenta", "ferramenta": "ferramenta",
    "technology": "tecnologia", "tecnologia": "tecnologia",
    "certification": "certificacao", "certificacao": "certificacao",
    # nível
    "level": "nivel",
    "proficiency": "nivel", "fluency": "nivel",
    # idiomas
    "english": "ingles",
    "language": "idioma", "idioma": "idioma",
    # salário
    "salary": "salario", "remuneracao": "salario", "remuneration": "salario",
    "compensation": "salario", "pretensao": "salario", "salarial": "salario",
    # concordância / termos
    "agree": "concordar", "accept": "concordar", "concordo": "concordar",
    "concorda": "concordar", "aceita": "concordar", "aceito": "concordar",
    "aceitar": "concordar",
    "terms": "termos", "term": "termos",
    # formação
    "degree": "graduacao", "graduation": "graduacao", "education": "graduacao",
    "formacao": "graduacao", "graduacao": "graduacao",
    "school": "escola", "university": "escola", "college": "escola",
    "institution": "escola", "instituicao": "escola",
    "discipline": "disciplina", "major": "disciplina", "course": "disciplina",
    "escolaridade": "escolaridade",
    # mudança / presencial
    "relocate": "mudanca", "relocation": "mudanca", "mudar": "mudanca", "mudanca": "mudanca",
    "onsite": "presencial", "office": "presencial", "presencial": "presencial",
    "remote": "remoto",
    "travel": "viagens", "viagem": "viagens",
    # tech / dados
    "data": "dados", "dados": "dados",
    "science": "ciencia", "ciencia": "ciencia",
    "cloud": "nuvem", "nuvem": "nuvem",
    "analyst": "analista", "analista": "analista",
    "engineer": "engenheiro", "engenheiro": "engenheiro",
    "developer": "desenvolvedor", "desenvolvedor": "desenvolvedor",
    "manager": "gerente", "gerente": "gerente",
    # equipe / projeto
    "team": "equipe", "equipe": "equipe",
    "project": "projeto", "projeto": "projeto",
    "leadership": "lideranca", "lideranca": "lideranca",
    # deficiência / incapacidade
    "disability": "deficiencia", "deficiencia": "deficiencia",
    "disabilities": "deficiencia",
    "incapacity": "deficiencia", "incapacidade": "deficiencia",
    "incapacidades": "deficiencia",
    "pcd": "deficiencia",
    # indicação / referral
    "referral": "indicacao", "referred": "indicacao", "refer": "indicacao",
    "referrer": "indicacao", "referencia": "indicacao",
    "indicado": "indicacao", "indicacao": "indicacao",
    "indicated": "indicacao",
    # recomendação
    "recommendation": "recomendacao", "recommend": "recomendacao",
    "recommends": "recomendacao", "recommended": "recomendacao",
    "recomendacao": "recomendacao", "recomendado": "recomendacao",
    "recomendacao": "recomendacao",
    # conforto com inglês
    "comfortable": "confortavel", "confortavel": "confortavel",
    "confortavelmente": "confortavel",
    # disponibilidade (willing = disponível, não "disposto")
    "willing": "disponivel", "disposto": "disponivel",
    # modalidade de trabalho
    "modality": "modalidade", "modalidade": "modalidade",
    "preferred": "preferida", "preference": "preferida", "preferida": "preferida",
    # fluência
    "fluent": "fluente", "fluente": "fluente",
    # formação acadêmica
    "academic": "academica", "academica": "academica",
    "background": "graduacao",    # academic background = formação acadêmica
    "college": "graduacao",       # college degree = graduação
    "postgraduate": "pos", "pos": "pos",
    "master": "mestrado", "masters": "mestrado", "mestrado": "mestrado",
    "phd": "doutorado", "doctorate": "doutorado", "doctoral": "doutorado",
    "doutorado": "doutorado",
}


def _canon_token(t: str) -> str:
    return SINONIMOS.get(t, t)


def _preparar(texto: str) -> str:
    """Normaliza e canonicaliza os tokens (EN/PT) para comparação."""
    return " ".join(_canon_token(t) for t in normalizar_texto(texto).split())


def tipo_resposta(valor) -> str:
    """Classifica o tipo de uma resposta da base."""
    v = normalizar_texto(str(valor))
    if _NUM_RE.match(v.replace(" ", "")):
        return "numerico"
    if v in BOOLEANOS:
        return "booleano"
    return "texto"


def _comeca_com_aux_booleano(p: str) -> bool:
    primeira = p.split(" ", 1)[0] if p else ""
    return primeira in AUX_BOOLEANO_INICIO


def tipo_esperado(pergunta: str, opcoes=None) -> str:
    """
    Infere o tipo de resposta que a PERGUNTA espera.
    Retorna: 'booleano', 'numerico', 'escolha' ou 'texto'.
    """
    p = normalizar_texto(pergunta)
    op_norm = [normalizar_texto(o) for o in (opcoes or [])]

    # 1) Opções sim/não -> booleano
    if op_norm and all(o in BOOLEANOS for o in op_norm):
        return "booleano"
    # 2) Outras opções -> escolha (precisa casar com uma opção)
    if op_norm:
        return "escolha"
    # 3) Interrogativa de contagem explícita tem prioridade -> numérico
    if any(p.startswith(i) or f" {i} " in f" {p} " for i in INTERROG_NUMERICO):
        return "numerico"
    if "numero de" in p or "number of" in p:
        return "numerico"
    # 4) Auxiliar booleano no início ou frase booleana -> booleano
    if _comeca_com_aux_booleano(p) or any(s in p for s in PADROES_BOOLEANO):
        return "booleano"
    # 5) Menção a anos de experiência -> numérico
    if any(s in p for s in PADROES_NUMERICO):
        return "numerico"
    return "texto"


def _nucleo(texto_preparado: str) -> str:
    """Remove palavras interrogativas/stopwords, deixando a entidade central."""
    toks = [t for t in texto_preparado.split() if t not in STOPWORDS]
    return " ".join(toks)


def canonicalizar(texto: str) -> str:
    """
    Forma canônica de uma pergunta: language-neutral e order-independent.

    Pipeline: normalizar → aplicar SINONIMOS (EN→PT) → remover STOPWORDS_CANONICAL
              → deduplicar → ordenar alfabeticamente.

    Garante que perguntas semanticamente iguais em EN e PT produzam a mesma chave:
      "Are you authorized to work in Brazil?"
      "Você tem autorização para trabalhar no Brasil?"
      → "autorizacao brasil trabalhar"  (mesma chave)

    Usa STOPWORDS_CANONICAL (mais conservador que STOPWORDS) para preservar
    palavras de domínio como "anos", "experiencia", "nivel" nas chaves.
    """
    tokens = normalizar_texto(texto).split()
    seen: set[str] = set()
    canonical: list[str] = []
    for t in tokens:
        t = SINONIMOS.get(t, t)
        if t not in STOPWORDS_CANONICAL and t not in seen:
            seen.add(t)
            canonical.append(t)
    canonical.sort()
    return " ".join(canonical)


def mapear_opcao(resposta: str, opcoes, cutoff: int = 65) -> str | None:
    """Encontra a opção mais parecida com a resposta (texto). None se nenhuma servir."""
    if not opcoes:
        return None
    alvo = normalizar_texto(resposta)
    melhor, best = None, 0
    for o in opcoes:
        score = fuzz.token_sort_ratio(alvo, normalizar_texto(o))
        # bônus para contenção (ex.: "sim" em "sim, tenho")
        no = normalizar_texto(o)
        if alvo and (alvo in no or no in alvo):
            score = max(score, 90)
        if score > best:
            best, melhor = score, o
    return melhor if best >= cutoff else None


def _compativel(esperado: str, tipo_resp: str, resposta: str, opcoes) -> bool:
    """Verifica se uma resposta da base pode ser usada para a pergunta."""
    if opcoes:
        # Precisa mapear para alguma opção disponível
        return mapear_opcao(resposta, opcoes) is not None
    if esperado == "booleano":
        return tipo_resp == "booleano"
    if esperado == "numerico":
        return tipo_resp == "numerico"
    # esperado == 'texto': aceita texto ou número, mas evita booleano puro
    if esperado == "texto":
        return tipo_resp != "booleano"
    return True


def buscar_resposta(pergunta: str, base: dict, opcoes=None,
                    threshold: int = DEFAULT_THRESHOLD) -> dict | None:
    """
    Procura na base a melhor resposta COMPATÍVEL para a pergunta.

    Retorna dict {resposta, score, chave, esperado, tipo_resposta, motivo}
    ou None se nada acima do threshold for compatível.
    """
    if not base:
        return None

    p_prep = _preparar(pergunta)
    p_core = _nucleo(p_prep)
    esperado = tipo_esperado(pergunta, opcoes)

    # Pontua todas as chaves
    candidatos = []
    for chave in base.keys():
        k_prep = _preparar(chave)
        score_full = fuzz.token_sort_ratio(p_prep, k_prep)
        score_core = fuzz.token_set_ratio(p_core, _nucleo(k_prep)) if p_core else 0
        # núcleo conta um pouco menos para não inflar demais
        score = max(score_full, int(score_core * 0.95))
        candidatos.append((score, chave))

    candidatos.sort(reverse=True, key=lambda x: x[0])

    # Tokens de unidade de tempo presentes na pergunta atual
    # Impede que "ano da data de término" case com "mês da data de término" e vice-versa
    _TK_ANO = {"ano", "anos", "year", "years"}
    _TK_MES = {"mes", "meses", "month", "months"}
    p_tks = set(normalizar_texto(pergunta).split())
    p_tem_ano = bool(p_tks & _TK_ANO)
    p_tem_mes = bool(p_tks & _TK_MES)

    rejeitados = []
    for score, chave in candidatos:
        if score < threshold:
            break
        resposta = str(base[chave])
        tr = tipo_resposta(resposta)

        # Guard de unidade de tempo: ano ≠ mês
        if p_tem_ano or p_tem_mes:
            c_tks = set(normalizar_texto(chave).split())
            c_tem_ano = bool(c_tks & _TK_ANO)
            c_tem_mes = bool(c_tks & _TK_MES)
            if (p_tem_ano and c_tem_mes) or (p_tem_mes and c_tem_ano):
                rejeitados.append((chave, resposta, f"unidade_tempo({['ano','mes'][p_tem_mes]}≠{['mes','ano'][p_tem_mes]})", score))
                continue

        if _compativel(esperado, tr, resposta, opcoes):
            final = resposta
            if opcoes:
                final = mapear_opcao(resposta, opcoes) or resposta
            return {
                "resposta": final,
                "resposta_base": resposta,
                "score": score,
                "chave": chave,
                "esperado": esperado,
                "tipo_resposta": tr,
                "rejeitados": rejeitados,
            }
        rejeitados.append((chave, resposta, tr, score))

    return None
