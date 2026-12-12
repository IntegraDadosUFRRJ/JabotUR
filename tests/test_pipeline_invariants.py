"""Invariantes dos ADRs conferidos no banco depois do pipeline completo.

Só roda num banco cujo nome termina em "_test" e com as planilhas reais em data/:
    POSTGRES_DB=jabotur_test python -m unittest discover -s tests -v
Sem isso os testes de invariantes são pulados; os testes da guarda rodam sempre.
"""

import re
import sys
import unittest
from unittest import mock

from sqlalchemy import text

import scripts.config as config
from scripts import run_pipeline
from scripts.db import db_utils
from scripts.load import inventory_trees
from scripts.transforms import epithet
from scripts.config import (
    PARSE_STATUS_GENUS_ONLY,
    PARSE_STATUS_MORPHOSPECIES,
    PARSE_STATUS_OK,
    PARSE_STATUS_UNPARSEABLE,
)
from scripts.transforms.scientific_name import QUALIFIER_PATTERN
from tests import db_test_support

FINAL_TABLES = [
    config.TB_PHYLUM,
    config.TB_FAMILY,
    config.TB_GENUS,
    config.TB_AUTHOR,
    config.TB_SPECIES,
    config.TB_LIFE_FORM,
    config.TB_PLOT,
    config.TB_IDENTIFICATION_STATUS,
    config.TB_SUBSTRATE,
    config.TB_REMARK,
    config.TB_SECTOR,
    config.TB_REPRODUCTIVE_STATUS,
    config.TB_OCCURRENCE,
    config.TB_OCCURRENCE_BRYOPHYTE,
    config.TB_OCCURRENCE_ARBORETUM,
    config.TB_OCCURRENCE_SUBSTRATE,
    config.TB_OCCURRENCE_REMARK,
    config.TB_BIBLIOGRAPHIC_CITATION,
    config.TB_LINEAGE,
    config.TB_OCCURRENCE_LINEAGE,
    config.TB_BIBLIOGRAPHIC_CITATION_LINEAGE,
    config.TB_OCCURRENCE_INVENTORY,
    config.TB_STEM_MEASUREMENT,
    config.TB_REVIEW_ITEM,
]

STAGE_TO_CLEAN = [
    (config.STG_SPP_TABLE, config.CLN_SPP_TABLE),
    (config.STG_ARBORETUM_CITATIONS_TABLE, config.CLN_ARBORETUM_CITATIONS_TABLE),
    (config.STG_ARBORETUM_SPECIMENS_TABLE, config.CLN_ARBORETUM_SPECIMENS_TABLE),
    (config.STG_ARBORETUM_INVENTORY_STEMS_TABLE, config.CLN_ARBORETUM_INVENTORY_STEMS_TABLE),
    (config.STG_ARBORETUM_INVENTORY_FIELD_TABLE, config.CLN_ARBORETUM_INVENTORY_FIELD_TABLE),
    (config.STG_ARBORETUM_INVENTORY_UPDATED_TABLE, config.CLN_ARBORETUM_INVENTORY_UPDATED_TABLE),
]

# Só as fontes cujo clean tem parse_status e needs_review; o SPP ainda não tem
FLAGGED_CLEAN_TABLES = [
    config.CLN_ARBORETUM_CITATIONS_TABLE,
    config.CLN_ARBORETUM_SPECIMENS_TABLE,
    config.CLN_ARBORETUM_INVENTORY_STEMS_TABLE,
    config.CLN_ARBORETUM_INVENTORY_FIELD_TABLE,
    config.CLN_ARBORETUM_INVENTORY_UPDATED_TABLE,
]

# (filho, coluna, pai): cada relação tem FK no schema.sql e consulta de órfãos aqui
REFERENCES = [
    (config.TB_FAMILY, "id_phylum", config.TB_PHYLUM),
    (config.TB_GENUS, "id_family", config.TB_FAMILY),
    (config.TB_SPECIES, "id_genus", config.TB_GENUS),
    (config.TB_SPECIES, "id_author", config.TB_AUTHOR),
    (config.TB_OCCURRENCE, "id_species", config.TB_SPECIES),
    (config.TB_OCCURRENCE_BRYOPHYTE, "id", config.TB_OCCURRENCE),
    (config.TB_OCCURRENCE_BRYOPHYTE, "id_life_form", config.TB_LIFE_FORM),
    (config.TB_OCCURRENCE_BRYOPHYTE, "id_identification_status", config.TB_IDENTIFICATION_STATUS),
    (config.TB_OCCURRENCE_BRYOPHYTE, "id_plot", config.TB_PLOT),
    (config.TB_OCCURRENCE_ARBORETUM, "id", config.TB_OCCURRENCE),
    (config.TB_OCCURRENCE_ARBORETUM, "id_reproductive_status", config.TB_REPRODUCTIVE_STATUS),
    (config.TB_OCCURRENCE_ARBORETUM, "id_sector", config.TB_SECTOR),
    (config.TB_OCCURRENCE_SUBSTRATE, "id_occurrence", config.TB_OCCURRENCE_BRYOPHYTE),
    (config.TB_OCCURRENCE_SUBSTRATE, "id_substrate", config.TB_SUBSTRATE),
    (config.TB_OCCURRENCE_REMARK, "id_occurrence", config.TB_OCCURRENCE),
    (config.TB_OCCURRENCE_REMARK, "id_remark", config.TB_REMARK),
    (config.TB_BIBLIOGRAPHIC_CITATION, "id_species", config.TB_SPECIES),
    (config.TB_OCCURRENCE_LINEAGE, "id_occurrence", config.TB_OCCURRENCE),
    (config.TB_OCCURRENCE_LINEAGE, "id_lineage", config.TB_LINEAGE),
    (config.TB_BIBLIOGRAPHIC_CITATION_LINEAGE, "id_bibliographic_citation", config.TB_BIBLIOGRAPHIC_CITATION),
    (config.TB_BIBLIOGRAPHIC_CITATION_LINEAGE, "id_lineage", config.TB_LINEAGE),
    (config.TB_OCCURRENCE_INVENTORY, "id", config.TB_OCCURRENCE),
    (config.TB_STEM_MEASUREMENT, "id_occurrence", config.TB_OCCURRENCE_INVENTORY),
    (config.TB_REVIEW_ITEM, "id_occurrence", config.TB_OCCURRENCE),
    (config.TB_REVIEW_ITEM, "id_bibliographic_citation", config.TB_BIBLIOGRAPHIC_CITATION),
]

