"""Consolidação da árvore do Inventário (scripts/load/inventory_trees.py).

Os testes sem banco usam linhas sintéticas, uma regra por teste. Os com banco rodam o
pipeline no banco de teste e conferem invariantes sobre as cln_* reais, sem número fixo:
    POSTGRES_DB=jabotur_test python -m unittest tests.test_inventory_trees -v
"""

import contextlib
import io
import unittest
from collections import Counter

import scripts.config as config
from scripts.db import db_utils
from scripts.load import inventory_trees
from scripts.load.inventory_trees import consolidate_trees
from tests import db_test_support

FILE = "inventario.xlsx"
F_SHEET = config.ARBORETUM_INVENTORY_FIELD_SHEET_NAME
U_SHEET = config.ARBORETUM_INVENTORY_UPDATED_SHEET_NAME
S_SHEET = config.ARBORETUM_INVENTORY_STEMS_SHEET_NAME

NAME_DEFAULTS = {
    "family": "Bignoniaceae", "genus": "Tabebuia", "epithet": "roseoalba", "infraspecific": None,
    "author": None, "identification_qualifier": None,
    "name_normalized": "Tabebuia roseoalba", "parse_status": config.PARSE_STATUS_OK,
}
NO_NAME = {column: None for column in NAME_DEFAULTS}
DEAD = {**NO_NAME, "parse_status": config.PARSE_STATUS_DEAD_TREE}
EXTRA_STEM = {**NO_NAME, "parse_status": config.PARSE_STATUS_EXTRA_STEM}
TOTAL_ROW = {**NO_NAME, "parse_status": config.PARSE_STATUS_TOTAL_ROW}


def _row(sheet, source_row, number, gps_point, **values) -> dict:
    return {
        config.SOURCE_FILE_COL: FILE, config.SOURCE_SHEET_COL: sheet,
        config.SOURCE_ROW_COL: source_row, "number": number, "gps_point": gps_point,
        **NAME_DEFAULTS, "flower": None, "fruit": None, "needs_review": False, **values,
    }


def field_row(source_row, number="1", gps_point="10", gbh_cm=30.0, **values) -> dict:
    defaults = {
        "latitude": -22.7 - source_row / 1000, "longitude": -43.6 - source_row / 1000,
        "gbh_cm": gbh_cm, "bole_height_m": None, "total_height_m": None,
        "registration_number": f"4626{source_row:02d}",
    }
    return _row(F_SHEET, source_row, number, gps_point, **{**defaults, **values})


def updated_row(source_row, number="1", gps_point="10", gbh=30.0, **values) -> dict:
    defaults = {"gbh": gbh, "bole_height": None, "total_height": None}
    return _row(U_SHEET, source_row, number, gps_point, **{**defaults, **values})


def extra_row(source_row, gbh, **values) -> dict:
    return updated_row(source_row, None, None, gbh, **{**EXTRA_STEM, **values})


def stems_row(source_row, number="1", gps_point="10", gbh=30.0, **values) -> dict:
    return _row(S_SHEET, source_row, number, gps_point, gbh=gbh, **values)


def origin(row) -> tuple:
    return (row[config.SOURCE_FILE_COL], row[config.SOURCE_SHEET_COL], row[config.SOURCE_ROW_COL])


def reasons(tree) -> set:
    if tree["review_reason"] is None:
        return set()
    return set(tree["review_reason"].split(config.ARBORETUM_INVENTORY_REVIEW_REASON_SEPARATOR))


def tree_of(result, row) -> dict:
    tree_key = dict(result.links)[origin(row)]
    return next(tree for tree in result.trees if tree["tree_key"] == tree_key)


