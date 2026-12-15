"""
Consolida as três abas limpas do Inventário do arboreto em uma linha por árvore, sem gravar
nada: a carga usa este resultado.

Abas (as cln_*, cada uma na ordem da planilha):
  - field = tabela_campo_coordenadas: uma linha por árvore, com lacre e coordenada;
  - updated = Atualizada: um fuste por linha; a linha principal tem o Número e os fustes extras
    (extra_stem) vêm logo abaixo; a linha de totais (total_row) não é árvore;
    - stems = CAP_Coluna: uma linha por árvore, só confere (nunca cria árvore); não
    confundir com tree["stems"], a lista de fustes da árvore.
A consolidação é uma função pura (consolidate_trees) sobre listas de dicts, para ser testada
sem banco; load_inventory_rows é a leitura fina das cln_*.

Regras, na ordem em que são aplicadas:
  1. Cada linha de field é uma árvore; cada linha principal de updated sem par em field é
     uma árvore só de updated.
  2. O par entre abas é por (number, gps_point), direto quando a chave é única nos dois lados.
     Chave repetida: casa pela ordem de aparição, ou invertida se só o CAP da inversão bater;
     sem confirmação, fica a ordem. Chave com NULL nunca casa.
  3. Fuste extra de updated é da linha principal anterior.
  4. stems casa com uma árvore pela mesma regra; stems sem par ou morta x viva fica só no log.
  5. Morta e viva nunca se juntam: ficam separadas e as duas árvores levam o motivo.
  6. Cada campo vem da aba que a precedência manda (ver _build_tree).
"""

from collections import Counter
from typing import NamedTuple

import scripts.config as config
from scripts.db import db_utils
from scripts.load import lineage

# Campos do nome copiados da linha vencedora; árvore morta fica com os da sua linha, que o
# clean já deixou sem nome e com parse_status dead_tree
SPECIES_COLUMNS = [
    "family", "genus", "epithet", "infraspecific", "author",
    "identification_qualifier", "name_normalized", "parse_status",
]
# Campo da árvore -> (coluna em updated, coluna em field)
HEIGHT_COLUMNS = {
    "bole_height_m": ("bole_height", "bole_height_m"),
    "total_height_m": ("total_height", "total_height_m"),
}
FLOWER_FRUIT_COLUMNS = ["flower", "fruit"]


class InventoryTrees(NamedTuple):
    """Resultado da consolidação.

    trees: uma lista de dicts, um por árvore, na ordem de field e depois a das árvores só de
        updated: tree_key (origem da linha de field, ou da principal de updated nas árvores
        só de updated), is_dead, basis_of_record, os campos de SPECIES_COLUMNS, registration_number,
        gps_point, latitude, longitude, bole_height_m, total_height_m, flower, fruit (True ou None),
        stems ([{stem_number, gbh_cm}], stem_number a partir de 1), needs_review e
        review_reason (motivos ordenados, juntados pelo separador; None sem motivo).
    links: [(origem, tree_key)] de cada linha usada, no formato de lineage.origin_key.
    log: [{origin_key, reason}] das linhas que não entram em árvore.
    """
    trees: list[dict]
    links: list[tuple]
    log: list[dict]


def load_inventory_rows(con) -> tuple[list[dict], list[dict], list[dict]]:
    """(field, updated, stems) lidas das cln_*; a ordem da planilha importa para fustes e
    pares repetidos."""
    order = config.ARBORETUM_INVENTORY_SOURCE_ORDER
    return (
        db_utils.read_rows(con, config.CLN_ARBORETUM_INVENTORY_FIELD_TABLE, order_by=order),
        db_utils.read_rows(con, config.CLN_ARBORETUM_INVENTORY_UPDATED_TABLE, order_by=order),
        db_utils.read_rows(con, config.CLN_ARBORETUM_INVENTORY_STEMS_TABLE, order_by=order),
    )


def _origin(row: dict) -> tuple:
    return lineage.origin_key(
        row[config.SOURCE_FILE_COL], row[config.SOURCE_SHEET_COL], row[config.SOURCE_ROW_COL]
    )


def _key(row: dict) -> tuple | None:
    # Como no SQL, NULL não é igual a NULL: chave incompleta não casa com nada
    key = (row["number"], row["gps_point"])
    return None if None in key else key


