"""Gravação de occurrence.coordinates em lote (scripts/load/coordinates.py).

A validação e o SQL montado rodam sempre, sem banco. Os testes de banco só rodam num
banco cujo nome termina em "_test":
    POSTGRES_DB=jabotur_test python -m unittest discover -s tests -v
Eles usam a tabela occurrence real com ids reservados ao teste, apagados antes e depois.
"""

import contextlib
import io
import unittest
from unittest import mock

import numpy as np
from sqlalchemy import text

import scripts.config as config
from scripts.db import db_utils
from scripts.db.init_postgres import init_postgres
from scripts.load import coordinates
from tests import db_test_support

SKIP_REASON = (
    None
    if config.POSTGRES_DB.endswith(db_test_support.TEST_DATABASE_SUFFIX)
    else f"POSTGRES_DB={config.POSTGRES_DB!r} não é banco de teste"
)
# Bem acima dos ids que o pipeline gera, para não colidir com ocorrências carregadas
TEST_IDS = (2_000_000_001, 2_000_000_002, 2_000_000_003)


class TestValidation(unittest.TestCase):
    """Roda sempre, sem banco: nenhum ponto inválido chega ao con."""

    def assert_rejected(self, point):
        con = mock.Mock()
        with self.assertRaises(ValueError):
            coordinates.set_point_coordinates(con, [(1, -43.6, -22.7), point])
        con.execute.assert_not_called()

    def test_wrong_types_are_rejected(self):
        for point in (
            ("1", -43.6, -22.7),
            (True, -43.6, -22.7),
            (np.int64(1), -43.6, -22.7),
            (1, -43, -22.7),
            (1, "-43.6", -22.7),
            (1, -43.6, np.float64(-22.7)),
            (1, -43.6, None),
            [1, -43.6, -22.7],
            (1, -43.6),
        ):
            with self.subTest(point=point):
                self.assert_rejected(point)

    def test_nan_and_infinity_are_rejected(self):
        for point in (
            (1, float("nan"), -22.7),
            (1, -43.6, float("nan")),
            (1, float("inf"), -22.7),
            (1, -43.6, float("-inf")),
        ):
            with self.subTest(point=point):
                self.assert_rejected(point)

    def test_out_of_range_is_rejected(self):
        for point in ((1, -180.1, 0.0), (1, 180.1, 0.0), (1, 0.0, -90.1), (1, 0.0, 90.1)):
            with self.subTest(point=point):
                self.assert_rejected(point)

    def test_range_limits_are_accepted(self):
        con = mock.Mock()
        coordinates.set_point_coordinates(con, [(1, -180.0, -90.0), (2, 180.0, 90.0)])
        con.execute.assert_called_once()

    def test_repeated_id_is_rejected(self):
        # Mesmo com o mesmo ponto: o UPDATE não diz qual das linhas repetidas aplicou
        for points in (
            [(1, -43.6, -22.7), (2, -43.5, -22.5), (1, -43.4, -22.4)],
            [(1, -43.6, -22.7), (1, -43.6, -22.7)],
        ):
            with self.subTest(points=points):
                con = mock.Mock()
                with self.assertRaisesRegex(ValueError, r"repetido: \[1\]"):
                    coordinates.set_point_coordinates(con, points)
                con.execute.assert_not_called()

    def test_empty_list_does_nothing(self):
        con = mock.Mock()
        coordinates.set_point_coordinates(con, [])
        con.execute.assert_not_called()


class TestStatement(unittest.TestCase):
    """Roda sempre, sem banco."""

    def test_update_puts_longitude_first_and_quotes_table(self):
        statement = coordinates._update_statement([(7, -43.68, -22.76), (8, -43.5, -22.5)])
        self.assertEqual(
            statement,
            'UPDATE "public"."occurrence" AS o '
            f'SET "{config.OCCURRENCE_COORDINATES_COL}" = '
            f"ST_SetSRID(ST_MakePoint(v.lon, v.lat), {config.COORDINATES_SRID})::geography "
            "FROM (VALUES (7, -43.68, -22.76), (8, -43.5, -22.5)) AS v(id, lon, lat) "
            "WHERE o.id = v.id",
        )

    def test_call_goes_to_postgres_alias(self):
        con = mock.Mock()
        coordinates.set_point_coordinates(con, [(7, -43.68, -22.76)])
        sent = con.execute.call_args.args[0]
        self.assertTrue(sent.startswith(f"CALL postgres_execute('{config.DUCKDB_POSTGRES_ALIAS}', 'UPDATE "))
        self.assertIn("(VALUES (7, -43.68, -22.76))", sent)