class PairingTests(unittest.TestCase):
    def test_one_to_one_pair_joins_the_three_sheets(self):
        f, u, s = field_row(2), updated_row(5), stems_row(7)
        result = consolidate_trees([f], [u], [s])
        self.assertEqual(len(result.trees), 1)
        tree = result.trees[0]
        self.assertEqual(tree["tree_key"], origin(f))
        self.assertEqual(result.links, [(origin(f), origin(f)), (origin(u), origin(f)), (origin(s), origin(f))])
        self.assertFalse(tree["needs_review"])
        self.assertIsNone(tree["review_reason"])
        self.assertEqual(result.log, [])
        self.assertEqual(
            (tree["registration_number"], tree["gps_point"], tree["latitude"], tree["longitude"]),
            (f["registration_number"], f["gps_point"], f["latitude"], f["longitude"]),
        )

    def _repeated_pair(self, updated_gbhs):
        field = [field_row(2, "604", "23", 62.0), field_row(3, "604", "23", 39.0)]
        updated = [updated_row(10 + i, "604", "23", gbh) for i, gbh in enumerate(updated_gbhs)]
        return field, updated, consolidate_trees(field, updated, [])

    def test_repeated_pair_confirmed_in_order(self):
        field, updated, result = self._repeated_pair([62.0, 39.0])
        self.assertEqual(tree_of(result, updated[0])["tree_key"], origin(field[0]))
        self.assertEqual(tree_of(result, updated[1])["tree_key"], origin(field[1]))
        for tree in result.trees:
            self.assertEqual(reasons(tree), {config.ARBORETUM_INVENTORY_REVIEW_AMBIGUOUS_PAIR})

    def test_repeated_pair_confirmed_inverted(self):
        field, updated, result = self._repeated_pair([39.0, 62.0])
        self.assertEqual(tree_of(result, updated[0])["tree_key"], origin(field[1]))
        self.assertEqual(tree_of(result, updated[1])["tree_key"], origin(field[0]))
        for tree in result.trees:
            self.assertEqual(reasons(tree), {config.ARBORETUM_INVENTORY_REVIEW_AMBIGUOUS_PAIR})

    def test_repeated_pair_not_confirmed_keeps_order(self):
        field, updated, result = self._repeated_pair([10.0, 20.0])
        self.assertEqual(tree_of(result, updated[0])["tree_key"], origin(field[0]))
        for tree in result.trees:
            self.assertEqual(
                reasons(tree),
                {config.ARBORETUM_INVENTORY_REVIEW_AMBIGUOUS_PAIR, config.ARBORETUM_INVENTORY_REVIEW_UNCONFIRMED_PAIR},
            )

    def test_gbh_within_tolerance_confirms(self):
        tolerance = config.ARBORETUM_INVENTORY_GBH_TOLERANCE_CM
        field, updated, result = self._repeated_pair([39.0 + tolerance / 2, 62.0])
        self.assertEqual(tree_of(result, updated[0])["tree_key"], origin(field[1]))

    def test_repeated_key_with_different_counts_leaves_the_rest_unpaired(self):
        field = [field_row(2, "604", "23")]
        updated = [updated_row(10, "604", "23"), updated_row(11, "604", "23")]
        result = consolidate_trees(field, updated, [])
        self.assertEqual(tree_of(result, updated[0])["tree_key"], origin(field[0]))
        only_updated = tree_of(result, updated[1])
        self.assertEqual(only_updated["tree_key"], origin(updated[1]))
        self.assertIn(config.ARBORETUM_INVENTORY_REVIEW_UNCONFIRMED_PAIR, reasons(tree_of(result, updated[0])))

    def test_key_with_null_never_pairs(self):
        field = [field_row(2, "1", None)]
        updated = [updated_row(5, "1", None)]
        result = consolidate_trees(field, updated, [])
        self.assertEqual(len(result.trees), 2)

    def test_updated_without_field_is_tree_without_coordinates(self):
        f, u = field_row(2, "1", "10"), updated_row(5, "946", "237")
        result = consolidate_trees([f], [u], [])
        tree = tree_of(result, u)
        self.assertEqual(tree["tree_key"], origin(u))
        self.assertIsNone(tree["registration_number"])
        self.assertIsNone(tree["latitude"])
        self.assertEqual(tree["gps_point"], "237")
        self.assertEqual(reasons(tree), {config.ARBORETUM_INVENTORY_REVIEW_ONLY_WITHOUT_COORDINATES})


