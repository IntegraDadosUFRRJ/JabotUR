"""Clean das três abas do Inventário do arboreto, sobre staging sintético num DuckDB em
memória (mesmo padrão de test_clean_specimens_flags) e sobre as queries reais do staging.

Nenhum teste fixa contagem: as invariantes são staging = clean, linha a linha, e status por caso.
"""

import contextlib
import io
import re
import unittest

import duckdb

import scripts.config as config
from scripts.clean import clean_arboretum_inventory
from scripts.staging import stage_arboretum_inventory

FILES_SKIP_REASON = (
    None
    if config.ARBORETUM_INVENTORY_XLSX_PATH.exists()
    else f"planilha do inventário ausente: {config.ARBORETUM_INVENTORY_XLSX_PATH}"
)

_LINEAGE = [config.SOURCE_FILE_COL, config.SOURCE_SHEET_COL, config.SOURCE_ROW_COL]

STAGING_COLUMNS = {
    clean_arboretum_inventory.STEMS.clean_table:
        _LINEAGE + list(config.ARBORETUM_INVENTORY_STEMS_COLUMN_MAP.values()),
    clean_arboretum_inventory.FIELD.clean_table:
        _LINEAGE + list(config.ARBORETUM_INVENTORY_FIELD_COLUMN_MAP.values()),
    clean_arboretum_inventory.UPDATED.clean_table:
        _LINEAGE + list(config.ARBORETUM_INVENTORY_UPDATED_COLUMN_MAP.values()),
}


def _row(sheet, source_row, source_file="teste.xlsx", sheet_name="Aba", **values):
    """Linha no formato do staging (tudo texto); colunas não informadas ficam NULL."""
    columns = STAGING_COLUMNS[sheet.clean_table]
    unknown = set(values) - set(columns)
    if unknown:
        raise ValueError(f"colunas fora do staging da aba: {sorted(unknown)}")
    lineage = {
        config.SOURCE_FILE_COL: source_file,
        config.SOURCE_SHEET_COL: sheet_name,
        config.SOURCE_ROW_COL: str(source_row),
    }
    return tuple({**lineage, **values}.get(col) for col in columns)


def _clean(con, sheet):
    result = clean_arboretum_inventory.transform(con, sheet)
    # _cleaned_at é o horário da execução: fica fora da comparação
    projected = result.project(", ".join(f'"{col}"' for col in result.columns if col != "_cleaned_at"))
    return [dict(zip(projected.columns, row)) for row in projected.fetchall()]


def _transform_rows(sheet, rows):
    # A tabela ocupa o lugar da view do staging, que no pipeline vem do Postgres
    con = duckdb.connect()
    try:
        columns = STAGING_COLUMNS[sheet.clean_table]
        column_defs = ", ".join(f'"{col}" VARCHAR' for col in columns)
        con.execute(f"CREATE TABLE {config.DUCKDB_STAGING_ALIAS} ({column_defs})")
        placeholders = ", ".join("?" for _ in columns)
        con.executemany(f"INSERT INTO {config.DUCKDB_STAGING_ALIAS} VALUES ({placeholders})", rows)
        return _clean(con, sheet)
    finally:
        con.close()


def _by_row(out):
    return {row[config.SOURCE_ROW_COL]: row for row in out}


def _source_keys(out):
    return {tuple(str(row[col]) for col in _LINEAGE) for row in out}


STEMS = clean_arboretum_inventory.STEMS
FIELD = clean_arboretum_inventory.FIELD
UPDATED = clean_arboretum_inventory.UPDATED
SERIAL = str(config.ARBORETUM_INVENTORY_HEIGHT_EXCEL_SERIAL_MIN + 35053)


