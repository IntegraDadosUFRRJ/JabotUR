"""
Coordenada das ocorrências (occurrence.coordinates, geography(Point, 4326)).

O upsert_rows não serve para esta coluna: o DuckDB não tem o tipo geography e manda o
valor do ON CONFLICT como texto, que o Postgres recusa. Aqui o UPDATE inteiro é montado
como texto e executado no próprio Postgres (postgres_execute), onde ST_MakePoint existe.
O postgres_execute entra na transação aberta por db_utils.transaction(): um erro depois
dele, ainda no bloco, desfaz a coordenada junto com o resto do load.
"""

import math
from collections import Counter

import scripts.config as config
from scripts.db import db_utils


def _validate_point(point) -> None:
    # Os valores entram no SQL como texto: só int e float finitos passam, o que fecha
    # a porta a injeção; a faixa só pega troca de latitude e longitude quando a longitude
    # passa de 90 em módulo (no Jardim, lon ~ -43,7 e lat ~ -22,8, a troca passaria)
    if not isinstance(point, tuple) or len(point) != 3:
        raise ValueError(f"ponto deve ser a tupla (id, longitude, latitude): {point!r}")
    id_occurrence, longitude, latitude = point
    # type() e não isinstance(): bool é subclasse de int, e numpy.int64/float64 não são
    # os tipos que o load entrega
    if type(id_occurrence) is not int:
        raise ValueError(f"id de ocorrência deve ser int: {point!r}")
    if type(longitude) is not float or type(latitude) is not float:
        raise ValueError(f"longitude e latitude devem ser float: {point!r}")
    if not (math.isfinite(longitude) and math.isfinite(latitude)):
        raise ValueError(f"longitude e latitude devem ser finitas: {point!r}")
    if not -180.0 <= longitude <= 180.0:
        raise ValueError(f"longitude fora de [-180, 180]: {point!r}")
    if not -90.0 <= latitude <= 90.0:
        raise ValueError(f"latitude fora de [-90, 90]: {point!r}")


def _update_statement(points: list[tuple[int, float, float]]) -> str:
    # repr() do float é o menor decimal que volta ao mesmo double: ST_X/ST_Y devolvem
    # exatamente o valor enviado
    values = ", ".join(
        f"({id_occurrence!r}, {longitude!r}, {latitude!r})"
        for id_occurrence, longitude, latitude in points
    )
    table = (
        f"{db_utils._quote_identifier(config.POSTGRES_SCHEMA)}."
        f"{db_utils._quote_identifier(config.TB_OCCURRENCE)}"
    )
    return (
        f"UPDATE {table} AS o "
        f"SET {db_utils._quote_identifier(config.OCCURRENCE_COORDINATES_COL)} = "
        f"ST_SetSRID(ST_MakePoint(v.lon, v.lat), {config.COORDINATES_SRID})::geography "
        f"FROM (VALUES {values}) AS v(id, lon, lat) "
        "WHERE o.id = v.id"
    )


def set_point_coordinates(con, points: list[tuple[int, float, float]]) -> None:
    """Grava occurrence.coordinates das ocorrências da lista, num único UPDATE no Postgres.

    points: tuplas (id, longitude, latitude), longitude primeiro, como no ST_MakePoint.
    Tipo diferente de int/float, NaN, infinito ou coordenada fora da faixa é ValueError,
    antes de qualquer SQL; id repetido na lista também. Só as ocorrências da lista mudam; id que não existe em
    occurrence não grava nada, sem erro. Sem pontos, não faz nada.
    Não abre transação própria: o load chama dentro de db_utils.transaction().
    """
    if not points:
        return
    for point in points:
        _validate_point(point)
    # Com o mesmo id duas vezes no VALUES, o UPDATE ... FROM grava um dos pontos sem dizer
    # qual; qual vale é decisão de dado, como no upsert_rows
    counts = Counter(point[0] for point in points)
    repeated = sorted(id_occurrence for id_occurrence, n in counts.items() if n > 1)
    if repeated:
        raise ValueError(f"coordenadas com id de ocorrência repetido: {repeated[:10]}")
    statement = _update_statement(points).replace("'", "''")
    con.execute(f"CALL postgres_execute('{config.DUCKDB_POSTGRES_ALIAS}', '{statement}')")