class UpdatedSheetTests(unittest.TestCase):
    def test_extra_stems_belong_to_previous_main_row(self):
        f1, f2 = field_row(2, "1", "10"), field_row(3, "2", "11")
        u1, e1, e2, u2 = updated_row(5, "1", "10", 30.0), extra_row(6, 12.0), extra_row(7, 8.0), updated_row(8, "2", "11", 20.0)
        result = consolidate_trees([f1, f2], [u1, e1, e2, u2], [])
        self.assertEqual(
            result.trees[0]["stems"],
            [{"stem_number": 1, "gbh_cm": 30.0}, {"stem_number": 2, "gbh_cm": 12.0}, {"stem_number": 3, "gbh_cm": 8.0}],
        )
        self.assertEqual(result.trees[1]["stems"], [{"stem_number": 1, "gbh_cm": 20.0}])
        self.assertEqual(dict(result.links)[origin(e2)], origin(f1))

    def test_main_row_without_gbh_keeps_empty_first_stem(self):
        f, u, e = field_row(2), updated_row(5, gbh=None), extra_row(6, 12.0)
        stems = consolidate_trees([f], [u, e], []).trees[0]["stems"]
        self.assertEqual(stems, [{"stem_number": 1, "gbh_cm": None}, {"stem_number": 2, "gbh_cm": 12.0}])

    def test_tree_without_updated_has_one_stem_from_field(self):
        f = field_row(2, gbh_cm=44.0)
        self.assertEqual(consolidate_trees([f], [], []).trees[0]["stems"], [{"stem_number": 1, "gbh_cm": 44.0}])

    def test_total_row_goes_to_log_only(self):
        f, u = field_row(2), updated_row(5)
        total = updated_row(9, None, None, None, **TOTAL_ROW)
        result = consolidate_trees([f], [u, total], [])
        self.assertNotIn(origin(total), dict(result.links))
        self.assertEqual(result.log, [{"origin_key": origin(total), "reason": config.PARSE_STATUS_TOTAL_ROW}])

    def test_extra_stem_before_any_main_row_goes_to_log(self):
        e = extra_row(4, 12.0)
        result = consolidate_trees([], [e], [])
        self.assertEqual(result.trees, [])
        self.assertEqual(result.log, [{"origin_key": origin(e), "reason": config.ARBORETUM_INVENTORY_LOG_UNPAIRED}])


class StemsSheetTests(unittest.TestCase):
    def test_stems_without_pair_goes_to_log(self):
        f, u, s = field_row(2, "73", "11"), updated_row(5, "73", "11"), stems_row(7, "73", "111")
        result = consolidate_trees([f], [u], [s])
        self.assertEqual(len(result.trees), 1)
        self.assertNotIn(origin(s), dict(result.links))
        self.assertEqual(result.log, [{"origin_key": origin(s), "reason": config.ARBORETUM_INVENTORY_LOG_UNPAIRED}])

    def test_stems_pairs_with_updated_only_tree(self):
        u, s = updated_row(5, "946", "237"), stems_row(7, "946", "237")
        result = consolidate_trees([], [u], [s])
        self.assertEqual(dict(result.links)[origin(s)], origin(u))

    def test_stems_never_creates_tree(self):
        result = consolidate_trees([], [], [stems_row(7)])
        self.assertEqual(result.trees, [])

    def test_repeated_pair_in_stems_uses_gbh_of_first_stem(self):
        field = [field_row(2, "604", "23", 62.0), field_row(3, "604", "23", 39.0)]
        updated = [updated_row(10, "604", "23", 62.0), updated_row(11, "604", "23", 39.0)]
        stems = [stems_row(20, "604", "23", 39.0), stems_row(21, "604", "23", 62.0)]
        result = consolidate_trees(field, updated, stems)
        self.assertEqual(dict(result.links)[origin(stems[0])], origin(field[1]))
        self.assertEqual(dict(result.links)[origin(stems[1])], origin(field[0]))