def _stems_rows():
    return [
        _row(STEMS, 10, number="304", family="Fabaceae", genus="Senna", epithet="multijuga", gbh="12"),
        _row(STEMS, 2, number="304", family="Bignoniaceae", genus="Handroanthus", epithet="impetiginosus",
             gbh="5.5", gbh_1="1,5", gbh_2="", gbh_3=None),
        _row(STEMS, 3, number="59", family="Morta", genus="Morta", vernacular_name="Morta", gbh="20"),
        _row(STEMS, 4, number="60", family="Rubiaceae ", genus=" Calycophyllum ", epithet=" spruceanum "),
        _row(STEMS, 5, number="61", family="Fabaceae", genus="Anadenanthera ", epithet="colubrina var. cebil"),
        _row(STEMS, 6, number="62", family="Fabaceae", genus="Inga", epithet="vera", total_height="5,,4"),
        _row(STEMS, 7, number="63", family="Fabaceae", genus="Inga", epithet="vera", bole_height=SERIAL),
        _row(STEMS, 8, number="64", family="Fabaceae", genus="Inga", epithet="vera", gbh=SERIAL),
        _row(STEMS, 9, number="65", family="Rubiaceae", genus="CF Tocoyena"),
    ]


def _field_rows():
    return [
        _row(FIELD, 2, number="11", genus="Inga", epithet="vera", latitude="-22.766794", longitude="-43.69431",
             total_height_m="5,4", registration_number=" 462601 "),
        _row(FIELD, 3, number="12", genus="Inga", epithet="vera", latitude="-22,766794", longitude="-43,69431",
             registration_number=""),
        _row(FIELD, 4, number="13", genus="Inga", epithet="vera", latitude="abc", longitude="-43.69431",
             registration_number="   "),
        _row(FIELD, 5, number="14", genus="Inga", epithet="vera", total_height_m="5,,4"),
        _row(FIELD, 6, number="15", genus="Inga", epithet="vera", bole_height_m=SERIAL),
        _row(FIELD, 7, number="16", genus="Inga", epithet="vera", registration_number="0123"),
    ]


def _updated_rows():
    return [
        _row(UPDATED, 2, number="70", family="Fabaceae", genus="Inga", epithet="vera", gbh="30", remark="1"),
        _row(UPDATED, 3, gbh="12"),
        _row(UPDATED, 4, number="67", family="Morta", vernacular_name="Morta", gbh="120"),
        _row(UPDATED, 5, number="59", vernacular_name="morta", gbh="137", remark="1"),
        _row(UPDATED, 6, number="71", family="Fabaceae", genus="Inga", epithet="vera", gbh="22",
             total_height=SERIAL),
        _row(UPDATED, 7, remark="2"),
    ]


