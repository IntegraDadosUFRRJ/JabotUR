import re
import unittest

import scripts.config as config
from scripts.db.init_postgres import SCHEMA_SQL_PATH


def _table_bodies(sql: str) -> dict[str, str]:
    """{tabela: corpo entre parênteses} para cada CREATE TABLE IF NOT EXISTS."""
    pattern = re.compile(r"CREATE TABLE IF NOT EXISTS (\w+) \((.*?)\n\);", re.S)
    return {name: body for name, body in pattern.findall(sql)}


class SchemaSqlTest(unittest.TestCase):
    """Confere o schema.sql contra o config.py, sem banco."""

    @classmethod
    def setUpClass(cls):
        cls.sql = SCHEMA_SQL_PATH.read_text(encoding="utf-8")
        cls.tables = _table_bodies(cls.sql)
        cls.config_tables = {
            value for name, value in vars(config).items() if name.startswith("TB_")
        }

    def test_every_config_table_has_create_table(self):
        self.assertEqual(set(), self.config_tables - set(self.tables))

    def test_no_table_outside_config(self):
        self.assertEqual(set(), set(self.tables) - self.config_tables)

    def test_every_id_column_is_primary_key(self):
        for name, body in self.tables.items():
            if re.search(r"^\s*id bigint", body, re.M):
                with self.subTest(table=name):
                    self.assertRegex(body, r"(?m)^\s*id bigint PRIMARY KEY,?$")

    def test_association_tables_have_composite_key(self):
        self.assertIn(
            "PRIMARY KEY (id_occurrence, id_substrate)", self.tables[config.TB_OCCURRENCE_SUBSTRATE]
        )
        self.assertIn(
            "PRIMARY KEY (id_occurrence, id_remark)", self.tables[config.TB_OCCURRENCE_REMARK]
        )
        self.assertIn(
            "PRIMARY KEY (id_occurrence, id_lineage)", self.tables[config.TB_OCCURRENCE_LINEAGE]
        )
        self.assertIn(
            "PRIMARY KEY (id_bibliographic_citation, id_lineage)",
            self.tables[config.TB_BIBLIOGRAPHIC_CITATION_LINEAGE],
        )
        self.assertIn(
            "PRIMARY KEY (id_occurrence, stem_number)", self.tables[config.TB_STEM_MEASUREMENT]
        )

    def test_review_item_literals_match_config(self):
        # O SQL não lê o config.py: o CHECK e os índices repetem os valores, e este teste
        # impede que os dois divirjam
        body = self.tables[config.TB_REVIEW_ITEM]
        self.assertIn(
            f"CHECK (source IN ('{config.REVIEW_ITEM_SOURCE_ETL}', '{config.REVIEW_ITEM_SOURCE_MANUAL}'))",
            body,
        )
        self.assertIn(
            f"CHECK (status IN ('{config.REVIEW_ITEM_STATUS_OPEN}', '{config.REVIEW_ITEM_STATUS_RESOLVED}'))",
            body,
        )
        partial_indexes = re.findall(
            rf"ON {config.TB_REVIEW_ITEM} \((\w+), reason\)\nWHERE source = '(\w+)';", self.sql
        )
        self.assertEqual(
            [
                ("id_occurrence", config.REVIEW_ITEM_SOURCE_ETL),
                ("id_bibliographic_citation", config.REVIEW_ITEM_SOURCE_ETL),
            ],
            partial_indexes,
        )

    def test_every_create_is_if_not_exists(self):
        # sem IF NOT EXISTS a segunda execução do init_postgres quebra
        code = re.sub(r"--[^\n]*", "", self.sql)
        creates = re.findall(r"CREATE (?:UNIQUE INDEX|INDEX|TABLE|EXTENSION)\b[^\n]*", code)
        self.assertTrue(creates)
        for statement in creates:
            with self.subTest(statement=statement):
                self.assertRegex(statement, r"^CREATE (UNIQUE INDEX|INDEX|TABLE|EXTENSION) IF NOT EXISTS ")

    def test_no_percent_sign(self):
        # o psycopg2 pode interpretar % mesmo via exec_driver_sql
        self.assertNotIn("%", self.sql)

    def test_no_drop(self):
        # ignora comentários "-- ..." (o cabeçalho cita "sem DROP")
        code = re.sub(r"--[^\n]*", "", self.sql)
        self.assertNotRegex(code.upper(), r"\bDROP\b")


if __name__ == "__main__":
    unittest.main()
