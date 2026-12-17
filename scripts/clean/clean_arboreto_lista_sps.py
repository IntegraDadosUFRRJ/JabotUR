import re
import duckdb
import pandas as pd

try:
    from scripts.db.db_utils import read_dataframe_from_postgres, write_dataframe_to_postgres
    from scripts.transforms.scientific_name import parse_scientific_name
    import scripts.config as config
except ImportError:
    from ..db.db_utils import read_dataframe_from_postgres, write_dataframe_to_postgres
    from ..transforms.scientific_name import parse_scientific_name
    from .. import config


def parse_nome_cientifico_series(series: pd.Series) -> pd.DataFrame:
    rows = [parse_scientific_name(val) for val in series]
    parsed_df = pd.DataFrame(rows)
    return pd.DataFrame({
        "genero": parsed_df.get("genus"),
        "epiteto_especifico": parsed_df.get("epithet"),
        "infraespecifico": parsed_df.get("infraspecific"),
        "autor": parsed_df.get("author"),
    })


_PARENS_RE = re.compile(r"\([^)]*\)")
_DIRECTIONAL_PREFIX_RE = re.compile(
    r"^(?:[NSEW]\.\s*|(?:North|South|East|West|Central|NE\.|NW\.|SE\.|SW\.)\s+)+",
    flags=re.IGNORECASE,
)
_MULTI_SPACE_RE = re.compile(r"\s+")

LOCALITY_MACRO_MAP = {
    "bolivia": "Bolivia",
    "brazil": "Brazil",
    "brasil": "Brazil",
    "tropical africa": "Africa",
    "africa": "Africa",
    "central mexico": "Mexico",
    "mexico": "Mexico",
}

# Ordenado do mais específico para o mais geral para evitar falsos matches
LOCALITY_CONTAINS_RULES = [
    ("tropical africa", "Africa"),
    ("africa", "Africa"),
    ("central mexico", "Mexico"),
    ("mexico", "Mexico"),
]


def _clean_locality_token(token: str) -> str:
    cleaned = _DIRECTIONAL_PREFIX_RE.sub("", token.strip())
    cleaned = _MULTI_SPACE_RE.sub(" ", cleaned).strip(" &.;-")
    return cleaned


def _map_single_locality(part: str) -> str:
    cleaned = _clean_locality_token(part)
    if not cleaned:
        return ""

    lowered = cleaned.lower()

    if lowered in LOCALITY_MACRO_MAP:
        return LOCALITY_MACRO_MAP[lowered]

    for needle, macro in LOCALITY_CONTAINS_RULES:
        if needle in lowered:
            return macro

    return cleaned


def split_geographic_distribution(raw_value: str | None) -> list[str]:
    if raw_value is None or (isinstance(raw_value, float) and pd.isna(raw_value)):
        return []

    without_parens = _PARENS_RE.sub(" ", str(raw_value))
    chunks = [part.strip() for part in re.split(r"[,;]+", without_parens) if part.strip()]
    if not chunks:
        return []

    expanded: list[str] = []
    for chunk in chunks:
        range_parts = re.split(r"\s+to\s+", chunk, flags=re.IGNORECASE)
        for item in range_parts:
            mapped = _map_single_locality(item)
            if mapped and mapped not in expanded:
                expanded.append(mapped)

    return expanded


def _normalize_geographic_distribution(raw_value: str | None) -> str | None:
    deduped = split_geographic_distribution(raw_value)
    if not deduped:
        return None
    return ", ".join(deduped)


def filter_lista_sps(df: pd.DataFrame) -> pd.DataFrame:
    con = duckdb.connect()
    con.register("raw_sps", df)

    sql = """
    SELECT
        _source_file,
        _source_sheet,
        _source_row,
        trim(coalesce("Família", '')) AS family_raw,
        trim(coalesce("Espécie", '')) AS species_raw,
        trim(coalesce("Distribuição", '')) AS origin_raw,
        trim(coalesce("Grau de ameaça", '')) AS conservation_status_raw,
        trim(coalesce("Domínios Fitogeográficos", '')) AS phytogeographic_domains_raw,
        trim(coalesce("Endemismo", '')) AS endemismo_raw,
        trim(coalesce("Distribuição geográfica", '')) AS geographic_distribution_raw,
        NULLIF(trim(coalesce("Unnamed: 11", '')), '') AS note_extra
    FROM raw_sps
    WHERE _source_row NOT BETWEEN 215 AND 217
      AND trim(coalesce("Família", '')) <> ''
      AND trim(coalesce("Espécie", '')) <> ''
    """
    filtered = con.execute(sql).df()
    con.close()
    return filtered