class NoRowDroppedTests(unittest.TestCase):
    def test_synthetic_rows_are_kept(self):
        for sheet, rows in ((STEMS, _stems_rows()), (FIELD, _field_rows()), (UPDATED, _updated_rows())):
            with self.subTest(sheet=sheet.clean_table):
                out = _transform_rows(sheet, rows)
                self.assertEqual(len(out), len(rows))
                self.assertEqual(
                    {row[config.SOURCE_ROW_COL] for row in out},
                    {row[STAGING_COLUMNS[sheet.clean_table].index(config.SOURCE_ROW_COL)] for row in rows},
                )

    def test_rows_follow_numeric_source_row(self):
        # sem o CAST, "10" ordenaria antes de "2"
        out = _transform_rows(STEMS, _stems_rows())
        self.assertEqual([row[config.SOURCE_ROW_COL] for row in out], [str(n) for n in range(2, 11)])

    def test_shuffled_input_gives_same_clean(self):
        for sheet, rows in ((STEMS, _stems_rows()), (FIELD, _field_rows()), (UPDATED, _updated_rows())):
            with self.subTest(sheet=sheet.clean_table):
                expected = _transform_rows(sheet, rows)
                actual = _transform_rows(sheet, list(reversed(rows[1:])) + rows[:1])
                self.assertEqual(actual, expected)

    def test_clean_writes_only_the_declared_columns(self):
        # As colunas da soma de controle saem da query para o log, mas não entram na tabela
        for sheet, rows in ((STEMS, _stems_rows()), (FIELD, _field_rows()), (UPDATED, _updated_rows())):
            with self.subTest(sheet=sheet.clean_table):
                con = duckdb.connect()
                try:
                    columns = STAGING_COLUMNS[sheet.clean_table]
                    column_defs = ", ".join(f'"{col}" VARCHAR' for col in columns)
                    con.execute(f"CREATE TABLE {config.DUCKDB_STAGING_ALIAS} ({column_defs})")
                    placeholders = ", ".join("?" for _ in columns)
                    con.executemany(f"INSERT INTO {config.DUCKDB_STAGING_ALIAS} VALUES ({placeholders})", rows)
                    result_columns = clean_arboretum_inventory.transform(con, sheet).columns
                finally:
                    con.close()
                self.assertEqual(result_columns, [*sheet.output_columns, "_cleaned_at"])

    def test_control_sum_log_separates_files_with_the_same_sheet(self):
        rows = _updated_rows() + [
            _row(UPDATED, 2, source_file="outro.xlsx", number="80", genus="Inga", epithet="vera", gbh="10"),
        ]
        log = io.StringIO()
        with contextlib.redirect_stdout(log):
            _transform_rows(UPDATED, rows)
        self.assertEqual(log.getvalue().count("soma de controle conferiu"), 1)
        self.assertIn("aba 'Aba': sem linha de totais.", log.getvalue())

    def test_rows_of_different_files_and_sheets_do_not_mix(self):
        rows = [
            _row(STEMS, 10, source_file="a.xlsx", genus="Inga", epithet="vera"),
            _row(STEMS, 2, source_file="b.xlsx", genus="Inga", epithet="vera"),
            _row(STEMS, 3, source_file="a.xlsx", sheet_name="Outra", genus="Inga", epithet="vera"),
            _row(STEMS, 9, source_file="a.xlsx", genus="Inga", epithet="vera"),
        ]
        out = _transform_rows(STEMS, rows)
        keys = [
            tuple(int(row[col]) if col == config.SOURCE_ROW_COL else row[col]
                  for col in config.ARBORETUM_INVENTORY_SOURCE_ORDER)
            for row in out
        ]
        self.assertEqual(keys, sorted(keys))


@unittest.skipUnless(FILES_SKIP_REASON is None, FILES_SKIP_REASON or "")
class RealStagingTests(unittest.TestCase):
    """Queries reais do staging, num DuckDB em memória: o clean mantém cada linha da planilha."""

    def test_clean_keeps_every_staged_row(self):
        queries = [
            (STEMS, stage_arboretum_inventory.stems_query()),
            (FIELD, stage_arboretum_inventory.field_query()),
            (UPDATED, stage_arboretum_inventory.updated_query()),
        ]
        for sheet, query in queries:
            with self.subTest(sheet=sheet.clean_table):
                con = duckdb.connect()
                try:
                    con.execute("LOAD excel")
                    con.execute(f"CREATE TABLE {config.DUCKDB_STAGING_ALIAS} AS {query}")
                    staged = {
                        tuple(str(value) for value in row)
                        for row in con.execute(
                            f"SELECT {', '.join(_LINEAGE)} FROM {config.DUCKDB_STAGING_ALIAS}"
                        ).fetchall()
                    }
                    out = _clean(con, sheet)
                finally:
                    con.close()
                self.assertTrue(staged)
                self.assertEqual(len(out), len(staged))
                self.assertEqual(_source_keys(out), staged)
                self.assertNotIn(None, {row["parse_status"] for row in out})
                self.assertNotIn(None, {row["needs_review"] for row in out})

    def test_field_registration_number_is_the_staged_text(self):
        # Toda árvore da tabela_campo tem lacre só com dígitos, e o clean só tira os espaços
        # das pontas do lacre do staging (a igualdade com a planilha é testada no staging)
        con = duckdb.connect()
        try:
            con.execute("LOAD excel")
            con.execute(f"CREATE TABLE {config.DUCKDB_STAGING_ALIAS} AS {stage_arboretum_inventory.field_query()}")
            staged = {
                tuple(str(value) for value in row[:-1]): (row[-1] or "").strip() or None
                for row in con.execute(
                    f"SELECT {', '.join(_LINEAGE)}, registration_number FROM {config.DUCKDB_STAGING_ALIAS}"
                ).fetchall()
            }
            out = _clean(con, FIELD)
        finally:
            con.close()
        cleaned = {tuple(str(row[col]) for col in _LINEAGE): row["registration_number"] for row in out}
        self.assertTrue(cleaned)
        self.assertEqual(cleaned, staged)
        self.assertEqual([v for v in cleaned.values() if v is None or not re.fullmatch(r"\d+", v)], [])