class DeadLiveTests(unittest.TestCase):
    def test_dead_updated_and_live_field_stay_apart(self):
        f, u = field_row(2, "85", "122"), updated_row(5, "85", "122", **DEAD)
        result = consolidate_trees([f], [u], [])
        self.assertEqual(len(result.trees), 2)
        live, dead = result.trees
        self.assertFalse(live["is_dead"])
        self.assertTrue(dead["is_dead"])
        for tree in result.trees:
            self.assertIn(config.ARBORETUM_INVENTORY_REVIEW_DEAD_LIVE_CONFLICT, reasons(tree))
        self.assertNotIn(config.ARBORETUM_INVENTORY_REVIEW_ONLY_WITHOUT_COORDINATES, reasons(dead))

    def test_dead_stems_with_live_tree_is_not_linked(self):
        f, u, s = field_row(2, "84", "123"), updated_row(5, "84", "123"), stems_row(7, "84", "123", **DEAD)
        result = consolidate_trees([f], [u], [s])
        self.assertNotIn(origin(s), dict(result.links))
        self.assertIn(config.ARBORETUM_INVENTORY_REVIEW_DEAD_LIVE_CONFLICT, reasons(result.trees[0]))
        self.assertEqual(
            result.log, [{"origin_key": origin(s), "reason": config.ARBORETUM_INVENTORY_REVIEW_DEAD_LIVE_CONFLICT}]
        )

    def test_live_stems_with_dead_tree_is_not_linked(self):
        u, s = updated_row(5, "85", "122", **DEAD), stems_row(7, "85", "122")
        result = consolidate_trees([], [u], [s])
        self.assertNotIn(origin(s), dict(result.links))
        self.assertIn(config.ARBORETUM_INVENTORY_REVIEW_DEAD_LIVE_CONFLICT, reasons(result.trees[0]))

    def test_dead_tree_has_no_species_nor_coordinates(self):
        u = updated_row(5, "59", "97", **DEAD)
        tree = consolidate_trees([], [u], []).trees[0]
        self.assertTrue(tree["is_dead"])
        self.assertEqual(tree["basis_of_record"], config.ARBORETUM_INVENTORY_DEAD_TREE_BASIS_OF_RECORD)
        self.assertIsNone(tree["genus"])
        self.assertIsNone(tree["latitude"])
        self.assertEqual(reasons(tree), set())

    def test_dead_field_tree_keeps_seal_and_gps_point_without_coordinates(self):
        f, u = field_row(2, "59", "97", **DEAD), updated_row(5, "59", "97", **DEAD)
        tree = consolidate_trees([f], [u], []).trees[0]
        self.assertTrue(tree["is_dead"])
        self.assertEqual(tree["basis_of_record"], config.ARBORETUM_INVENTORY_DEAD_TREE_BASIS_OF_RECORD)
        self.assertEqual((tree["registration_number"], tree["gps_point"]), (f["registration_number"], "97"))
        self.assertIsNone(tree["latitude"])
        self.assertIsNone(tree["longitude"])

    def test_live_tree_basis_of_record(self):
        tree = consolidate_trees([field_row(2)], [updated_row(5)], []).trees[0]
        self.assertEqual(tree["basis_of_record"], config.ARBORETUM_SPECIMENS_BASIS_OF_RECORD)


class SpeciesTests(unittest.TestCase):
    OTHER = {"genus": "Luehea", "epithet": "divaricata", "family": "Malvaceae",
             "name_normalized": "Luehea divaricata"}
    THIRD = {"genus": "Filicium", "epithet": "decipiens", "family": "Sapindaceae",
             "name_normalized": "Filicium decipiens"}

    def test_three_agree(self):
        tree = consolidate_trees([field_row(2)], [updated_row(5)], [stems_row(7)]).trees[0]
        self.assertEqual(tree["name_normalized"], "Tabebuia roseoalba")
        self.assertNotIn(config.ARBORETUM_INVENTORY_REVIEW_SPECIES_DIVERGENCE, reasons(tree))

    def test_stems_diverges_from_field_and_updated(self):
        tree = consolidate_trees([field_row(2)], [updated_row(5)], [stems_row(7, **self.OTHER)]).trees[0]
        self.assertEqual(tree["name_normalized"], "Tabebuia roseoalba")
        self.assertIn(config.ARBORETUM_INVENTORY_REVIEW_SPECIES_DIVERGENCE, reasons(tree))

    def test_two_of_three_wins_even_against_updated(self):
        tree = consolidate_trees(
            [field_row(2, **self.OTHER)], [updated_row(5)], [stems_row(7, **self.OTHER)]
        ).trees[0]
        self.assertEqual(tree["name_normalized"], "Luehea divaricata")
        self.assertEqual(tree["family"], "Malvaceae")
        self.assertIn(config.ARBORETUM_INVENTORY_REVIEW_SPECIES_DIVERGENCE, reasons(tree))

    def test_updated_without_name_and_divergent_field_and_stems_takes_field(self):
        no_name = {**NO_NAME, "parse_status": config.PARSE_STATUS_UNPARSEABLE}
        tree = consolidate_trees(
            [field_row(2)], [updated_row(5, **no_name)], [stems_row(7, **self.OTHER)]
        ).trees[0]
        self.assertEqual(tree["name_normalized"], "Tabebuia roseoalba")
        self.assertIn(config.ARBORETUM_INVENTORY_REVIEW_SPECIES_DIVERGENCE, reasons(tree))

    def test_no_agreement_takes_updated(self):
        tree = consolidate_trees(
            [field_row(2, **self.OTHER)], [updated_row(5)], [stems_row(7, **self.THIRD)]
        ).trees[0]
        self.assertEqual(tree["name_normalized"], "Tabebuia roseoalba")
        self.assertIn(config.ARBORETUM_INVENTORY_REVIEW_SPECIES_DIVERGENCE, reasons(tree))


