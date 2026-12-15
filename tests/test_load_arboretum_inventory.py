import unittest

import scripts.config as config
from scripts.load import lineage, load_arboretum_inventory

FILE = "inventario.xlsx"
FIELD = config.ARBORETUM_INVENTORY_FIELD_SHEET_NAME
UPDATED = config.ARBORETUM_INVENTORY_UPDATED_SHEET_NAME


def _tree(sheet, row, *, genus="Inga", epithet="vera", parse_status=config.PARSE_STATUS_OK,
          is_dead=False, latitude=-22.8, longitude=-43.7, stems=None, reasons=None):
    """Uma árvore no formato de saída de inventory_trees.consolidate_trees."""
    return {
        "tree_key": lineage.origin_key(FILE, sheet, row),
        "is_dead": is_dead,
        "basis_of_record": (
            config.ARBORETUM_INVENTORY_DEAD_TREE_BASIS_OF_RECORD if is_dead
            else config.ARBORETUM_SPECIMENS_BASIS_OF_RECORD
        ),
        "family": None if is_dead else "Fabaceae",
        "genus": None if is_dead else genus,
        "epithet": None if is_dead else epithet,
        "infraspecific": None,
        "author": None,
        "identification_qualifier": None,
        "name_normalized": None,
        "parse_status": config.PARSE_STATUS_DEAD_TREE if is_dead else parse_status,
        "registration_number": None,
        "gps_point": str(row),
        "latitude": latitude,
        "longitude": longitude,
        "bole_height_m": 2.0,
        "total_height_m": 5.0,
        "flower": None,
        "fruit": None,
        "stems": stems if stems is not None else [{"stem_number": 1, "gbh_cm": 30.0}],
        "needs_review": bool(reasons),
        "review_reason": reasons,
    }


SPECIES_IDS = {("Inga", "vera", None, None): 7}


class PrepareTest(unittest.TestCase):
    def test_morphospecies_epithet_gets_origin_suffix(self):
        tree = _tree(FIELD, 4, epithet="sp1", parse_status=config.PARSE_STATUS_MORPHOSPECIES)
        [prepared] = load_arboretum_inventory.prepare([tree])
        self.assertEqual("sp1" + lineage.origin_suffix(FIELD, 4), prepared["epithet"])

    def test_ok_tree_keeps_epithet(self):
        [prepared] = load_arboretum_inventory.prepare([_tree(FIELD, 4)])
        self.assertEqual("vera", prepared["epithet"])

    def test_unparseable_without_epithet_stays_null(self):
        tree = _tree(UPDATED, 9, genus=None, epithet=None, parse_status=config.PARSE_STATUS_UNPARSEABLE)
        [prepared] = load_arboretum_inventory.prepare([tree])
        self.assertIsNone(prepared["epithet"])
        self.assertIsNone(prepared["phylum_name"])


