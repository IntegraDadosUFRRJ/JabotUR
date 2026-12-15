"""
Linhagem compartilhada pelos loads: a linha da planilha que originou cada fato fica em
`lineage` e se liga ao fato por uma tabela ponte (occurrence_lineage,
bibliographic_citation_lineage).

A origem é (arquivo, aba, linha); o SPP não grava aba e passa None, então (arquivo, None, 5)
e (arquivo, "A", 5) são origens diferentes.
Os ids novos de `lineage` vêm depois do maior id gravado, na ordem das origens recebidas:
mudar a ordem de leitura do clean muda os ids gravados.
"""

import scripts.config as config
from scripts.load import taxonomy


def origin_key(source_file, source_sheet, source_row) -> tuple:
    return (source_file, source_sheet, source_row)


def load_lineage_ids(con) -> dict:
    """{origem: id} das linhas já gravadas em `lineage`, de todas as fontes."""
    return {
        origin_key(row["origin_file"], row["origin_sheet"], row["origin_row"]): row["id"]
        for row in taxonomy._load_existing_rows(con, config.TB_LINEAGE)
    }


def load_fact_ids_by_lineage(con, bridge_table: str, fact_column: str) -> dict:
    """{id_lineage: id do fato} lido da ponte; fact_column é a coluna do fato na ponte."""
    # A ponte não tem id, então o read_rows não ordena sozinho: a ordem vem da PK
    return {
        row["id_lineage"]: row[fact_column]
        for row in taxonomy._load_existing_rows(
            con, bridge_table, order_by=[fact_column, "id_lineage"]
        )
    }


def fact_ids_by_origin(lineage_ids: dict, fact_ids_by_lineage: dict) -> dict:
    """{origem: id do fato} das origens que já têm fato, para o load reaproveitar o id."""
    return {
        key: fact_ids_by_lineage[id_lineage]
        for key, id_lineage in lineage_ids.items()
        if id_lineage in fact_ids_by_lineage
    }


def build_lineage_rows(lineage_ids: dict, keys: list) -> tuple[list[dict], dict]:
    """Linhas de `lineage` só das origens deste load, com o id gravado quando já existe.

    Diferente das dimensões, não regrava as linhas das outras fontes: o load grava a
    linhagem do que ele mesmo carregou. O mapa devolvido tem todas as origens conhecidas.
    """
    ids = taxonomy._merge_ids(lineage_ids, keys)
    rows = [
        {"id": ids[key], "origin_file": key[0], "origin_sheet": key[1], "origin_row": key[2]}
        for key in dict.fromkeys(keys)
    ]
    return rows, ids


def origin_suffix(source_sheet, source_row) -> str:
    """Rótulo " [aba#linha]" que o load acrescenta ao epíteto que não reconcilia."""
    return config.ORIGIN_SUFFIX_FORMAT.format(sheet=source_sheet, row=source_row)


def build_bridge_rows(fact_column: str, links: list[tuple], lineage_ids: dict) -> list[dict]:
    """Linhas da ponte a partir de links [(origem, id do fato)]."""
    return [{fact_column: id_fact, "id_lineage": lineage_ids[key]} for key, id_fact in links]
