"""Funções de linhagem compartilhadas pelos loads (scripts/load/lineage.py).

Roda sempre, sem banco: a leitura das tabelas existentes é substituída por mock.
"""

import unittest
from unittest import mock

import scripts.config as config
from scripts.load import lineage, load_arboretum_citations, load_arboretum_specimens, taxonomy

FILE = "teste.xlsx"


class LineageRowsTest(unittest.TestCase):
    def test_new_ids_follow_key_order(self):
        keys = [(FILE, "B", 9), (FILE, "A", 2), (FILE, "A", 3)]
        rows, ids = lineage.build_lineage_rows({}, keys)
        self.assertEqual([row["id"] for row in rows], [1, 2, 3])
        self.assertEqual(
            [(row["origin_file"], row["origin_sheet"], row["origin_row"]) for row in rows], keys
        )
        self.assertEqual(ids, {keys[0]: 1, keys[1]: 2, keys[2]: 3})

    def test_existing_origin_keeps_its_id_and_new_ones_come_after_max(self):
        existing = {(FILE, "A", 2): 7, (FILE, None, 4): 3}
        rows, ids = lineage.build_lineage_rows(existing, [(FILE, "A", 5), (FILE, "A", 2)])
        self.assertEqual(rows, [
            {"id": 8, "origin_file": FILE, "origin_sheet": "A", "origin_row": 5},
            {"id": 7, "origin_file": FILE, "origin_sheet": "A", "origin_row": 2},
        ])
        self.assertEqual(ids[(FILE, None, 4)], 3)

    def test_returns_only_rows_of_this_load(self):
        # a linhagem de outra fonte não é regravada por este load
        existing = {(FILE, None, 4): 1}
        rows, _ = lineage.build_lineage_rows(existing, [(FILE, "A", 2)])
        self.assertEqual([row["id"] for row in rows], [2])

    def test_repeated_key_gives_one_row(self):
        rows, _ = lineage.build_lineage_rows({}, [(FILE, "A", 2), (FILE, "A", 2)])
        self.assertEqual(len(rows), 1)

    def test_null_and_named_sheet_are_different_origins(self):
        spp = lineage.origin_key(FILE, None, 5)
        specimens = lineage.origin_key(FILE, "A", 5)
        self.assertNotEqual(spp, specimens)
        _, ids = lineage.build_lineage_rows({}, [spp, specimens])
        self.assertEqual(ids, {spp: 1, specimens: 2})


class BridgeTest(unittest.TestCase):
    def test_bridge_rows_link_fact_to_lineage(self):
        links = [((FILE, "A", 2), 10), ((FILE, "A", 3), 11)]
        lineage_ids = {(FILE, "A", 2): 5, (FILE, "A", 3): 6}
        self.assertEqual(
            lineage.build_bridge_rows("id_occurrence", links, lineage_ids),
            [{"id_occurrence": 10, "id_lineage": 5}, {"id_occurrence": 11, "id_lineage": 6}],
        )

    def test_fact_ids_by_origin_only_for_linked_origins(self):
        lineage_ids = {(FILE, "A", 2): 5, (FILE, None, 2): 6}
        # a origem 6 é de outra ponte (outro fato) e não entra
        self.assertEqual(lineage.fact_ids_by_origin(lineage_ids, {5: 10}), {(FILE, "A", 2): 10})

    def test_loads_read_lineage_and_bridge(self):
        stored = {
            config.TB_LINEAGE: [
                {"id": 1, "origin_file": FILE, "origin_sheet": None, "origin_row": 2},
                {"id": 2, "origin_file": FILE, "origin_sheet": "A", "origin_row": 2},
            ],
            config.TB_OCCURRENCE_LINEAGE: [{"id_occurrence": 30, "id_lineage": 2}],
        }
        with mock.patch.object(
            taxonomy, "_load_existing_rows", side_effect=lambda _, table, **kwargs: stored[table]
        ) as fake_load:
            lineage_ids = lineage.load_lineage_ids(mock.Mock())
            by_lineage = lineage.load_fact_ids_by_lineage(
                mock.Mock(), config.TB_OCCURRENCE_LINEAGE, "id_occurrence"
            )
        self.assertEqual(lineage_ids, {(FILE, None, 2): 1, (FILE, "A", 2): 2})
        self.assertEqual(by_lineage, {2: 30})
        # As duas leituras passam pelo mesmo mock; as chamadas mostram qual tabela cada
        # uma pediu e que só a ponte (sem id) leva ordem própria
        self.assertEqual(fake_load.call_args_list, [
            mock.call(mock.ANY, config.TB_LINEAGE),
            mock.call(mock.ANY, config.TB_OCCURRENCE_LINEAGE, order_by=["id_occurrence", "id_lineage"]),
        ])

    def test_missing_bridge_reads_as_empty(self):
        with mock.patch.object(taxonomy, "read_rows", side_effect=LookupError):
            by_lineage = lineage.load_fact_ids_by_lineage(
                mock.Mock(), config.TB_OCCURRENCE_LINEAGE, "id_occurrence"
            )
        self.assertEqual(by_lineage, {})


class OriginSuffixTest(unittest.TestCase):
    def test_suffix_matches_previous_format(self):
        # O texto entra na chave da espécie: tem de ser idêntico ao f-string que o load usava
        for sheet, row in (("A", 3), ("Espécimes", 10), ("Aba com espaço", 1234)):
            with self.subTest(sheet=sheet, row=row):
                self.assertEqual(lineage.origin_suffix(sheet, row), f" [{sheet}#{row}]")

    def test_loaders_append_suffix_in_sheet_row_order(self):
        # Pelo prepare() dos dois loads: aba e linha não podem sair trocadas
        row = {
            config.SOURCE_FILE_COL: FILE,
            config.SOURCE_SHEET_COL: "Espécimes",
            config.SOURCE_ROW_COL: 10,
            "epithet": "Morfo-Espécie 1",
            "reconcile_across_sources": False,
            "parse_status": config.PARSE_STATUS_MORPHOSPECIES,
        }
        for loader in (load_arboretum_citations, load_arboretum_specimens):
            with self.subTest(loader=loader.__name__):
                self.assertEqual(loader.prepare([row])[0]["epithet"], "Morfo-Espécie 1 [Espécimes#10]")


if __name__ == "__main__":
    unittest.main()