class HeightTests(unittest.TestCase):
    def _tree(self, u_heights=(None, None), f_heights=(None, None), extras=()):
        f = field_row(2, bole_height_m=f_heights[0], total_height_m=f_heights[1])
        u = updated_row(5, bole_height=u_heights[0], total_height=u_heights[1])
        extra_rows = [extra_row(6 + i, 10.0, bole_height=b, total_height=t) for i, (b, t) in enumerate(extras)]
        return consolidate_trees([f], [u, *extra_rows], []).trees[0]

    def test_updated_wins(self):
        tree = self._tree(u_heights=(2.0, 8.0), f_heights=(2.0, 8.0))
        self.assertEqual((tree["bole_height_m"], tree["total_height_m"]), (2.0, 8.0))
        self.assertNotIn(config.ARBORETUM_INVENTORY_REVIEW_HEIGHT_DIVERGENCE, reasons(tree))

    def test_empty_updated_takes_field(self):
        tree = self._tree(u_heights=(None, 8.0), f_heights=(2.0, 8.0))
        self.assertEqual((tree["bole_height_m"], tree["total_height_m"]), (2.0, 8.0))
        self.assertNotIn(config.ARBORETUM_INVENTORY_REVIEW_HEIGHT_DIVERGENCE, reasons(tree))

    def test_different_heights_keep_updated_and_flag(self):
        tree = self._tree(u_heights=(2.0, 8.0), f_heights=(2.0, 9.0))
        self.assertEqual(tree["total_height_m"], 8.0)
        self.assertIn(config.ARBORETUM_INVENTORY_REVIEW_HEIGHT_DIVERGENCE, reasons(tree))

    def test_empty_main_and_field_take_first_extra_with_height(self):
        tree = self._tree(extras=[(None, None), (1.5, 4.0)])
        self.assertEqual((tree["bole_height_m"], tree["total_height_m"]), (1.5, 4.0))
        self.assertNotIn(config.ARBORETUM_INVENTORY_REVIEW_HEIGHT_DIVERGENCE, reasons(tree))

    def test_extra_with_different_height_flags(self):
        tree = self._tree(u_heights=(1.0, 2.2), extras=[(None, 2.5)])
        self.assertEqual(tree["total_height_m"], 2.2)
        self.assertIn(config.ARBORETUM_INVENTORY_REVIEW_HEIGHT_DIVERGENCE, reasons(tree))

    def test_extra_differs_from_field_value_flags(self):
        tree = self._tree(f_heights=(1.0, 4.0), extras=[(1.5, 4.0)])
        self.assertEqual(tree["bole_height_m"], 1.0)
        self.assertIn(config.ARBORETUM_INVENTORY_REVIEW_HEIGHT_DIVERGENCE, reasons(tree))