class BuildOccurrenceInventoryTest(unittest.TestCase):
    def _build(self, trees, existing=None, next_id=100, species_ids=SPECIES_IDS):
        return load_arboretum_inventory.build_occurrence_inventory(
            existing or {}, next_id, load_arboretum_inventory.prepare(trees), species_ids
        )

    def test_new_ids_follow_tree_order_and_existing_tree_keeps_its_id(self):
        trees = [_tree(FIELD, 4), _tree(FIELD, 5), _tree(UPDATED, 9, latitude=None, longitude=None)]
        existing = {lineage.origin_key(FILE, FIELD, 5): 42}
        occurrence, _, _, _, tree_ids = self._build(trees, existing)
        self.assertEqual([100, 42, 101], [row["id"] for row in occurrence])
        self.assertEqual(42, tree_ids[lineage.origin_key(FILE, FIELD, 5)])

    def test_dead_tree_has_null_species_no_point_and_a_satellite(self):
        dead = _tree(UPDATED, 9, is_dead=True, latitude=None, longitude=None)
        occurrence, satellite, _, points, _ = self._build([dead])
        self.assertIsNone(occurrence[0]["id_species"])
        self.assertEqual(config.ARBORETUM_INVENTORY_DEAD_TREE_BASIS_OF_RECORD, occurrence[0]["basis_of_record"])
        self.assertEqual([occurrence[0]["id"]], [row["id"] for row in satellite])
        self.assertEqual([], points)

    def test_live_tree_resolves_species_and_has_no_coordinates_column(self):
        occurrence, _, _, _, _ = self._build([_tree(FIELD, 4)])
        self.assertEqual(7, occurrence[0]["id_species"])
        self.assertNotIn("coordinates", occurrence[0])

    def test_unresolved_name_raises_instead_of_skipping(self):
        with self.assertRaisesRegex(ValueError, "não encontrada"):
            self._build([_tree(FIELD, 4, genus="Ficus", epithet="sp")], species_ids=SPECIES_IDS)

    def test_tree_without_name_loads_with_null_species(self):
        tree = _tree(UPDATED, 9, genus=None, epithet=None, parse_status=config.PARSE_STATUS_UNPARSEABLE)
        occurrence, _, _, _, _ = self._build([tree])
        self.assertIsNone(occurrence[0]["id_species"])

    def test_stems_keep_number_and_null_gbh(self):
        stems = [{"stem_number": 1, "gbh_cm": None}, {"stem_number": 2, "gbh_cm": 41.5}]
        _, _, stem_rows, _, _ = self._build([_tree(UPDATED, 9, stems=stems)])
        self.assertEqual(
            [
                {"id_occurrence": 100, "stem_number": 1, "gbh_cm": None},
                {"id_occurrence": 100, "stem_number": 2, "gbh_cm": 41.5},
            ],
            stem_rows,
        )

    def test_point_only_with_latitude_and_longitude(self):
        trees = [_tree(FIELD, 4), _tree(UPDATED, 9, latitude=None, longitude=None)]
        _, _, _, points, _ = self._build(trees)
        self.assertEqual([(100, -43.7, -22.8)], points)

    def test_satellite_has_no_review_columns(self):
        # A revisão mora em review_item
        _, satellite, _, _, _ = self._build([_tree(FIELD, 4, reasons=SEAL)])
        self.assertNotIn("needs_review", satellite[0])
        self.assertNotIn("review_reason", satellite[0])

    def test_morphospecies_without_genus_gets_species_with_suffix(self):
        # Como o clean deixa a morfo-espécie: sem gênero, com o nome no epíteto
        tree = _tree(FIELD, 4, genus=None, epithet="Morfo-Espécie 1",
                     parse_status=config.PARSE_STATUS_MORPHOSPECIES)
        suffixed = "Morfo-Espécie 1" + lineage.origin_suffix(FIELD, 4)
        occurrence, _, _, _, _ = self._build([tree], species_ids={(None, suffixed, None, None): 8})
        self.assertEqual(8, occurrence[0]["id_species"])


SEAL = config.ARBORETUM_INVENTORY_REVIEW_REPEATED_SEAL
PAIR = config.ARBORETUM_INVENTORY_REVIEW_AMBIGUOUS_PAIR
HEIGHT = config.ARBORETUM_INVENTORY_REVIEW_HEIGHT_DIVERGENCE
OPEN = config.REVIEW_ITEM_STATUS_OPEN
RESOLVED = config.REVIEW_ITEM_STATUS_RESOLVED


def _reasons(*codes):
    return config.ARBORETUM_INVENTORY_REVIEW_REASON_SEPARATOR.join(codes)


def _item(item_id, occurrence_id, reason, status, source=config.REVIEW_ITEM_SOURCE_ETL, note=None):
    """Uma linha de review_item como o read_rows devolve."""
    return {
        "id": item_id, "id_occurrence": occurrence_id, "id_bibliographic_citation": None,
        "reason": reason, "note": note, "source": source, "status": status,
    }