class MeasureFormatTests(unittest.TestCase):
    def setUp(self):
        self.stems = _by_row(_transform_rows(STEMS, _stems_rows()))
        self.field = _by_row(_transform_rows(FIELD, _field_rows()))
        self.updated = _by_row(_transform_rows(UPDATED, _updated_rows()))

    def test_integer_dot_and_comma_become_the_same_number_type(self):
        row = self.stems["2"]
        self.assertEqual((row["gbh"], row["gbh_1"]), (5.5, 1.5))
        self.assertEqual(self.stems["10"]["gbh"], 12.0)
        self.assertEqual(self.field["2"]["total_height_m"], 5.4)
        self.assertEqual(row["measurement_status"], config.MEASUREMENT_STATUS_OK)
        self.assertFalse(row["needs_review"])

    def test_empty_measure_is_null_without_review(self):
        row = self.stems["2"]
        self.assertIsNone(row["gbh_2"])
        self.assertIsNone(row["gbh_3"])
        self.assertFalse(row["needs_review"])

    def test_invalid_number_is_null_and_needs_review(self):
        for row, column in ((self.stems["6"], "total_height"), (self.field["5"], "total_height_m")):
            with self.subTest(column=column):
                self.assertIsNone(row[column])
                self.assertEqual(row["measurement_status"], config.MEASUREMENT_STATUS_INVALID_NUMBER)
                self.assertTrue(row["needs_review"])
                # o problema é da medida, não do nome
                self.assertEqual(row["parse_status"], config.PARSE_STATUS_OK)

    def test_excel_date_serial_in_height_is_null_and_needs_review(self):
        for row, column in (
            (self.stems["7"], "bole_height"),
            (self.field["6"], "bole_height_m"),
            (self.updated["6"], "total_height"),
        ):
            with self.subTest(column=column):
                self.assertIsNone(row[column])
                self.assertEqual(row["measurement_status"], config.MEASUREMENT_STATUS_EXCEL_DATE_SERIAL)
                self.assertTrue(row["needs_review"])

    def test_large_value_outside_height_columns_is_not_a_serial(self):
        row = self.stems["8"]
        self.assertEqual(row["gbh"], float(SERIAL))
        self.assertEqual(row["measurement_status"], config.MEASUREMENT_STATUS_OK)

    def test_coordinates_become_numbers(self):
        self.assertEqual((self.field["2"]["latitude"], self.field["2"]["longitude"]), (-22.766794, -43.69431))
        self.assertEqual((self.field["3"]["latitude"], self.field["3"]["longitude"]), (-22.766794, -43.69431))
        self.assertFalse(self.field["3"]["needs_review"])

    def test_invalid_coordinate_is_null_and_needs_review(self):
        row = self.field["4"]
        self.assertIsNone(row["latitude"])
        self.assertEqual(row["measurement_status"], config.MEASUREMENT_STATUS_INVALID_NUMBER)
        self.assertTrue(row["needs_review"])


class RegistrationNumberTests(unittest.TestCase):
    """O lacre da tabela_campo só passa pelo trim: fica texto, com zero à esquerda, e não
    vai para o needs_review."""

    def setUp(self):
        self.field = _by_row(_transform_rows(FIELD, _field_rows()))

    def test_registration_number_is_trimmed_text(self):
        self.assertEqual(self.field["2"]["registration_number"], "462601")
        self.assertEqual(self.field["7"]["registration_number"], "0123")

    def test_empty_registration_number_is_null(self):
        self.assertIsNone(self.field["3"]["registration_number"])
        self.assertIsNone(self.field["4"]["registration_number"])

    def test_registration_number_does_not_flag_the_row(self):
        self.assertEqual([self.field[key]["needs_review"] for key in ("2", "3", "7")], [False, False, False])