class FlowerFruitTests(unittest.TestCase):
    def _tree(self, field_values, updated_values):
        return consolidate_trees([field_row(2, **field_values)], [updated_row(5, **updated_values)], []).trees[0]

    def test_marker_is_true_and_empty_is_null(self):
        tree = self._tree({"flower": "X", "fruit": None}, {"flower": "x", "fruit": None})
        self.assertIs(tree["flower"], True)
        self.assertIsNone(tree["fruit"])
        self.assertNotIn(config.ARBORETUM_INVENTORY_REVIEW_FLOWER_FRUIT_DIVERGENCE, reasons(tree))

    def test_empty_field_takes_updated(self):
        tree = self._tree({"fruit": None}, {"fruit": "x"})
        self.assertIs(tree["fruit"], True)
        self.assertNotIn(config.ARBORETUM_INVENTORY_REVIEW_FLOWER_FRUIT_DIVERGENCE, reasons(tree))

    def test_different_values_keep_field_and_flag(self):
        tree = self._tree({"fruit": "?"}, {"fruit": "X"})
        self.assertIsNone(tree["fruit"])
        self.assertIn(config.ARBORETUM_INVENTORY_REVIEW_FLOWER_FRUIT_DIVERGENCE, reasons(tree))


class OtherReasonTests(unittest.TestCase):
    def test_repeated_seal_and_coordinates(self):
        f1 = field_row(2, "1", "10", registration_number="462604", latitude=-22.7, longitude=-43.6)
        f2 = field_row(3, "2", "11", registration_number="462604", latitude=-22.7, longitude=-43.6)
        f3 = field_row(4, "3", "12", registration_number="462699")
        trees = consolidate_trees([f1, f2, f3], [], []).trees
        for tree in trees[:2]:
            self.assertEqual(
                reasons(tree),
                {config.ARBORETUM_INVENTORY_REVIEW_REPEATED_SEAL, config.ARBORETUM_INVENTORY_REVIEW_REPEATED_COORDINATES},
            )
        self.assertEqual(reasons(trees[2]), set())

    def test_clean_needs_review_from_any_used_row(self):
        f, u, e = field_row(2), updated_row(5), extra_row(6, 10.0, needs_review=True)
        tree = consolidate_trees([f], [u, e], []).trees[0]
        self.assertEqual(reasons(tree), {config.ARBORETUM_INVENTORY_REVIEW_CLEAN_NEEDS_REVIEW})
        self.assertTrue(tree["needs_review"])

    def test_review_reason_is_sorted(self):
        u = updated_row(5, "946", "237", needs_review=True)
        tree = consolidate_trees([], [u], []).trees[0]
        self.assertEqual(
            tree["review_reason"],
            config.ARBORETUM_INVENTORY_REVIEW_REASON_SEPARATOR.join(sorted(
                [config.ARBORETUM_INVENTORY_REVIEW_CLEAN_NEEDS_REVIEW, config.ARBORETUM_INVENTORY_REVIEW_ONLY_WITHOUT_COORDINATES]
            )),
        )


class OrderTests(unittest.TestCase):
    def test_field_trees_first_then_updated_only_trees(self):
        field = [field_row(2, "1", "10"), field_row(3, "2", "11")]
        updated = [updated_row(5, "9", "99"), updated_row(6, "2", "11"), updated_row(7, "1", "10"), updated_row(8, "8", "88")]
        result = consolidate_trees(field, updated, [])
        self.assertEqual(
            [tree["tree_key"] for tree in result.trees],
            [origin(field[0]), origin(field[1]), origin(updated[0]), origin(updated[3])],
        )

    def test_same_input_gives_same_result(self):
        field = [field_row(2), field_row(3, "2", "11")]
        updated = [updated_row(5), extra_row(6, 9.0), updated_row(7, "2", "11")]
        stems = [stems_row(9), stems_row(10, "2", "11")]
        self.assertEqual(consolidate_trees(field, updated, stems), consolidate_trees(field, updated, stems))


SKIP_REASON = db_test_support.invariants_skip_reason() or (
    None if config.ARBORETUM_INVENTORY_XLSX_PATH.exists()
    else f"planilha do inventário ausente: {config.ARBORETUM_INVENTORY_XLSX_PATH}"
)