def transform(df: pd.DataFrame) -> pd.DataFrame:
    base = filter_lista_sps(df).reset_index(drop=True)
    parsed = parse_nome_cientifico_series(base["species_raw"])

    out = pd.DataFrame({
        "_source_file": base["_source_file"],
        "_source_sheet": base["_source_sheet"],
        "_source_row": base["_source_row"],
        "family": base["family_raw"].replace("", None),
        "genus": parsed.get("genero"),
        "specific_epithet": parsed.get("epiteto_especifico"),
        "infraspecific_epithet": parsed.get("infraespecifico"),
        "author": parsed.get("autor"),
        "origin": base["origin_raw"].replace("", None),
        "conservation_status": base["conservation_status_raw"].replace("", None),
        "phytogeographic_domains": base["phytogeographic_domains_raw"].replace("", None),
        "is_endemic": base["endemismo_raw"].replace("", None),
        "geographic_distribution": base["geographic_distribution_raw"].apply(
            _normalize_geographic_distribution
        ),
        "note_extra": base["note_extra"],
    })
    out["_cleaned_at"] = pd.Timestamp.now(tz="UTC")
    return out


def load_clean(df: pd.DataFrame) -> None:
    write_dataframe_to_postgres(df, config.CLN_ARBORETO_LISTA_SPS_TABLE, mode="replace")
    loaded_df = read_dataframe_from_postgres(config.CLN_ARBORETO_LISTA_SPS_TABLE)
    print(
        f"[clean_arboreto_lista_sps] {config.CLN_ARBORETO_LISTA_SPS_TABLE}: "
        f"{len(loaded_df)} linhas carregadas."
    )


def compare_lista_sps_with_specimens(
    df_lista: pd.DataFrame,
    df_specimens: pd.DataFrame,
) -> pd.DataFrame:
    """Compara cln_arboreto_lista_sps com espécimes ignorando 'author' no pareamento,
    mas preservando 'author' na chave de espécie (ADR-0015) e ignorando 'match_key' vazio ('||').
    """
    con = duckdb.connect()
    con.register("lista_sps", df_lista)
    con.register("specimens", df_specimens)

    sql = """
    WITH lista_raw AS (
        SELECT
            _source_row AS lista_source_row,
            family AS lista_family,
            genus,
            specific_epithet,
            infraspecific_epithet,
            author AS lista_author,
            lower(trim(coalesce(genus, ''))) || '|' ||
            lower(trim(coalesce(specific_epithet, ''))) || '|' ||
            lower(trim(coalesce(infraspecific_epithet, ''))) AS match_key,
            lower(trim(coalesce(genus, ''))) || '|' ||
            lower(trim(coalesce(specific_epithet, ''))) || '|' ||
            lower(trim(coalesce(infraspecific_epithet, ''))) || '|' ||
            lower(trim(coalesce(author, ''))) AS species_key_adr0015
        FROM lista_sps
    ),
    lista_prep AS (
        SELECT *
        FROM lista_raw
        WHERE match_key IS NOT NULL AND match_key <> '||'
    ),
    spec_raw AS (
        SELECT
            _source_row AS spec_source_row,
            genus,
            specific_epithet,
            infraspecific_epithet,
            author AS spec_author,
            lower(trim(coalesce(genus, ''))) || '|' ||
            lower(trim(coalesce(specific_epithet, ''))) || '|' ||
            lower(trim(coalesce(infraspecific_epithet, ''))) AS match_key,
            lower(trim(coalesce(genus, ''))) || '|' ||
            lower(trim(coalesce(specific_epithet, ''))) || '|' ||
            lower(trim(coalesce(infraspecific_epithet, ''))) || '|' ||
            lower(trim(coalesce(author, ''))) AS species_key_adr0015
        FROM specimens
    ),
    spec_prep AS (
        SELECT *
        FROM spec_raw
        WHERE match_key IS NOT NULL AND match_key <> '||'
    )
    SELECT
        coalesce(l.match_key, s.match_key) AS match_key,
        coalesce(l.species_key_adr0015, s.species_key_adr0015) AS species_key_adr0015,
        l.lista_source_row,
        s.spec_source_row,
        coalesce(l.genus, s.genus) AS genus,
        coalesce(l.specific_epithet, s.specific_epithet) AS specific_epithet,
        coalesce(l.infraspecific_epithet, s.infraspecific_epithet) AS infraspecific_epithet,
        l.lista_author,
        s.spec_author,
        CASE
            WHEN l.match_key IS NOT NULL AND s.match_key IS NOT NULL THEN 'matched'
            WHEN l.match_key IS NOT NULL AND s.match_key IS NULL THEN 'only_in_lista_sps'
            ELSE 'only_in_specimens'
        END AS comparison_status,
        (
            l.match_key IS NOT NULL
            AND s.match_key IS NOT NULL
            AND lower(trim(coalesce(l.lista_author, ''))) <> lower(trim(coalesce(s.spec_author, '')))
        ) AS author_diff
    FROM lista_prep l
    FULL OUTER JOIN spec_prep s
        ON l.match_key = s.match_key
    ORDER BY comparison_status, genus, specific_epithet
    """
    result = con.execute(sql).df()
    con.close()
    return result