class NameAndStatusTests(unittest.TestCase):
    def setUp(self):
        self.stems = _by_row(_transform_rows(STEMS, _stems_rows()))
        self.updated = _by_row(_transform_rows(UPDATED, _updated_rows()))

    def test_name_with_spaces_at_the_ends(self):
        row = self.stems["4"]
        self.assertEqual((row["genus"], row["epithet"], row["family"]), ("Calycophyllum", "spruceanum", "Rubiaceae"))
        self.assertEqual(row["parse_status"], config.PARSE_STATUS_OK)
        self.assertFalse(row["needs_review"])

    def test_infraspecific_in_epithet_column(self):
        row = self.stems["5"]
        self.assertEqual((row["genus"], row["epithet"], row["infraspecific"]), ("Anadenanthera", "colubrina", "var. cebil"))

    def test_morphospecies_name_goes_to_epithet(self):
        # Como em Citações e Espécimes: sem gênero, com o nome normalizado no epíteto, para
        # a carga criar a espécie com o sufixo de origem (ADR-0003)
        for sheet in (STEMS, FIELD, UPDATED):
            with self.subTest(sheet=sheet.clean_table):
                row = _by_row(_transform_rows(sheet, [
                    _row(sheet, 2, number="80", family="Fabaceae", genus="Morfo-Espécie", epithet="1"),
                ]))["2"]
                self.assertEqual(row["parse_status"], config.PARSE_STATUS_MORPHOSPECIES)
                self.assertIsNone(row["genus"])
                self.assertIsNotNone(row["name_normalized"])
                self.assertEqual(row["epithet"], row["name_normalized"])
                self.assertFalse(row["needs_review"])

    def test_dead_tree_has_no_species_and_needs_no_review(self):
        for row in (self.stems["3"], self.updated["4"], self.updated["5"]):
            with self.subTest(row=row[config.SOURCE_ROW_COL]):
                self.assertEqual(row["parse_status"], config.PARSE_STATUS_DEAD_TREE)
                self.assertEqual(
                    (row["family"], row["genus"], row["epithet"], row["name_normalized"]), (None, None, None, None)
                )
                self.assertFalse(row["needs_review"])
                # as medidas da árvore morta continuam
                self.assertIsNotNone(row["gbh"])

    def test_dead_tree_keeps_the_raw_marker(self):
        # O marcador não vira nome normalizado, mas o que veio da planilha fica em name_raw
        self.assertEqual(self.stems["3"]["name_raw"], "Morta")

    def test_dead_tree_with_more_text_drops_every_parsed_name_field(self):
        # Com texto depois do marcador, o parser tira epíteto, qualificador, infraespecífico e
        # autor de "Morta cf. seca var. baixa Mart."; nada disso é nome, então nada fica
        row = _by_row(_transform_rows(STEMS, [
            _row(STEMS, 2, number="59", family="Morta", genus="Morta", epithet="cf. seca var. baixa Mart.", gbh="20"),
        ]))["2"]
        self.assertEqual(row["parse_status"], config.PARSE_STATUS_DEAD_TREE)
        parsed = ("family", "genus", "epithet", "infraspecific", "author", "identification_qualifier", "name_normalized")
        self.assertEqual({col: row[col] for col in parsed}, dict.fromkeys(parsed))
        self.assertEqual(row["name_raw"], "Morta cf. seca var. baixa Mart.")
        self.assertFalse(row["needs_review"])

    def test_unparseable_name_needs_review(self):
        row = self.stems["9"]
        self.assertEqual(row["parse_status"], config.PARSE_STATUS_UNPARSEABLE)
        self.assertTrue(row["needs_review"])

    def test_extra_stem_is_kept_without_fill_down(self):
        row = self.updated["3"]
        self.assertEqual(row["parse_status"], config.PARSE_STATUS_EXTRA_STEM)
        self.assertEqual((row["number"], row["genus"], row["epithet"]), (None, None, None))
        self.assertEqual(row["gbh"], 12.0)
        self.assertFalse(row["needs_review"])

    def test_total_row_matching_the_remark_sum(self):
        row = self.updated["7"]
        self.assertEqual(row["parse_status"], config.PARSE_STATUS_TOTAL_ROW)
        self.assertEqual(row["remark"], "2")
        self.assertFalse(row["needs_review"])

    def test_remark_only_row_not_matching_the_sum_needs_review(self):
        rows = _updated_rows()[:-1] + [_row(UPDATED, 7, remark="3")]
        row = _by_row(_transform_rows(UPDATED, rows))["7"]
        self.assertEqual(row["parse_status"], config.PARSE_STATUS_UNPARSEABLE)
        self.assertTrue(row["needs_review"])

    def test_control_sum_is_logged(self):
        log = io.StringIO()
        with contextlib.redirect_stdout(log):
            _transform_rows(UPDATED, _updated_rows())
        self.assertIn("aba 'Aba' linha 7: soma de controle conferiu (2 == 2).", log.getvalue())

    def test_control_sum_mismatch_is_logged(self):
        rows = _updated_rows()[:-1] + [_row(UPDATED, 7, remark="3")]
        log = io.StringIO()
        with contextlib.redirect_stdout(log):
            _transform_rows(UPDATED, rows)
        self.assertIn(
            f"aba 'Aba' linha 7: soma de controle NÃO conferiu (esperado 2, achei 3); "
            f"mantida como {config.PARSE_STATUS_UNPARSEABLE}.",
            log.getvalue(),
        )

    def test_zero_remark_before_any_numeric_remark_is_not_a_total_row(self):
        # A soma vazia vale 0: sem a exigência de um remark numérico anterior, este '0' no
        # topo da aba passaria por linha de totais
        rows = [
            _row(UPDATED, 2, remark="0"),
            _row(UPDATED, 3, number="70", genus="Inga", epithet="vera", gbh="30", remark="1"),
            _row(UPDATED, 4, number="71", genus="Inga", epithet="vera", gbh="22", remark="1"),
            _row(UPDATED, 5, remark="2"),
        ]
        log = io.StringIO()
        with contextlib.redirect_stdout(log):
            out = _by_row(_transform_rows(UPDATED, rows))
        self.assertEqual(len(out), len(rows))
        row = out["2"]
        self.assertEqual(row["remark"], "0")
        self.assertEqual(row["parse_status"], config.PARSE_STATUS_UNPARSEABLE)
        self.assertTrue(row["needs_review"])
        self.assertIn(
            f"aba 'Aba' linha 2: nenhuma Observação numérica antes dela, não há soma a conferir "
            f"(achei 0); mantida como {config.PARSE_STATUS_UNPARSEABLE}.",
            log.getvalue(),
        )
        # a linha de totais de verdade, depois de remarks numéricos, continua total_row
        self.assertEqual(out["5"]["parse_status"], config.PARSE_STATUS_TOTAL_ROW)
        self.assertFalse(out["5"]["needs_review"])

    def test_sheet_without_total_row_is_logged(self):
        log = io.StringIO()
        with contextlib.redirect_stdout(log):
            _transform_rows(UPDATED, _updated_rows()[:-1])
        self.assertIn("aba 'Aba': sem linha de totais.", log.getvalue())

    def test_repeated_number_is_neither_flagged_nor_deduplicated(self):
        rows = [row for row in self.stems.values() if row["number"] == "304"]
        self.assertEqual(len(rows), 2)
        self.assertEqual([row["needs_review"] for row in rows], [False, False])

    def test_needs_review_only_where_there_is_a_problem(self):
        flagged = {key for key, row in self.stems.items() if row["needs_review"]}
        self.assertEqual(flagged, {"6", "7", "9"})
        flagged = {key for key, row in self.updated.items() if row["needs_review"]}
        self.assertEqual(flagged, {"6"})


if __name__ == "__main__":
    unittest.main()