def _is_dead(row: dict) -> bool:
    return row["parse_status"] == config.PARSE_STATUS_DEAD_TREE


def _log_entry(row: dict, reason: str) -> dict:
    return {"origin_key": _origin(row), "reason": reason}


def _group_updated(updated: list[dict]) -> tuple[list[tuple[dict, list[dict]]], list[dict]]:
    """[(linha principal, fustes extras)] de updated, e o log das linhas que não são de
    árvore."""
    groups, log = [], []
    current = None
    for row in updated:
        status = row["parse_status"]
        if status == config.PARSE_STATUS_TOTAL_ROW:
            log.append(_log_entry(row, config.PARSE_STATUS_TOTAL_ROW))
        elif status == config.PARSE_STATUS_EXTRA_STEM:
            # Fuste antes de qualquer principal não tem dono: o clean não preenche para baixo
            if current is None:
                log.append(_log_entry(row, config.ARBORETUM_INVENTORY_LOG_UNPAIRED))
            else:
                current[1].append(row)
        else:
            current = (row, [])
            groups.append(current)
    return groups, log


def _positions_by_key(items: list[tuple]) -> dict:
    positions = {}
    for index, (key, _) in enumerate(items):
        if key is not None:
            positions.setdefault(key, []).append(index)
    return positions


def _same_gbh(a, b) -> bool:
    return a is not None and b is not None and abs(a - b) <= config.ARBORETUM_INVENTORY_GBH_TOLERANCE_CM


def _gbh_confirms(targets, target_positions, rows, row_positions) -> bool:
    return all(
        _same_gbh(targets[t][1], rows[r][1]) for t, r in zip(target_positions, row_positions)
    )


def _pair(targets: list[tuple], rows: list[tuple]) -> dict[int, tuple[int, frozenset]]:
    """{posição em rows: (posição em targets, motivos)}; targets e rows são [(chave, CAP)].

    O CAP é o que distingue duas árvores com a mesma chave: ele decide entre a ordem de
    aparição e a inversão, e a ordem é o padrão porque as abas foram digitadas na mesma ordem.
    """
    target_positions = _positions_by_key(targets)
    pairs = {}
    for key, row_positions in _positions_by_key(rows).items():
        candidates = target_positions.get(key)
        if not candidates:
            continue
        if len(candidates) == 1 and len(row_positions) == 1:
            pairs[row_positions[0]] = (candidates[0], frozenset())
            continue
        reasons = {config.ARBORETUM_INVENTORY_REVIEW_AMBIGUOUS_PAIR}
        order = candidates
        if len(candidates) != len(row_positions):
            # A sobra do lado maior fica sem par: árvore só de updated, ou log em stems
            reasons.add(config.ARBORETUM_INVENTORY_REVIEW_UNCONFIRMED_PAIR)
        elif _gbh_confirms(targets, candidates, rows, row_positions):
            pass
        elif _gbh_confirms(targets, candidates[::-1], rows, row_positions):
            order = candidates[::-1]
        else:
            reasons.add(config.ARBORETUM_INVENTORY_REVIEW_UNCONFIRMED_PAIR)
        for row_position, target_position in zip(row_positions, order):
            pairs[row_position] = (target_position, frozenset(reasons))
    return pairs


def _new_work(field=None, main=None, extras=None) -> dict:
    """Árvore em construção: as linhas de origem de cada aba (em "stems", a linha da CAP_Coluna) e os motivos acumulados."""
    return {"field": field, "main": main, "extras": extras or [], "stems": None, "reasons": set()}


def _work_is_dead(work: dict) -> bool:
    # Morta e viva nunca dividem árvore, então a linha que criou a árvore decide
    return _is_dead(work["field"] if work["field"] is not None else work["main"])


def _work_key(work: dict) -> tuple | None:
    return _key(work["field"] if work["field"] is not None else work["main"])


def _first_stem_gbh(work: dict):
    return work["main"]["gbh"] if work["main"] is not None else work["field"]["gbh_cm"]


def _used_rows(work: dict) -> list[dict]:
    rows = [work["field"], work["main"], *work["extras"], work["stems"]]
    return [row for row in rows if row is not None]


