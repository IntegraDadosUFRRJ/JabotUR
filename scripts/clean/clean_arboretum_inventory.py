"""Lê as três tabelas de staging do Inventário do arboreto no PostgreSQL e grava uma tabela
limpa por aba (CAP_Coluna, tabela_campo_coordenadas e Atualizada), sem juntar abas.

Leitura, transformação e gravação acontecem dentro do DuckDB, com o Postgres anexado: os
dados não passam por DataFrame. Mesma divisão de responsabilidade dos cleans de Espécimes e
Citações:
  - DuckDB (SQL) pro mecânico: trim, conversão das medidas e coordenadas em número (macros de
    clean_arboretum_inventory_measures.sql), árvore morta, fuste extra, linha de totais e flags;
  - Python puro pro nome científico, chamado pelo SQL como função registrada no DuckDB
    (scripts.clean.duckdb_parsers), sobre Gênero + Epíteto.

Nenhuma linha é descartada: problema vira coluna. parse_status é só do nome (ADR-0003); a
medida que não vira número fica NULL e marca measurement_status, e as duas alimentam o
needs_review. O valor bruto continua no staging.
"""

from pathlib import Path
from typing import NamedTuple

import duckdb

from scripts.clean import duckdb_parsers, sql_support
from scripts.db.db_utils import postgres_duckdb, read_table, replace_table
import scripts.config as config

MEASURES_SQL_PATH = Path(__file__).with_name("clean_arboretum_inventory_measures.sql")

MEASURE_MACRO = "inventory_measure"
MEASUREMENT_STATUS_MACRO = "inventory_measurement_status"

# Status de nome que não pedem revisão: os legítimos do ADR-0003 e os próprios do Inventário
ACCEPTED_PARSE_STATUSES = [
    config.PARSE_STATUS_OK,
    config.PARSE_STATUS_GENUS_ONLY,
    config.PARSE_STATUS_MORPHOSPECIES,
    config.PARSE_STATUS_TOTAL_ROW,
    config.PARSE_STATUS_DEAD_TREE,
    config.PARSE_STATUS_EXTRA_STEM,
]

_LINEAGE_COLUMNS = [config.SOURCE_FILE_COL, config.SOURCE_SHEET_COL, config.SOURCE_ROW_COL]
_NAME_COLUMNS = [
    "number", "family", "genus", "epithet", "infraspecific", "author",
    "identification_qualifier", "name_raw", "name_normalized", "parse_status",
]
_FLAG_COLUMNS = ["measurement_status", "needs_review"]


class InventorySheet(NamedTuple):
    staging_table: str
    clean_table: str
    sql_path: Path
    output_columns: list[str]
    # A query da aba traz as colunas da soma de controle da linha de totais (só a Atualizada)
    has_control_sum: bool = False


STEMS = InventorySheet(
    config.STG_ARBORETUM_INVENTORY_STEMS_TABLE,
    config.CLN_ARBORETUM_INVENTORY_STEMS_TABLE,
    Path(__file__).with_name("clean_arboretum_inventory_stems.sql"),
    [
        *_LINEAGE_COLUMNS, *_NAME_COLUMNS,
        "vernacular_name", "gps_point", "flower", "fruit",
        "gbh", "gbh_1", "gbh_2", "gbh_3", "gbh_4", "gbh_5", "gbh_6", "gbh_7",
        "bole_height", "total_height", "remark",
        *_FLAG_COLUMNS,
    ],
)

FIELD = InventorySheet(
    config.STG_ARBORETUM_INVENTORY_FIELD_TABLE,
    config.CLN_ARBORETUM_INVENTORY_FIELD_TABLE,
    Path(__file__).with_name("clean_arboretum_inventory_field.sql"),
    [
        *_LINEAGE_COLUMNS, *_NAME_COLUMNS,
        "vernacular_name", "gps_point", "latitude", "longitude", "flower", "fruit",
        "gbh_cm", "dbh_cm", "bole_height_m", "total_height_m", "registration_number",
        *_FLAG_COLUMNS,
    ],
)

UPDATED = InventorySheet(
    config.STG_ARBORETUM_INVENTORY_UPDATED_TABLE,
    config.CLN_ARBORETUM_INVENTORY_UPDATED_TABLE,
    Path(__file__).with_name("clean_arboretum_inventory_updated.sql"),
    [
        *_LINEAGE_COLUMNS, *_NAME_COLUMNS,
        "vernacular_name", "gps_point", "flower", "fruit",
        "gbh", "bole_height", "total_height", "remark",
        *_FLAG_COLUMNS,
    ],
    has_control_sum=True,
)

SHEETS = [STEMS, FIELD, UPDATED]


def create_staging_view(con: duckdb.DuckDBPyConnection, sheet: InventorySheet) -> None:
    """Expõe o staging da aba, na ordem da planilha, como a view lida pela query do clean."""
    read_table(
        con, sheet.staging_table, order_by=config.ARBORETUM_INVENTORY_SOURCE_ORDER
    ).create_view(config.DUCKDB_STAGING_ALIAS)


def _status_placeholders() -> dict[str, str]:
    return {
        "status_ok": sql_support.sql_literal(config.MEASUREMENT_STATUS_OK),
        "status_invalid_number": sql_support.sql_literal(config.MEASUREMENT_STATUS_INVALID_NUMBER),
        "status_excel_date_serial": sql_support.sql_literal(config.MEASUREMENT_STATUS_EXCEL_DATE_SERIAL),
    }