class BuildReviewItemsTest(unittest.TestCase):
    TREE_IDS = {lineage.origin_key(FILE, FIELD, 4): 100, lineage.origin_key(FILE, FIELD, 5): 101}

    def _build(self, existing, trees, next_id=50):
        return load_arboretum_inventory.build_review_items(existing, next_id, trees, self.TREE_IDS)

    def test_one_open_item_per_tree_and_reason_in_tree_order(self):
        trees = [_tree(FIELD, 4, reasons=_reasons(PAIR, SEAL)), _tree(FIELD, 5, reasons=HEIGHT)]
        rows = self._build([], trees)
        self.assertEqual(
            [_item(50, 100, PAIR, OPEN), _item(51, 100, SEAL, OPEN), _item(52, 101, HEIGHT, OPEN)],
            rows,
        )

    def test_tree_without_reason_has_no_item(self):
        self.assertEqual([], self._build([], [_tree(FIELD, 4), _tree(FIELD, 5)]))

    def test_second_run_without_change_writes_nothing(self):
        existing = [_item(1, 100, PAIR, OPEN), _item(2, 100, SEAL, OPEN)]
        self.assertEqual([], self._build(existing, [_tree(FIELD, 4, reasons=_reasons(PAIR, SEAL))]))

    def test_vanished_reason_is_resolved_keeping_id_and_note(self):
        existing = [_item(1, 100, PAIR, OPEN, note="ver no campo"), _item(2, 100, SEAL, OPEN)]
        rows = self._build(existing, [_tree(FIELD, 4, reasons=SEAL)])
        self.assertEqual([_item(1, 100, PAIR, RESOLVED, note="ver no campo")], rows)

    def test_returning_reason_reopens_the_same_item(self):
        existing = [_item(1, 100, PAIR, RESOLVED)]
        rows = self._build(existing, [_tree(FIELD, 4, reasons=PAIR)])
        self.assertEqual([_item(1, 100, PAIR, OPEN)], rows)

    def test_new_reason_gets_new_item(self):
        existing = [_item(1, 100, PAIR, OPEN)]
        rows = self._build(existing, [_tree(FIELD, 4, reasons=_reasons(HEIGHT, PAIR))])
        self.assertEqual([_item(50, 100, HEIGHT, OPEN)], rows)

    def test_already_resolved_item_stays_untouched(self):
        existing = [_item(1, 100, PAIR, RESOLVED)]
        self.assertEqual([], self._build(existing, [_tree(FIELD, 4)]))

    def test_manual_item_is_never_read_nor_changed(self):
        # Manual com o mesmo texto de um motivo: não conta como a pendência do ETL nem é resolvida
        manual = _item(1, 100, PAIR, OPEN, source=config.REVIEW_ITEM_SOURCE_MANUAL)
        self.assertEqual([_item(50, 100, PAIR, OPEN)], self._build([manual], [_tree(FIELD, 4, reasons=PAIR)]))
        self.assertEqual([], self._build([manual], [_tree(FIELD, 4)]))

    def test_items_of_occurrences_outside_this_load_are_untouched(self):
        # Outra fonte, ou árvore que sumiu da planilha: não é desta carga
        existing = [_item(1, 999, PAIR, OPEN)]
        self.assertEqual([], self._build(existing, [_tree(FIELD, 4)]))


class BuildLinksTest(unittest.TestCase):
    def test_many_origins_point_to_the_same_occurrence(self):
        tree_key = lineage.origin_key(FILE, FIELD, 4)
        links = [
            (tree_key, tree_key),
            (lineage.origin_key(FILE, UPDATED, 10), tree_key),
            (lineage.origin_key(FILE, UPDATED, 11), tree_key),
        ]
        result = load_arboretum_inventory.build_links(links, {tree_key: 100})
        self.assertEqual([100, 100, 100], [id_occurrence for _, id_occurrence in result])
        self.assertEqual([origin for origin, _ in links], [origin for origin, _ in result])


if __name__ == "__main__":
    unittest.main()