def _species(work: dict) -> tuple[dict | None, bool]:
    """(linha de onde sai o nome, se as abas divergem).

    Vence o nome em que duas abas concordam; sem acordo, o de updated. A prioridade
    updated > field > stems escolhe, entre as linhas com o nome vencedor, de qual saem
    família, autor etc.
    """
    rows = [row for row in (work["main"], work["field"], work["stems"]) if row is not None]
    if _work_is_dead(work):
        return rows[0], False
    named = [row for row in rows if row["name_normalized"] is not None]
    if not named:
        return rows[0], False
    counts = Counter(row["name_normalized"] for row in named)
    name, votes = counts.most_common(1)[0]
    winner = name if votes >= 2 else named[0]["name_normalized"]
    row = next(row for row in named if row["name_normalized"] == winner)
    return row, len(counts) > 1


def _height(work: dict, updated_column: str, field_column: str) -> tuple:
    """(altura, se diverge): principal de updated, senão field, senão o primeiro extra com
    altura."""
    updated_value = work["main"][updated_column] if work["main"] is not None else None
    field_value = work["field"][field_column] if work["field"] is not None else None
    extra_values = [
        extra[updated_column] for extra in work["extras"] if extra[updated_column] is not None
    ]
    candidates = [v for v in (updated_value, field_value, *extra_values[:1]) if v is not None]
    value = candidates[0] if candidates else None
    # A altura é da árvore inteira: um fuste extra com outra altura é divergência
    divergent = (
        updated_value is not None and field_value is not None and updated_value != field_value
    ) or any(extra != value for extra in extra_values)
    return value, divergent


def _presence(raw: str | None) -> bool | None:
    # Só a marca vira verdadeiro; vazio é NULL, não falso (ADR-0016 item 1)
    if raw is not None and raw.strip().lower() == config.ARBORETUM_INVENTORY_PRESENCE_MARKER:
        return True
    return None


def _flower_fruit(work: dict, column: str) -> tuple:
    """(valor, se diverge): de field, senão de updated."""
    field_raw = work["field"][column] if work["field"] is not None else None
    updated_raw = work["main"][column] if work["main"] is not None else None
    raw = field_raw if field_raw is not None else updated_raw
    divergent = (
        field_raw is not None and updated_raw is not None
        and field_raw.strip().lower() != updated_raw.strip().lower()
    )
    return _presence(raw), divergent


def _stems(work: dict) -> list[dict]:
    # Fuste 1 é a linha principal, mesmo sem CAP: não se inventa valor nem se renumera
    if work["main"] is None:
        gbhs = [work["field"]["gbh_cm"]]
    else:
        gbhs = [work["main"]["gbh"], *(extra["gbh"] for extra in work["extras"])]
    return [{"stem_number": number, "gbh_cm": gbh} for number, gbh in enumerate(gbhs, start=1)]


def _build_tree(work: dict, repeated_seals: set, repeated_coordinates: set) -> dict:
    reasons = set(work["reasons"])
    field = work["field"]
    is_dead = _work_is_dead(work)

    species_row, species_divergent = _species(work)
    if species_divergent:
        reasons.add(config.ARBORETUM_INVENTORY_REVIEW_SPECIES_DIVERGENCE)

    heights = {}
    for tree_column, (updated_column, field_column) in HEIGHT_COLUMNS.items():
        heights[tree_column], divergent = _height(work, updated_column, field_column)
        if divergent:
            reasons.add(config.ARBORETUM_INVENTORY_REVIEW_HEIGHT_DIVERGENCE)

    flower_fruit = {}
    for column in FLOWER_FRUIT_COLUMNS:
        flower_fruit[column], divergent = _flower_fruit(work, column)
        if divergent:
            reasons.add(config.ARBORETUM_INVENTORY_REVIEW_FLOWER_FRUIT_DIVERGENCE)

    if field is None:
        registration_number = latitude = longitude = None
        # O ponto de GPS não é coordenada: na árvore só de updated ele vem de updated
        gps_point = work["main"]["gps_point"]
        if not is_dead:
            reasons.add(config.ARBORETUM_INVENTORY_REVIEW_ONLY_WITHOUT_COORDINATES)
    else:
        registration_number = field["registration_number"]
        gps_point = field["gps_point"]
        latitude = None if is_dead else field["latitude"]
        longitude = None if is_dead else field["longitude"]
        if registration_number in repeated_seals:
            reasons.add(config.ARBORETUM_INVENTORY_REVIEW_REPEATED_SEAL)
        if (field["latitude"], field["longitude"]) in repeated_coordinates:
            reasons.add(config.ARBORETUM_INVENTORY_REVIEW_REPEATED_COORDINATES)

    if any(row["needs_review"] for row in _used_rows(work)):
        reasons.add(config.ARBORETUM_INVENTORY_REVIEW_CLEAN_NEEDS_REVIEW)

    return {
        "tree_key": _origin(field if field is not None else work["main"]),
        "is_dead": is_dead,
        "basis_of_record": (
            config.ARBORETUM_INVENTORY_DEAD_TREE_BASIS_OF_RECORD if is_dead
            else config.ARBORETUM_SPECIMENS_BASIS_OF_RECORD
        ),
        **{column: species_row[column] for column in SPECIES_COLUMNS},
        "registration_number": registration_number,
        "gps_point": gps_point,
        "latitude": latitude,
        "longitude": longitude,
        **heights,
        **flower_fruit,
        "stems": _stems(work),
        "needs_review": bool(reasons),
        "review_reason": config.ARBORETUM_INVENTORY_REVIEW_REASON_SEPARATOR.join(sorted(reasons)) or None,
    }