def _measures_sql() -> str:
    return MEASURES_SQL_PATH.read_text(encoding="utf-8").format(
        measure_macro=MEASURE_MACRO,
        measurement_status_macro=MEASUREMENT_STATUS_MACRO,
        **_status_placeholders(),
    )


def _full_query(sheet: InventorySheet) -> str:
    # A query e o comentário-resumo dela estão no .sql da aba; aqui só entram os nomes do
    # config.py, os nomes das funções e macros registradas no DuckDB e os valores de status
    return sheet.sql_path.read_text(encoding="utf-8").format(
        **sql_support.source_placeholders(),
        staging_order=sql_support.staging_order_sql(config.ARBORETUM_INVENTORY_SOURCE_ORDER),
        name_function=duckdb_parsers.SCIENTIFIC_NAME_FUNCTION,
        measure=MEASURE_MACRO,
        measurement_status=MEASUREMENT_STATUS_MACRO,
        height_serial_min=int(config.ARBORETUM_INVENTORY_HEIGHT_EXCEL_SERIAL_MIN),
        dead_tree_marker=sql_support.sql_literal(config.ARBORETUM_INVENTORY_DEAD_TREE_MARKER),
        status_total_row=sql_support.sql_literal(config.PARSE_STATUS_TOTAL_ROW),
        status_dead_tree=sql_support.sql_literal(config.PARSE_STATUS_DEAD_TREE),
        status_extra_stem=sql_support.sql_literal(config.PARSE_STATUS_EXTRA_STEM),
        status_morphospecies=sql_support.sql_literal(config.PARSE_STATUS_MORPHOSPECIES),
        status_measurement_ok=sql_support.sql_literal(config.MEASUREMENT_STATUS_OK),
        accepted_statuses=", ".join(sql_support.sql_literal(s) for s in ACCEPTED_PARSE_STATUSES),
    )


def _clean_query(sheet: InventorySheet) -> str:
    columns = ", ".join(sheet.output_columns)
    return f"SELECT {columns}, CURRENT_TIMESTAMP AS _cleaned_at FROM ({_full_query(sheet)}) ORDER BY rn"


def _log_control_sum(con: duckdb.DuckDBPyConnection, sheet: InventorySheet) -> None:
    # Registra, por aba, se a soma de controle da linha de totais conferiu, como em Citações
    # (ADR-0012). Só filtra e imprime: a soma e o flag is_total_row vêm da query.
    full = _full_query(sheet)
    origin = f"{config.SOURCE_FILE_COL}, {config.SOURCE_SHEET_COL}"
    # abas na ordem em que aparecem na planilha; a aba é identificada pelo par (arquivo, aba)
    sheets = con.execute(
        f"SELECT {origin} FROM ({full}) GROUP BY {origin} ORDER BY min(rn)"
    ).fetchall()
    candidates = con.execute(
        f"SELECT {origin}, {config.SOURCE_ROW_COL}, remark_value, previous_remark_sum, "
        f"previous_remark_count, is_total_row, parse_status FROM ({full}) WHERE is_remark_only ORDER BY rn"
    ).fetchall()
    for source_file, sheet_name in sheets:
        rows = [row for row in candidates if row[:2] == (source_file, sheet_name)]
        if not rows:
            print(f"[clean_arboretum_inventory] aba '{sheet_name}': sem linha de totais.")
            continue
        for _, _, row_number, found, expected, previous_count, is_total_row, parse_status in rows:
            if is_total_row:
                print(
                    f"[clean_arboretum_inventory] aba '{sheet_name}' linha {row_number}: "
                    f"soma de controle conferiu ({found:g} == {expected:g})."
                )
            elif previous_count == 0:
                print(
                    f"[clean_arboretum_inventory] aba '{sheet_name}' linha {row_number}: "
                    f"nenhuma Observação numérica antes dela, não há soma a conferir (achei {found:g}); "
                    f"mantida como {parse_status}."
                )
            else:
                print(
                    f"[clean_arboretum_inventory] aba '{sheet_name}' linha {row_number}: "
                    f"soma de controle NÃO conferiu (esperado {expected:g}, achei {found:g}); "
                    f"mantida como {parse_status}."
                )


def _prepare(con: duckdb.DuckDBPyConnection, sheet: InventorySheet) -> str:
    """Registra o parser, cria as macros, registra o log da soma de controle (se a aba
    tiver linha de totais) e devolve a query do clean da aba.

    Comum a transform() e clean_inventory(), para os testes exercitarem o mesmo
    caminho do pipeline.
    """
    duckdb_parsers.register_scientific_name_parser(con)
    con.execute(_measures_sql())
    if sheet.has_control_sum:
        _log_control_sum(con, sheet)
    return _clean_query(sheet)


def transform(con: duckdb.DuckDBPyConnection, sheet: InventorySheet) -> duckdb.DuckDBPyRelation:
    """Clean de uma aba sobre a view config.DUCKDB_STAGING_ALIAS já registrada em con."""
    return con.sql(_prepare(con, sheet))


def clean_inventory() -> None:
    with postgres_duckdb() as con:
        for sheet in SHEETS:
            create_staging_view(con, sheet)
            # Passa o texto da query, e não transform(con): a relação do con.sql() é
            # preguiçosa e não deve ser consumida dentro da transação do replace_table
            replace_table(con, sheet.clean_table, _prepare(con, sheet))
            count = read_table(con, sheet.clean_table).aggregate("count(*)").fetchone()[0]
            print(f"[clean_arboretum_inventory] {sheet.clean_table}: {count} linhas carregadas.")


if __name__ == "__main__":
    clean_inventory()