@unittest.skipUnless(SKIP_REASON is None, SKIP_REASON or "")
class RealCleanInvariantsTests(unittest.TestCase):
    """Invariantes sobre as cln_* reais; nada é gravado além do que o pipeline grava."""

    @classmethod
    def setUpClass(cls):
        db_test_support.reset_schema()
        with contextlib.redirect_stdout(io.StringIO()):
            db_test_support.run_pipeline_once()
        with db_utils.postgres_duckdb() as con:
            cls.field, cls.updated, cls.stems = inventory_trees.load_inventory_rows(con)
        cls.result = consolidate_trees(cls.field, cls.updated, cls.stems)
        cls.link_counts = Counter(key for key, _ in cls.result.links)

    @classmethod
    def tearDownClass(cls):
        db_utils.dispose_connections()

    def test_every_field_and_updated_tree_row_in_exactly_one_tree(self):
        rows = self.field + [
            row for row in self.updated if row["parse_status"] != config.PARSE_STATUS_TOTAL_ROW
        ]
        self.assertTrue(rows)
        for row in rows:
            self.assertEqual(self.link_counts[origin(row)], 1, origin(row))

    def test_total_row_in_no_tree(self):
        for row in self.updated:
            if row["parse_status"] == config.PARSE_STATUS_TOTAL_ROW:
                self.assertEqual(self.link_counts[origin(row)], 0)

    def test_every_stems_row_in_at_most_one_tree_and_otherwise_logged(self):
        logged = {entry["origin_key"] for entry in self.result.log}
        for row in self.stems:
            self.assertLessEqual(self.link_counts[origin(row)], 1)
            self.assertEqual(self.link_counts[origin(row)] == 0, origin(row) in logged, origin(row))

    def test_trees_are_field_rows_plus_unpaired_updated_main_rows(self):
        field_keys = {origin(row) for row in self.field}
        tree_keys = [tree["tree_key"] for tree in self.result.trees]
        self.assertEqual(len(tree_keys), len(set(tree_keys)))
        self.assertEqual({key for key in tree_keys if key in field_keys}, field_keys)
        by_tree = {}
        for key, tree_key in self.result.links:
            by_tree.setdefault(tree_key, []).append(key)
        for tree_key in tree_keys:
            if tree_key not in field_keys:
                # árvore só de updated: nenhuma linha de field ligada a ela
                self.assertFalse(field_keys & set(by_tree[tree_key]))
        # Cada principal de updated sem árvore de field é a chave da própria árvore, e só ela
        links = dict(self.result.links)
        main_rows = [
            row for row in self.updated
            if row["parse_status"] not in (config.PARSE_STATUS_EXTRA_STEM, config.PARSE_STATUS_TOTAL_ROW)
        ]
        unpaired_mains = {origin(row) for row in main_rows if links[origin(row)] not in field_keys}
        self.assertEqual({key for key in tree_keys if key not in field_keys}, unpaired_mains)
        self.assertEqual(len(tree_keys), len(self.field) + len(unpaired_mains))

    def test_no_tree_mixes_dead_and_live(self):
        dead_by_origin = {
            origin(row): row["parse_status"] == config.PARSE_STATUS_DEAD_TREE
            for row in self.field + self.updated + self.stems
            if row["parse_status"] != config.PARSE_STATUS_EXTRA_STEM
        }
        trees = {tree["tree_key"]: tree for tree in self.result.trees}
        for key, tree_key in self.result.links:
            if key in dead_by_origin:
                self.assertEqual(dead_by_origin[key], trees[tree_key]["is_dead"], key)

    def test_stem_numbers_are_contiguous_from_one(self):
        for tree in self.result.trees:
            numbers = [stem["stem_number"] for stem in tree["stems"]]
            self.assertEqual(numbers, list(range(1, len(numbers) + 1)), tree["tree_key"])

    def test_two_runs_give_the_same_result(self):
        # Segunda leitura do banco, não só das mesmas listas: a ordem vem do ORDER BY
        with db_utils.postgres_duckdb() as con:
            second = consolidate_trees(*inventory_trees.load_inventory_rows(con))
        self.assertEqual(self.result, second)


if __name__ == "__main__":
    unittest.main()