@unittest.skipUnless(SKIP_REASON is None, SKIP_REASON or "")
class TestCoordinatesInPostgres(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        db_test_support.require_test_database()
        with contextlib.redirect_stdout(io.StringIO()):
            init_postgres()
        cls.engine = db_utils.get_connection()

    @classmethod
    def tearDownClass(cls):
        db_utils.dispose_connections()

    def setUp(self):
        db_test_support.require_test_database()
        self._delete_test_rows()
        with self.engine.begin() as conn:
            for id_occurrence in TEST_IDS:
                conn.execute(text(f'INSERT INTO "{config.TB_OCCURRENCE}" (id) VALUES ({id_occurrence})'))

    def tearDown(self):
        self._delete_test_rows()

    def _delete_test_rows(self):
        ids = ", ".join(str(i) for i in TEST_IDS)
        with self.engine.begin() as conn:
            conn.execute(text(f'DELETE FROM "{config.TB_OCCURRENCE}" WHERE id IN ({ids})'))

    def _stored_points(self) -> dict:
        # {id: (ST_X, ST_Y)}, com (None, None) para coordenada NULL
        ids = ", ".join(str(i) for i in TEST_IDS)
        with self.engine.connect() as conn:
            rows = conn.execute(text(
                f'SELECT id, ST_X("{config.OCCURRENCE_COORDINATES_COL}"::geometry), '
                f'ST_Y("{config.OCCURRENCE_COORDINATES_COL}"::geometry) '
                f'FROM "{config.TB_OCCURRENCE}" WHERE id IN ({ids}) ORDER BY id'
            ))
            return {row[0]: (row[1], row[2]) for row in rows}

    def _set(self, points):
        with db_utils.postgres_duckdb() as con:
            with db_utils.transaction(con):
                coordinates.set_point_coordinates(con, points)

    def test_round_trip_is_idempotent_and_leaves_other_rows_null(self):
        points = [(TEST_IDS[0], -43.684567891234, -22.761234567891), (TEST_IDS[1], -43.5, -22.5)]
        expected = {
            TEST_IDS[0]: (-43.684567891234, -22.761234567891),
            TEST_IDS[1]: (-43.5, -22.5),
            TEST_IDS[2]: (None, None),
        }
        self._set(points)
        self.assertEqual(self._stored_points(), expected)
        self._set(points)
        self.assertEqual(self._stored_points(), expected)

    def test_error_inside_transaction_rolls_back(self):
        with db_utils.postgres_duckdb() as con:
            with self.assertRaisesRegex(RuntimeError, "erro proposital"):
                with db_utils.transaction(con):
                    coordinates.set_point_coordinates(con, [(TEST_IDS[0], -43.5, -22.5)])
                    raise RuntimeError("erro proposital")
        self.assertEqual(self._stored_points()[TEST_IDS[0]], (None, None))

    def test_sees_occurrence_inserted_earlier_in_same_transaction(self):
        # O load da próxima etapa insere a ocorrência e grava a coordenada no mesmo bloco
        self._delete_test_rows()
        with db_utils.postgres_duckdb() as con:
            with db_utils.transaction(con):
                db_utils.upsert_rows(con, config.TB_OCCURRENCE, [{"id": TEST_IDS[0], "id_species": None}])
                coordinates.set_point_coordinates(con, [(TEST_IDS[0], -43.5, -22.5)])
        self.assertEqual(self._stored_points(), {TEST_IDS[0]: (-43.5, -22.5)})


if __name__ == "__main__":
    unittest.main()