def _repeated(values) -> set:
    return {value for value, count in Counter(values).items() if count > 1}


def consolidate_trees(
    field: list[dict], updated: list[dict], stems: list[dict]
) -> InventoryTrees:
    """Uma árvore por indivíduo a partir das linhas limpas de field, updated e stems (cada
    uma na ordem da planilha). Função pura: não lê nem grava banco."""
    groups, log = _group_updated(updated)

    # Regras 1 e 2: cada linha de field é uma árvore; a principal de
    # updated se liga a uma delas pelo par ou vira árvore só de updated
    works = [_new_work(field=row) for row in field]
    only_updated = []
    updated_pairs = _pair(
        [(_key(row), row["gbh_cm"]) for row in field],
        [(_key(main), main["gbh"]) for main, _ in groups],
    )
    for position, (main, extras) in enumerate(groups):
        pair = updated_pairs.get(position)
        if pair is None:
            only_updated.append(_new_work(main=main, extras=extras))
            continue
        target, reasons = pair
        work = works[target]
        if _is_dead(main) != _work_is_dead(work):
            separate = _new_work(main=main, extras=extras)
            for conflicting in (work, separate):
                conflicting["reasons"] |= reasons | {config.ARBORETUM_INVENTORY_REVIEW_DEAD_LIVE_CONFLICT}
            only_updated.append(separate)
            continue
        work["main"], work["extras"] = main, extras
        work["reasons"] |= reasons
    works += only_updated

    # Regra 4: stems só confere e nunca cria árvore; casa pela chave de field, ou pela de
    # updated nas árvores só de updated
    stems_pairs = _pair(
        [(_work_key(work), _first_stem_gbh(work)) for work in works],
        [(_key(row), row["gbh"]) for row in stems],
    )
    for position, row in enumerate(stems):
        pair = stems_pairs.get(position)
        if pair is None:
            log.append(_log_entry(row, config.ARBORETUM_INVENTORY_LOG_UNPAIRED))
            continue
        target, reasons = pair
        work = works[target]
        if _is_dead(row) != _work_is_dead(work):
            work["reasons"].add(config.ARBORETUM_INVENTORY_REVIEW_DEAD_LIVE_CONFLICT)
            log.append(_log_entry(row, config.ARBORETUM_INVENTORY_REVIEW_DEAD_LIVE_CONFLICT))
            continue
        work["stems"] = row
        work["reasons"] |= reasons

    repeated_seals = _repeated(
        row["registration_number"] for row in field if row["registration_number"] is not None
    )
    repeated_coordinates = _repeated(
        (row["latitude"], row["longitude"]) for row in field
        if row["latitude"] is not None and row["longitude"] is not None
    )
    trees = [_build_tree(work, repeated_seals, repeated_coordinates) for work in works]
    links = [
        (_origin(row), tree["tree_key"])
        for work, tree in zip(works, trees)
        for row in _used_rows(work)
    ]
    return InventoryTrees(trees, links, log)
