"""Transforma a coluna de espécie em divisões separadas usadas nas tabelas finais

Parser para o campo "Espécie" das planilhas do arboreto, que vem como uma
única string combinando Gênero + Epíteto Específico + Infraespecífico(nem todas possuem) + Autor, SEM SEPARADOR 
"""

import re

# Os status moram no config.py; o import também os mantém disponíveis por este módulo,
# de onde os cleans e os testes já os importam
from scripts.config import (
    PARSE_STATUS_GENUS_ONLY,
    PARSE_STATUS_MORPHOSPECIES,
    PARSE_STATUS_OK,
    PARSE_STATUS_UNPARSEABLE,
)
from scripts.transforms.missing import is_missing

# Público porque o epíteto do SPP (epithet.py) separa o qualificador com a mesma regra
QUALIFIER_PATTERN = r"(?:cf\.?|aff\.?)"

_MORPHOSPECIES_RE = re.compile(r"^Morfo-Esp[ée]cie\s+\d+$", re.IGNORECASE)

_GENUS_ONLY_RE = re.compile(r"^[A-ZÀ-Ý][a-zà-ÿ]+$")

_GENUS_SP_RE = re.compile(r"^(?P<genus>[A-ZÀ-Ý][a-zà-ÿ]+)\s+sp\.?$")

_GENUS_EPITHET_RE = re.compile(
    r"^(?P<genus>[A-ZÀ-Ý][a-zà-ÿ]+)"
    rf"(?:\s+(?P<qualifier>{QUALIFIER_PATTERN}))?"
    r"\s+(?P<epithet>[a-zà-ÿ×]+)"
    r"(?P<rest>.*)$"
)

# Marcador de rank infraespecífico seguido do epíteto infraespecífico
_INFRA_RANK_RE = re.compile(r"\b(var\.|subsp\.|f\.|forma)\s+([A-Za-zà-ÿ-]+)")


def _normalize_raw(name):
    # Normaliza erro de digitação na planilha antes do parsing.
    if is_missing(name):
        return None
    s = str(name).strip()
    s = re.sub(r"\s+", " ", s)
    s = re.sub(r"\(\s+", "(", s)
    s = re.sub(r"\s+\)", ")", s)
    s = re.sub(r"([A-Za-zÀ-ÿ])\.\s*-\s*", r"\1.-", s)
    return s

def normalize_qualifier(raw_qualifier):
    # Normaliza "cf", "cf.", "aff", "aff." pra forma padrão com ponto
    if not raw_qualifier:
        return None
    base = raw_qualifier.rstrip(".").lower()
    return f"{base}."


def _result(name_raw, name_normalized, status, genus=None, epithet=None,
            infra=None, author=None, qualifier=None):
    return {
        "name_raw": name_raw,
        "name_normalized": name_normalized,
        "genus": genus,
        "epithet": epithet,
        "infraspecific": infra,
        "author": author,
        "identification_qualifier": qualifier,
        "parse_status": status,
    }


def parse_scientific_name(name_raw):
    """Faz o parsing de uma string de espécie do arboreto.

    Retorna um dicionário com os componentes taxonômicos extraídos e
    um ``parse_status`` indicando o resultado do parsing:

    - ``PARSE_STATUS_OK``: nome processado com sucesso;
    - ``PARSE_STATUS_MORPHOSPECIES``: registro de morfo-espécie;
    - ``PARSE_STATUS_GENUS_ONLY``: registro contendo apenas o gênero;
    - ``PARSE_STATUS_UNPARSEABLE``: não corresponde ao padrão esperado.
    """
    name_norm = _normalize_raw(name_raw)

    if not name_norm:
        return _result(
            name_raw,
            name_norm,
            status=PARSE_STATUS_UNPARSEABLE,
        )

    if _MORPHOSPECIES_RE.match(name_norm):
        return _result(
            name_raw,
            name_norm,
            status=PARSE_STATUS_MORPHOSPECIES,
        )

    if _GENUS_ONLY_RE.match(name_norm):
        return _result(
            name_raw,
            name_norm,
            status=PARSE_STATUS_GENUS_ONLY,
            genus=name_norm,
        )

    m_sp = _GENUS_SP_RE.match(name_norm)
    if m_sp:
        return _result(
            name_raw,
            name_norm,
            status=PARSE_STATUS_GENUS_ONLY,
            genus=m_sp.group("genus"),
        )

    m = _GENUS_EPITHET_RE.match(name_norm)
    if not m:
        return _result(name_raw, name_norm, status=PARSE_STATUS_UNPARSEABLE)

    genus = m.group("genus")
    epithet = m.group("epithet")
    qualifier = normalize_qualifier(m.group("qualifier"))
    rest = m.group("rest").strip()

    if not rest:
        # só "genus + epithet"
        return _result(name_raw, name_norm, status=PARSE_STATUS_OK, genus=genus,
                        epithet=epithet, infra=None, author=None, qualifier=qualifier)

    infra_match = _INFRA_RANK_RE.search(rest)
    if infra_match:
        rank, infra_epithet = infra_match.group(1), infra_match.group(2)
        author_before = rest[: infra_match.start()].strip()
        author_after = rest[infra_match.end():].strip()
        # autor do táxon infraespecífico tem prioridade sobre o da espécie quando os dois existem
        author = author_after or author_before or None
        infra = f"{rank} {infra_epithet}"
        return _result(name_raw, name_norm, status=PARSE_STATUS_OK, genus=genus,
                        epithet=epithet, infra=infra, author=author, qualifier=qualifier)

    return _result(
        name_raw,
        name_norm,
        status=PARSE_STATUS_OK,
        genus=genus,
        epithet=epithet,
        infra=None,
        author=rest or None,
        qualifier=qualifier,
    )
