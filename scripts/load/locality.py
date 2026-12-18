import pandas as pd

try:
    from scripts.db.db_utils import read_dataframe_from_postgres, write_dataframe_to_postgres
    from scripts.clean.clean_arboreto_lista_sps import _normalize_geographic_distribution
    import scripts.config as config
except ImportError:
    from ..db.db_utils import read_dataframe_from_postgres, write_dataframe_to_postgres
    from ..clean.clean_arboreto_lista_sps import _normalize_geographic_distribution
    from .. import config


def build_locality_tables(df_lista: pd.DataFrame) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Extrai localidades normalizadas de geographic_distribution e gera:
1. df_localities: catálogo deduplicado para a tabela 'locality'
2. df_species_locality: vínculo deduplicado entre espécie (ADR-0015) e localidade
    """
    rows: list[dict] = []

    for _, row in df_lista.iterrows():
        raw_geo = row.get("geographic_distribution")
        if raw_geo is None or (isinstance(raw_geo, float) and pd.isna(raw_geo)):
            continue

        genus = str(row.get("genus") or "").strip()
        specific_epithet = str(row.get("specific_epithet") or "").strip()
        infraspecific_epithet = str(row.get("infraspecific_epithet") or "").strip()
        author = str(row.get("author") or "").strip()

        if not any((genus, specific_epithet, infraspecific_epithet, author)):
            continue

        species_key_adr0015 = (
            f"{genus.lower()}|"
            f"{specific_epithet.lower()}|"
            f"{infraspecific_epithet.lower()}|"
            f"{author.lower()}"
        )

        parts = [p.strip() for p in str(raw_geo).split(",") if p.strip()]
        seen_in_row: set[str] = set()

        for part in parts:
            norm_part = _normalize_geographic_distribution(part)
            if not norm_part:
                continue
            for token in [t.strip() for t in norm_part.split(",") if t.strip()]:
                if token not in seen_in_row:
                    seen_in_row.add(token)
                    rows.append({
                        "species_key_adr0015": species_key_adr0015,
                        "genus": row.get("genus"),
                        "specific_epithet": row.get("specific_epithet"),
                        "infraspecific_epithet": row.get("infraspecific_epithet"),
                        "author": row.get("author"),
                        "locality_name": token,
                        "_source_row": row.get("_source_row"),
                    })

    exploded = pd.DataFrame(rows)
    if exploded.empty:
        return (
            pd.DataFrame(columns=["locality_name"]),
            pd.DataFrame(columns=["species_key_adr0015", "locality_name", "_source_row"]),
        )

    df_localities = (
        exploded[["locality_name"]]
        .drop_duplicates()
        .sort_values("locality_name")
        .reset_index(drop=True)
    )

    df_species_locality = (
        exploded[["species_key_adr0015", "locality_name", "_source_row"]]
        .drop_duplicates(subset=["species_key_adr0015", "locality_name"])
        .sort_values(["locality_name", "species_key_adr0015"])
        .reset_index(drop=True)
    )

    return df_localities, df_species_locality