# (fato, ponte, coluna do fato na ponte)
LINEAGE_BRIDGES = [
    (config.TB_OCCURRENCE, config.TB_OCCURRENCE_LINEAGE, "id_occurrence"),
    (config.TB_BIBLIOGRAPHIC_CITATION, config.TB_BIBLIOGRAPHIC_CITATION_LINEAGE, "id_bibliographic_citation"),
]

# Fato com a sua origem: alias f para o fato e l para a linhagem
OCCURRENCE_WITH_ORIGIN = (
    f'"{config.TB_OCCURRENCE}" f '
    f'JOIN "{config.TB_OCCURRENCE_LINEAGE}" b ON b.id_occurrence = f.id '
    f'JOIN "{config.TB_LINEAGE}" l ON l.id = b.id_lineage'
)
CITATION_WITH_ORIGIN = (
    f'"{config.TB_BIBLIOGRAPHIC_CITATION}" f '
    f'JOIN "{config.TB_BIBLIOGRAPHIC_CITATION_LINEAGE}" b ON b.id_bibliographic_citation = f.id '
    f'JOIN "{config.TB_LINEAGE}" l ON l.id = b.id_lineage'
)

KNOWN_PARSE_STATUSES = {
    PARSE_STATUS_OK,
    PARSE_STATUS_GENUS_ONLY,
    PARSE_STATUS_MORPHOSPECIES,
    PARSE_STATUS_UNPARSEABLE,
    config.PARSE_STATUS_TOTAL_ROW,
    config.PARSE_STATUS_DEAD_TREE,
    config.PARSE_STATUS_EXTRA_STEM,
}

# Só o Inventário tem measurement_status; os outros cleans não convertem medida
MEASURED_CLEAN_TABLES = [
    config.CLN_ARBORETUM_INVENTORY_STEMS_TABLE,
    config.CLN_ARBORETUM_INVENTORY_FIELD_TABLE,
    config.CLN_ARBORETUM_INVENTORY_UPDATED_TABLE,
]

KNOWN_MEASUREMENT_STATUSES = {
    config.MEASUREMENT_STATUS_OK,
    config.MEASUREMENT_STATUS_INVALID_NUMBER,
    config.MEASUREMENT_STATUS_EXCEL_DATE_SERIAL,
}

# Comparados após lower(trim()); "NA" não entra porque é código IUCN válido (ADR-0005)
PLACEHOLDERS = sorted(
    {"", "n/a", "-", "sem identificação", "sem observações registradas"}
)

SKIP_REASON = db_test_support.invariants_skip_reason()


def _scalar(conn, sql, **params):
    return conn.execute(text(sql), params).scalar()


class TestDatabaseGuard(unittest.TestCase):
    """Roda sempre, sem banco: a guarda recusa antes de qualquer conexão.

    O run_pipeline é importado no topo do arquivo: se o import acontecesse aqui,
    durante o patch, o "from ... import init_postgres" dele guardaria o mock e a
    suíte de invariantes rodaria depois sem aplicar o schema.sql.
    """

    def test_refuses_non_test_database(self):
        with mock.patch.object(config, "POSTGRES_DB", "jabotur"), \
                mock.patch.object(db_test_support.init_postgres_module, "init_postgres") as init_mock, \
                mock.patch.object(db_test_support.db_utils, "get_connection") as conn_mock, \
                mock.patch.object(run_pipeline, "main") as pipeline_mock:
            with self.assertRaises(RuntimeError):
                db_test_support.reset_schema()
            with self.assertRaises(RuntimeError):
                db_test_support.run_pipeline_once()
            init_mock.assert_not_called()
            conn_mock.assert_not_called()
            pipeline_mock.assert_not_called()

    def test_skip_reason_for_non_test_database(self):
        with mock.patch.object(config, "POSTGRES_DB", "jabotur"):
            self.assertIsNotNone(db_test_support.invariants_skip_reason())


@unittest.skipUnless(SKIP_REASON is None, SKIP_REASON or "")
class TestPipelineInvariants(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db_test_support.reset_schema()
        cls.engine = db_utils.get_connection()

        db_test_support.run_pipeline_once()
        with cls.engine.connect() as conn:
            cls.first_snapshot = db_test_support.table_snapshot(conn, FINAL_TABLES)
            cls.first_layer_counts = db_test_support.table_snapshot(
                conn, [t for pair in STAGE_TO_CLEAN for t in pair]
            )

        db_test_support.run_pipeline_once()
        with cls.engine.connect() as conn:
            cls.second_snapshot = db_test_support.table_snapshot(conn, FINAL_TABLES)
            cls.second_layer_counts = db_test_support.table_snapshot(
                conn, [t for pair in STAGE_TO_CLEAN for t in pair]
            )

    @classmethod
    def tearDownClass(cls):
        try:
            cls._print_flag_report()
        finally:
            # O run_pipeline tira cls.engine do cache de db_utils ao terminar; o
            # dispose_connections() não o alcança mais, então ele é fechado aqui
            cls.engine.dispose()
            db_utils.dispose_connections()

    @classmethod
    def _print_flag_report(cls):
        # Relatório informativo: não falha, só deixa a mudança de número visível na revisão
        lines = ["", "== Relatório de sinalização (informativo) =="]
        with cls.engine.connect() as conn:
            for table in FLAGGED_CLEAN_TABLES:
                rows = conn.execute(
                    text(
                        f'SELECT parse_status, needs_review, count(*) FROM "{table}" '
                        f"GROUP BY 1, 2 ORDER BY 1, 2"
                    )
                ).all()
                lines.append(f"{table}: parse_status/needs_review = {[tuple(r) for r in rows]}")
            for table in [config.CLN_SPP_TABLE, *FLAGGED_CLEAN_TABLES]:
                null_author = _scalar(conn, f'SELECT count(*) FROM "{table}" WHERE author IS NULL')
                lines.append(f"{table}: author nulo = {null_author}")
            lines.append(
                f"{config.TB_SPECIES}: id_author nulo = "
                f"{_scalar(conn, f'SELECT count(*) FROM {config.TB_SPECIES} WHERE id_author IS NULL')}"
            )
        print("\n".join(lines), file=sys.stderr)

    # --- Contagens por fonte: nenhuma linha some entre as camadas ---

    def test_staging_equals_clean(self):
        for stg, cln in STAGE_TO_CLEAN:
            with self.subTest(stg=stg):
                # > 0 para uma extração vazia não passar como 0 = 0
                self.assertGreater(self.second_layer_counts[stg][0], 0)
                self.assertEqual(self.second_layer_counts[stg][0], self.second_layer_counts[cln][0])

    def test_citations_clean_equals_loaded_plus_total_rows(self):
        with self.engine.connect() as conn:
            cln = _scalar(conn, f'SELECT count(*) FROM "{config.CLN_ARBORETUM_CITATIONS_TABLE}"')
            total_rows = _scalar(
                conn,
                f'SELECT count(*) FROM "{config.CLN_ARBORETUM_CITATIONS_TABLE}" WHERE parse_status = :s',
                s=config.PARSE_STATUS_TOTAL_ROW,
            )
            loaded = _scalar(conn, f'SELECT count(*) FROM "{config.TB_BIBLIOGRAPHIC_CITATION}"')
        self.assertGreater(loaded, 0)
        self.assertEqual(cln, loaded + total_rows)

    def test_specimens_clean_equals_loaded(self):
        with self.engine.connect() as conn:
            cln = _scalar(conn, f'SELECT count(*) FROM "{config.CLN_ARBORETUM_SPECIMENS_TABLE}"')
            # Pela satélite, não pelo basis_of_record: a árvore viva do Inventário também é
            # LivingSpecimen. Conta as ocorrências com o basis_of_record de Espécimes
            occurrences = _scalar(
                conn,
                f'SELECT count(*) FROM "{config.TB_OCCURRENCE}" o '
                f'JOIN "{config.TB_OCCURRENCE_ARBORETUM}" a ON a.id = o.id '
                f"WHERE o.basis_of_record = :b",
                b=config.ARBORETUM_SPECIMENS_BASIS_OF_RECORD,
            )
            satellites = _scalar(conn, f'SELECT count(*) FROM "{config.TB_OCCURRENCE_ARBORETUM}"')
        self.assertGreater(cln, 0)
        self.assertEqual(cln, occurrences)
        self.assertEqual(cln, satellites)

    def test_spp_clean_equals_loaded(self):
        with self.engine.connect() as conn:
            cln = _scalar(conn, f'SELECT count(*) FROM "{config.CLN_SPP_TABLE}"')
            occurrences = _scalar(
                conn,
                f'SELECT count(*) FROM "{config.TB_OCCURRENCE}" WHERE basis_of_record = :b',
                b=config.SPP_BASIS_OF_RECORD,
            )
            satellites = _scalar(conn, f'SELECT count(*) FROM "{config.TB_OCCURRENCE_BRYOPHYTE}"')
        self.assertGreater(cln, 0)
        self.assertEqual(cln, occurrences)
        self.assertEqual(cln, satellites)

    def test_current_sources_have_no_coordinates(self):
        # Nenhuma planilha de SPP ou Espécimes traz ponto: coordenada ali seria valor inventado.
        # A fonte sai da satélite, não do basis_of_record: a árvore viva do Inventário também
        # é LivingSpecimen e terá ponto
        with self.engine.connect() as conn:
            total, with_point = conn.execute(
                text(
                    f'SELECT count(*), count(o.coordinates) FROM "{config.TB_OCCURRENCE}" o '
                    f'WHERE EXISTS (SELECT 1 FROM "{config.TB_OCCURRENCE_BRYOPHYTE}" b WHERE b.id = o.id) '
                    f'OR EXISTS (SELECT 1 FROM "{config.TB_OCCURRENCE_ARBORETUM}" a WHERE a.id = o.id)'
                )
            ).one()
        self.assertGreater(total, 0)
        self.assertEqual(with_point, 0)

    def test_every_occurrence_has_exactly_one_satellite(self):
        with self.engine.connect() as conn:
            bad = _scalar(
                conn,
                f"""
                SELECT count(*) FROM "{config.TB_OCCURRENCE}" o
                WHERE (EXISTS (SELECT 1 FROM "{config.TB_OCCURRENCE_ARBORETUM}" a WHERE a.id = o.id))::int
                    + (EXISTS (SELECT 1 FROM "{config.TB_OCCURRENCE_BRYOPHYTE}" b WHERE b.id = o.id))::int
                    + (EXISTS (SELECT 1 FROM "{config.TB_OCCURRENCE_INVENTORY}" i WHERE i.id = o.id))::int
                    <> 1
                """,
            )
        self.assertEqual(bad, 0)

    # --- Idempotência: a segunda rodada não muda nada ---

    def test_second_run_changes_no_final_table(self):
        for table in FINAL_TABLES:
            with self.subTest(table=table):
                # Tabela vazia daria md5 NULL nas duas rodadas e passaria sem comparar nada
                self.assertGreater(self.first_snapshot[table][0], 0)
                self.assertEqual(self.first_snapshot[table], self.second_snapshot[table])

    def test_second_run_keeps_layer_counts(self):
        for table, (count, _) in self.first_layer_counts.items():
            with self.subTest(table=table):
                self.assertEqual(count, self.second_layer_counts[table][0])

    # --- Integridade ---

    def test_no_orphan_references(self):
        with self.engine.connect() as conn:
            for child, column, parent in REFERENCES:
                with self.subTest(reference=f"{child}.{column} -> {parent}"):
                    orphans = _scalar(
                        conn,
                        f'SELECT count(*) FROM "{child}" c LEFT JOIN "{parent}" p ON p.id = c."{column}" '
                        f'WHERE p.id IS NULL AND c."{column}" IS NOT NULL',
                    )
                    self.assertEqual(orphans, 0)

    def test_every_reference_has_foreign_key(self):
        # Igualdade, não inclusão: FK fora da lista também aparece, e a lista de
        # órfãos e as FKs do schema.sql não se separam
        with self.engine.connect() as conn:
            rows = conn.execute(
                text(
                    "SELECT c.conrelid::regclass::text, a.attname, c.confrelid::regclass::text, "
                    "fa.attname, cardinality(c.conkey) "
                    "FROM pg_constraint c "
                    "JOIN pg_attribute a ON a.attrelid = c.conrelid AND a.attnum = c.conkey[1] "
                    "JOIN pg_attribute fa ON fa.attrelid = c.confrelid AND fa.attnum = c.confkey[1] "
                    "WHERE c.contype = 'f' AND c.connamespace = 'public'::regnamespace"
                )
            ).all()
        for child, column, parent, parent_column, n_columns in rows:
            with self.subTest(foreign_key=f"{child}.{column} -> {parent}"):
                self.assertEqual(n_columns, 1)
                self.assertEqual(parent_column, "id")
        self.assertEqual({(child, column, parent) for child, column, parent, _, _ in rows}, set(REFERENCES))
        # o conjunto esconderia uma FK duplicada
        self.assertEqual(len(rows), len(REFERENCES))

    def test_origin_is_unique(self):
        # ADR-0007: a origem identifica a linha da planilha
        with self.engine.connect() as conn:
            duplicates = _scalar(
                conn,
                f'SELECT count(*) FROM (SELECT 1 FROM "{config.TB_LINEAGE}" '
                f"GROUP BY origin_file, COALESCE(origin_sheet, ''), origin_row "
                f"HAVING count(*) > 1) d",
            )
        self.assertEqual(duplicates, 0)

    def test_current_sources_have_one_lineage_per_fact(self):
        # SPP, Espécimes e Citações são 1:1 (uma linha da planilha por fato); o Inventário
        # liga várias linhas a um fato, por isso o filtro por fonte. A fonte sai da
        # satélite: a árvore viva do Inventário também é LivingSpecimen
        current_sources = {
            config.TB_OCCURRENCE: (
                f'(EXISTS (SELECT 1 FROM "{config.TB_OCCURRENCE_BRYOPHYTE}" s WHERE s.id = f.id) '
                f'OR EXISTS (SELECT 1 FROM "{config.TB_OCCURRENCE_ARBORETUM}" s WHERE s.id = f.id))',
                {},
            ),
            config.TB_BIBLIOGRAPHIC_CITATION: ("TRUE", {}),
        }
        with self.engine.connect() as conn:
            for fact, bridge, column in LINEAGE_BRIDGES:
                where, params = current_sources[fact]
                with self.subTest(fact=fact):
                    facts = _scalar(conn, f'SELECT count(*) FROM "{fact}" f WHERE {where}', **params)
                    not_one = _scalar(
                        conn,
                        f'SELECT count(*) FROM "{fact}" f WHERE {where} AND '
                        f'(SELECT count(*) FROM "{bridge}" b WHERE b."{column}" = f.id) <> 1',
                        **params,
                    )
                    self.assertGreater(facts, 0)
                    self.assertEqual(not_one, 0)

    def test_every_fact_has_lineage(self):
        with self.engine.connect() as conn:
            for fact, bridge, column in LINEAGE_BRIDGES:
                with self.subTest(fact=fact):
                    without = _scalar(
                        conn,
                        f'SELECT count(*) FROM "{fact}" f '
                        f'WHERE NOT EXISTS (SELECT 1 FROM "{bridge}" b WHERE b."{column}" = f.id)',
                    )
                    self.assertEqual(without, 0)

    def test_every_lineage_is_in_exactly_one_bridge(self):
        # Nenhuma origem solta, e nenhuma ligada a dois fatos
        in_bridges = " + ".join(
            f'(SELECT count(*) FROM "{bridge}" b WHERE b.id_lineage = l.id)'
            for _, bridge, _ in LINEAGE_BRIDGES
        )
        with self.engine.connect() as conn:
            total = _scalar(conn, f'SELECT count(*) FROM "{config.TB_LINEAGE}"')
            not_one = _scalar(
                conn, f'SELECT count(*) FROM "{config.TB_LINEAGE}" l WHERE {in_bridges} <> 1'
            )
        self.assertGreater(total, 0)
        self.assertEqual(not_one, 0)

    def test_multisheet_origin_sheet_is_not_null(self):
        # ADR-0007: em Citações, Espécimes e Inventário a aba faz parte da origem. O banco
        # aceita aba NULL (é a do SPP), e o COALESCE da unicidade esconderia a aba perdida.
        # A fonte da ocorrência sai da satélite: o basis_of_record não separa Espécimes da
        # árvore viva do Inventário, e a morta tem outro
        with self.engine.connect() as conn:
            for name, sql in (
                (config.TB_BIBLIOGRAPHIC_CITATION, f"SELECT count(*) FROM {CITATION_WITH_ORIGIN} WHERE TRUE"),
                *(
                    (
                        satellite,
                        f"SELECT count(*) FROM {OCCURRENCE_WITH_ORIGIN} "
                        f'WHERE EXISTS (SELECT 1 FROM "{satellite}" s WHERE s.id = f.id)',
                    )
                    for satellite in (config.TB_OCCURRENCE_ARBORETUM, config.TB_OCCURRENCE_INVENTORY)
                ),
            ):
                with self.subTest(source=name):
                    linked = _scalar(conn, sql)
                    without_sheet = _scalar(conn, sql + " AND l.origin_sheet IS NULL")
                    self.assertGreater(linked, 0)
                    self.assertEqual(without_sheet, 0)

    def test_spp_origin_is_file_and_row(self):
        # O SPP não grava aba: a origem dele é só (arquivo, linha)
        with self.engine.connect() as conn:
            # sem SPP ligado à ponte as duas contagens abaixo dariam 0 e passariam
            linked = _scalar(
                conn,
                f"SELECT count(*) FROM {OCCURRENCE_WITH_ORIGIN} WHERE f.basis_of_record = :b",
                b=config.SPP_BASIS_OF_RECORD,
            )
            with_sheet = _scalar(
                conn,
                f"SELECT count(*) FROM {OCCURRENCE_WITH_ORIGIN} "
                f"WHERE f.basis_of_record = :b AND l.origin_sheet IS NOT NULL",
                b=config.SPP_BASIS_OF_RECORD,
            )
            duplicates = _scalar(
                conn,
                f"SELECT count(*) FROM (SELECT 1 FROM {OCCURRENCE_WITH_ORIGIN} WHERE f.basis_of_record = :b "
                f"GROUP BY l.origin_file, l.origin_row HAVING count(*) > 1) d",
                b=config.SPP_BASIS_OF_RECORD,
            )
        self.assertGreater(linked, 0)
        self.assertEqual(with_sheet, 0)
        self.assertEqual(duplicates, 0)

    # --- Regras dos ADRs ---

    def test_no_placeholders_in_final_text_columns(self):
        # ADR-0008: ausência é NULL, nunca texto de preenchimento
        self._assert_no_placeholders(FINAL_TABLES)

    def test_no_placeholders_in_spp_clean_text_columns(self):
        # ADR-0008 já no clean: a guarda das finais não vê um placeholder que o load
        # transforme ou descarte no caminho
        self._assert_no_placeholders([config.CLN_SPP_TABLE])

    def _assert_no_placeholders(self, tables):
        # As tabelas finais usam text; as recriadas pelo DuckDB, character varying
        with self.engine.connect() as conn:
            columns = conn.execute(
                text(
                    "SELECT table_name, column_name FROM information_schema.columns "
                    "WHERE table_schema = 'public' AND data_type IN ('text', 'character varying') "
                    "AND table_name = ANY(:tables) ORDER BY 1, 2"
                ),
                {"tables": tables},
            ).all()
            self.assertTrue(columns)
            for table, column in columns:
                with self.subTest(column=f"{table}.{column}"):
                    found = conn.execute(
                        text(
                            f'SELECT DISTINCT "{column}" FROM "{table}" '
                            f'WHERE lower(trim("{column}")) = ANY(:placeholders)'
                        ),
                        {"placeholders": PLACEHOLDERS},
                    ).scalars().all()
                    self.assertEqual(found, [])

    def test_parse_status_is_known(self):
        with self.engine.connect() as conn:
            for table in FLAGGED_CLEAN_TABLES:
                with self.subTest(table=table):
                    statuses = set(
                        conn.execute(text(f'SELECT DISTINCT parse_status FROM "{table}"')).scalars()
                    )
                    self.assertLessEqual(statuses, KNOWN_PARSE_STATUSES)

    def test_measurement_status_is_known(self):
        with self.engine.connect() as conn:
            for table in MEASURED_CLEAN_TABLES:
                with self.subTest(table=table):
                    statuses = set(
                        conn.execute(text(f'SELECT DISTINCT measurement_status FROM "{table}"')).scalars()
                    )
                    self.assertTrue(statuses)
                    self.assertLessEqual(statuses, KNOWN_MEASUREMENT_STATUSES)

    def test_measurement_problem_needs_review(self):
        with self.engine.connect() as conn:
            for table in MEASURED_CLEAN_TABLES:
                with self.subTest(table=table):
                    unflagged = _scalar(
                        conn,
                        f'SELECT count(*) FROM "{table}" '
                        f"WHERE measurement_status <> :ok AND needs_review IS NOT TRUE",
                        ok=config.MEASUREMENT_STATUS_OK,
                    )
                    self.assertEqual(unflagged, 0)

    def test_inventory_markers_are_not_flagged_by_themselves(self):
        # Árvore morta, fuste extra e linha de totais não são pendência de identificação;
        # só uma medida que não virou número sinaliza essas linhas
        markers = [config.PARSE_STATUS_DEAD_TREE, config.PARSE_STATUS_EXTRA_STEM, config.PARSE_STATUS_TOTAL_ROW]
        with self.engine.connect() as conn:
            for table in MEASURED_CLEAN_TABLES:
                with self.subTest(table=table):
                    flagged = _scalar(
                        conn,
                        f'SELECT count(*) FROM "{table}" WHERE parse_status = ANY(:markers) '
                        f"AND measurement_status = :ok AND needs_review IS NOT FALSE",
                        markers=markers,
                        ok=config.MEASUREMENT_STATUS_OK,
                    )
                    self.assertEqual(flagged, 0)

    def test_unparseable_needs_review(self):
        unparseable_total = 0
        with self.engine.connect() as conn:
            for table in FLAGGED_CLEAN_TABLES:
                unparseable_total += _scalar(
                    conn,
                    f'SELECT count(*) FROM "{table}" WHERE parse_status = :s',
                    s=PARSE_STATUS_UNPARSEABLE,
                )
                with self.subTest(table=table):
                    unflagged = _scalar(
                        conn,
                        f'SELECT count(*) FROM "{table}" '
                        f"WHERE parse_status = :s AND needs_review IS NOT TRUE",
                        s=PARSE_STATUS_UNPARSEABLE,
                    )
                    self.assertEqual(unflagged, 0)
        # Somado entre as fontes: uma fonte sem unparseable é válida, nenhuma não testa nada
        self.assertGreater(unparseable_total, 0)

    def test_total_rows_are_not_flagged(self):
        # ADR-0012: a linha de totais não representa um táxon, então não entra na lista dos curadores
        with self.engine.connect() as conn:
            total_rows = _scalar(
                conn,
                f'SELECT count(*) FROM "{config.CLN_ARBORETUM_CITATIONS_TABLE}" WHERE parse_status = :s',
                s=config.PARSE_STATUS_TOTAL_ROW,
            )
            flagged = _scalar(
                conn,
                f'SELECT count(*) FROM "{config.CLN_ARBORETUM_CITATIONS_TABLE}" '
                f"WHERE parse_status = :s AND needs_review IS NOT FALSE",
                s=config.PARSE_STATUS_TOTAL_ROW,
            )
        self.assertGreater(total_rows, 0)
        self.assertEqual(flagged, 0)

    def test_no_sp_as_specific_epithet(self):
        with self.engine.connect() as conn:
            sp = _scalar(
                conn,
                f'SELECT count(*) FROM "{config.TB_SPECIES}" '
                f"WHERE lower(trim(epithet)) IN ('sp', 'sp.')",
            )
        self.assertEqual(sp, 0)

    def test_no_identification_qualifier_in_epithet(self):
        # O qualificador é do registro (ADR-0006): nenhuma espécie pode começar com ele
        starts_with_qualifier = re.compile(rf"^{QUALIFIER_PATTERN}(?:\s|$)")
        with self.engine.connect() as conn:
            epithets = conn.execute(
                text(f'SELECT epithet FROM "{config.TB_SPECIES}" WHERE epithet IS NOT NULL')
            ).scalars().all()
        self.assertEqual([e for e in epithets if starts_with_qualifier.match(e)], [])

    def test_spp_qualifier_is_on_the_occurrence(self):
        # Comparação de conjuntos de origem: o qualificador que o clean do SPP traz no epíteto
        # aparece em occurrence, na mesma linha da planilha
        with self.engine.connect() as conn:
            clean_rows = conn.execute(
                text(f'SELECT _source_file, _source_row::bigint, epithet FROM "{config.CLN_SPP_TABLE}"')
            ).all()
            loaded = set(
                conn.execute(
                    text(
                        f"SELECT l.origin_file, l.origin_row::bigint, f.identification_qualifier "
                        f"FROM {OCCURRENCE_WITH_ORIGIN} "
                        f"WHERE f.basis_of_record = :b AND f.identification_qualifier IS NOT NULL"
                    ),
                    {"b": config.SPP_BASIS_OF_RECORD},
                ).all()
            )
        expected = {
            (source_file, source_row, qualifier)
            for (source_file, source_row, _), (_, qualifier) in zip(
                clean_rows, epithet.split_epithet([row[2] for row in clean_rows])
            )
            if qualifier is not None
        }
        self.assertTrue(expected)
        self.assertEqual(loaded, expected)

    def test_null_species_occurrences_are_unparseable_specimens(self):
        # Comparação de conjuntos de origem, não só de contagem. Só Espécimes: no Inventário
        # a árvore morta também fica sem espécie (ver os testes do Inventário)
        with self.engine.connect() as conn:
            loaded = set(
                conn.execute(
                    text(
                        f"SELECT l.origin_file, l.origin_sheet, l.origin_row::bigint FROM {OCCURRENCE_WITH_ORIGIN} "
                        f'JOIN "{config.TB_OCCURRENCE_ARBORETUM}" a ON a.id = f.id '
                        f"WHERE f.id_species IS NULL"
                    )
                ).all()
            )
            unparseable = set(
                conn.execute(
                    text(
                        f'SELECT _source_file, _source_sheet, _source_row::bigint '
                        f'FROM "{config.CLN_ARBORETUM_SPECIMENS_TABLE}" WHERE parse_status = :s'
                    ),
                    {"s": PARSE_STATUS_UNPARSEABLE},
                ).all()
            )
        self.assertTrue(unparseable)
        self.assertEqual(loaded, unparseable)

    def test_no_duplicate_species_including_null_author(self):
        # GROUP BY trata NULLs como iguais, então pega o autor NULL que os índices parciais deixam passar
        with self.engine.connect() as conn:
            duplicates = conn.execute(
                text(
                    f'SELECT id_genus, epithet, infraspecific, id_author, count(*) '
                    f'FROM "{config.TB_SPECIES}" '
                    f"GROUP BY 1, 2, 3, 4 HAVING count(*) > 1"
                )
            ).all()
        self.assertEqual(duplicates, [])

    # Inventário: a carga grava o que a consolidação devolve

    @classmethod
    def _inventory(cls) -> inventory_trees.InventoryTrees:
        # Lida uma vez: a consolidação é a referência, e a carga não pode divergir dela
        if not hasattr(cls, "_consolidated"):
            with db_utils.postgres_duckdb() as con:
                cls._consolidated = inventory_trees.consolidate_trees(
                    *inventory_trees.load_inventory_rows(con)
                )
        return cls._consolidated

    def _inventory_occurrence_by_origin(self) -> dict:
        """{origem: id da occurrence} de todas as origens ligadas a uma árvore do Inventário."""
        with self.engine.connect() as conn:
            rows = conn.execute(
                text(
                    f"SELECT l.origin_file, l.origin_sheet, l.origin_row::bigint, f.id "
                    f"FROM {OCCURRENCE_WITH_ORIGIN} "
                    f'JOIN "{config.TB_OCCURRENCE_INVENTORY}" i ON i.id = f.id'
                )
            ).all()
        return {(file, sheet, row): id_occurrence for file, sheet, row, id_occurrence in rows}

    def test_inventory_has_one_occurrence_per_tree(self):
        trees = self._inventory().trees
        by_origin = self._inventory_occurrence_by_origin()
        with self.engine.connect() as conn:
            satellites = {
                row[0] for row in conn.execute(text(f'SELECT id FROM "{config.TB_OCCURRENCE_INVENTORY}"'))
            }
        tree_ids = [by_origin.get(tree["tree_key"]) for tree in trees]
        self.assertTrue(trees)
        self.assertNotIn(None, tree_ids)
        self.assertEqual(len(trees), len(set(tree_ids)))
        self.assertEqual(set(tree_ids), satellites)

    def test_inventory_links_are_in_the_bridge_with_their_tree(self):
        # Cada vínculo da consolidação aparece uma vez (a origem é única em lineage) e
        # aponta para a mesma occurrence da linha que identifica a árvore
        links = self._inventory().links
        by_origin = self._inventory_occurrence_by_origin()
        self.assertEqual({origin for origin, _ in links}, set(by_origin))
        self.assertEqual(len(links), len(by_origin))
        for origin, tree_key in links:
            with self.subTest(origin=origin):
                self.assertEqual(by_origin[origin], by_origin[tree_key])

    def test_inventory_log_rows_are_not_in_lineage(self):
        log = self._inventory().log
        with self.engine.connect() as conn:
            total_rows = _scalar(
                conn,
                f'SELECT count(*) FROM "{config.CLN_ARBORETUM_INVENTORY_UPDATED_TABLE}" c '
                f'JOIN "{config.TB_LINEAGE}" l ON l.origin_file = c."{config.SOURCE_FILE_COL}" '
                f'AND l.origin_sheet = c."{config.SOURCE_SHEET_COL}" '
                f'AND l.origin_row = c."{config.SOURCE_ROW_COL}" '
                f"WHERE c.parse_status = :s",
                s=config.PARSE_STATUS_TOTAL_ROW,
            )
        self.assertEqual(total_rows, 0)
        self.assertTrue(log)
        self.assertEqual(set(), {entry["origin_key"] for entry in log} & set(self._inventory_occurrence_by_origin()))

    def test_inventory_dead_tree_has_no_species_and_no_point(self):
        dead = sum(tree["is_dead"] for tree in self._inventory().trees)
        with self.engine.connect() as conn:
            loaded_dead, with_species, with_point = conn.execute(
                text(
                    f'SELECT count(*), count(o.id_species), count(o.coordinates) FROM "{config.TB_OCCURRENCE}" o '
                    f'JOIN "{config.TB_OCCURRENCE_INVENTORY}" i ON i.id = o.id '
                    f"WHERE o.basis_of_record = :b"
                ),
                {"b": config.ARBORETUM_INVENTORY_DEAD_TREE_BASIS_OF_RECORD},
            ).one()
        self.assertGreater(dead, 0)
        self.assertEqual(loaded_dead, dead)
        self.assertEqual(with_species, 0)
        self.assertEqual(with_point, 0)

    def test_inventory_null_species_is_dead_or_unnamed(self):
        # Fora a morta, só a árvore sem gênero e sem epíteto fica sem espécie: nome que não
        # resolve faz o load falhar, então não pode aparecer aqui
        expected = {
            tree["tree_key"] for tree in self._inventory().trees
            if tree["is_dead"] or (tree["genus"] is None and tree["epithet"] is None)
        }
        by_origin = self._inventory_occurrence_by_origin()
        with self.engine.connect() as conn:
            null_ids = {
                row[0] for row in conn.execute(
                    text(
                        f'SELECT o.id FROM "{config.TB_OCCURRENCE}" o '
                        f'JOIN "{config.TB_OCCURRENCE_INVENTORY}" i ON i.id = o.id WHERE o.id_species IS NULL'
                    )
                )
            }
        self.assertTrue(expected)
        self.assertEqual(null_ids, {by_origin[tree_key] for tree_key in expected})

    def test_inventory_point_is_the_field_coordinate(self):
        # A viva com linha de tabela_campo tem o ponto do clean dessa linha; a comparação é
        # exata porque o load manda o repr do float (ver coordinates.py)
        with self.engine.connect() as conn:
            expected, matching = conn.execute(
                text(
                    f"SELECT count(*), count(*) FILTER (WHERE ST_X(f.coordinates::geometry) = c.longitude "
                    f"AND ST_Y(f.coordinates::geometry) = c.latitude) "
                    f"FROM {OCCURRENCE_WITH_ORIGIN} "
                    f'JOIN "{config.CLN_ARBORETUM_INVENTORY_FIELD_TABLE}" c '
                    f'ON c."{config.SOURCE_FILE_COL}" = l.origin_file '
                    f'AND c."{config.SOURCE_SHEET_COL}" = l.origin_sheet '
                    f'AND c."{config.SOURCE_ROW_COL}" = l.origin_row '
                    f"WHERE f.basis_of_record = :b AND c.latitude IS NOT NULL AND c.longitude IS NOT NULL"
                ),
                {"b": config.ARBORETUM_SPECIMENS_BASIS_OF_RECORD},
            ).one()
            with_point = _scalar(
                conn,
                f'SELECT count(o.coordinates) FROM "{config.TB_OCCURRENCE}" o '
                f'JOIN "{config.TB_OCCURRENCE_INVENTORY}" i ON i.id = o.id',
            )
        self.assertGreater(expected, 0)
        self.assertEqual(matching, expected)
        # Nenhuma outra árvore tem ponto: a só de Atualizada e a morta ficam NULL
        self.assertEqual(with_point, expected)

    def test_inventory_stem_numbers_are_contiguous(self):
        with self.engine.connect() as conn:
            satellites = _scalar(conn, f'SELECT count(*) FROM "{config.TB_OCCURRENCE_INVENTORY}"')
            not_contiguous = _scalar(
                conn,
                f'SELECT count(*) FROM (SELECT id_occurrence FROM "{config.TB_STEM_MEASUREMENT}" '
                f"GROUP BY id_occurrence HAVING min(stem_number) <> 1 OR max(stem_number) <> count(*)) s",
            )
            with_stems = _scalar(
                conn, f'SELECT count(DISTINCT id_occurrence) FROM "{config.TB_STEM_MEASUREMENT}"'
            )
        self.assertEqual(not_contiguous, 0)
        self.assertEqual(with_stems, satellites)

    def test_inventory_review_items_are_the_tree_reasons(self):
        # Toda árvore com motivo tem exatamente as pendências do ETL abertas correspondentes,
        # e só elas: nada resolvido depois de duas rodadas iguais, nada fora do Inventário
        by_origin = self._inventory_occurrence_by_origin()
        separator = config.ARBORETUM_INVENTORY_REVIEW_REASON_SEPARATOR
        expected = [
            (by_origin[tree["tree_key"]], reason, config.REVIEW_ITEM_STATUS_OPEN)
            for tree in self._inventory().trees if tree["review_reason"] is not None
            for reason in tree["review_reason"].split(separator)
        ]
        with self.engine.connect() as conn:
            loaded = conn.execute(
                text(
                    f'SELECT id_occurrence, reason, status FROM "{config.TB_REVIEW_ITEM}" '
                    f"WHERE source = :etl"
                ),
                {"etl": config.REVIEW_ITEM_SOURCE_ETL},
            ).all()
        self.assertTrue(expected)
        self.assertEqual(sorted(expected), sorted(tuple(row) for row in loaded))

    def test_review_item_points_to_exactly_one_record(self):
        with self.engine.connect() as conn:
            bad = _scalar(
                conn,
                f'SELECT count(*) FROM "{config.TB_REVIEW_ITEM}" '
                f"WHERE (id_occurrence IS NULL) = (id_bibliographic_citation IS NULL)",
            )
        self.assertEqual(bad, 0)

    def test_occurrence_inventory_has_no_review_columns(self):
        # A revisão mora em review_item; o needs_review das cln_* é interno do ETL
        with self.engine.connect() as conn:
            columns = {
                row[0] for row in conn.execute(
                    text(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema = 'public' AND table_name = :t"
                    ),
                    {"t": config.TB_OCCURRENCE_INVENTORY},
                )
            }
        self.assertTrue(columns)
        self.assertEqual(set(), columns & {"needs_review", "review_reason"})

    # --- Coerência da sinalização (sem teto: needs_review é a lista dos curadores) ---

    def test_flagged_rows_have_origin_and_status(self):
        with self.engine.connect() as conn:
            for table in FLAGGED_CLEAN_TABLES:
                with self.subTest(table=table):
                    incoherent = _scalar(
                        conn,
                        f'SELECT count(*) FROM "{table}" WHERE needs_review '
                        f"AND (_source_file IS NULL OR _source_sheet IS NULL "
                        f"OR _source_row IS NULL OR parse_status IS NULL)",
                    )
                    self.assertEqual(incoherent, 0)

    def test_parse_status_counts_add_up_to_total(self):
        with self.engine.connect() as conn:
            for table in FLAGGED_CLEAN_TABLES:
                with self.subTest(table=table):
                    total = _scalar(conn, f'SELECT count(*) FROM "{table}"')
                    by_status = _scalar(
                        conn,
                        f'SELECT sum(n) FROM (SELECT count(*) AS n FROM "{table}" '
                        f"WHERE parse_status IS NOT NULL GROUP BY parse_status) s",
                    )
                    self.assertEqual(by_status, total)


if __name__ == "__main__":
    unittest.main()
