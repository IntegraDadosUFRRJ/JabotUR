"""
Grava o Inventário do arboreto a partir da consolidação (inventory_trees), uma árvore por
occurrence:
  - núcleo taxonômico compartilhado: phylum, family, genus, author, species;
  - occurrence (base) + occurrence_inventory (satélite, também para a árvore morta);
  - stem_measurement (um registro por fuste);
  - lineage + occurrence_lineage: todas as linhas de origem da árvore (N:1);
  - occurrence.coordinates das árvores com latitude e longitude;
  - review_item: uma pendência do ETL por árvore e motivo, aberta e resolvida pela carga.

A carga não muda nenhuma regra da consolidação: grava o que ela devolve. As linhas do log
da consolidação não entram no banco; ficam só na saída do load.
"""

import scripts.config as config
from scripts.db import db_utils
from scripts.load import coordinates, inventory_trees, lineage, taxonomy

# ADR-0003: morfo-espécie e unparseable nunca reconciliam entre fontes. O clean do
# Inventário não tem reconcile_across_sources, então a regra sai da parse_status
NON_RECONCILING_PARSE_STATUSES = {config.PARSE_STATUS_MORPHOSPECIES, config.PARSE_STATUS_UNPARSEABLE}


def prepare(trees: list[dict]) -> list[dict]:
    out = []
    for tree in trees:
        epithet = tree["epithet"]
        if tree["parse_status"] in NON_RECONCILING_PARSE_STATUSES and epithet is not None:
            _, source_sheet, source_row = tree["tree_key"]
            epithet = epithet + lineage.origin_suffix(source_sheet, source_row)
        out.append({**tree, "phylum_name": None, "epithet": epithet})
    return out


def _species_key(tree: dict) -> tuple:
    return (
        taxonomy._none_if_nan(tree["genus"]),
        taxonomy._none_if_nan(tree["epithet"]),
        taxonomy._none_if_nan(tree["infraspecific"]),
        taxonomy._none_if_nan(tree["author"]),
    )


def build_occurrence_inventory(existing_keys_to_id: dict, next_id: int, trees: list[dict], species_ids: dict):
    """(occurrence, occurrence_inventory, stem_measurement, pontos, {tree_key: id}).

    existing_keys_to_id: {origem: id da occurrence} já gravado; a árvore reaproveita o id
    pela tree_key e, sem ele, recebe next_id em diante, na ordem das árvores.
    """
    existing_keys_to_id = dict(existing_keys_to_id)
    occurrence_rows, satellite_rows, stem_rows, points = [], [], [], []
    tree_ids = {}
    for tree in trees:
        species_key = _species_key(tree)
        # A morta não tem nome; sem gênero e sem epíteto o taxonomy não cria espécie
        unidentified = tree["is_dead"] or (species_key[0] is None and species_key[1] is None)
        id_species = None if unidentified else species_ids.get(species_key)
        # A taxonomia é montada a partir destas mesmas árvores: nome sem espécie é bug, e
        # pular a árvore deixaria os vínculos dela sem fato
        if id_species is None and not unidentified:
            raise ValueError(
                f"árvore {tree['tree_key']!r}: espécie {species_key!r} não encontrada na taxonomia"
            )

        tree_key = tree["tree_key"]
        if tree_key in existing_keys_to_id:
            occurrence_id = existing_keys_to_id[tree_key]
        else:
            occurrence_id = next_id
            existing_keys_to_id[tree_key] = occurrence_id
            next_id += 1
        tree_ids[tree_key] = occurrence_id

        # coordinates fica fora do upsert: o DuckDB não tem o tipo geography (ver coordinates.py)
        occurrence_rows.append(
            {
                "id": occurrence_id,
                "id_species": id_species,
                "basis_of_record": tree["basis_of_record"],
                "identification_qualifier": tree["identification_qualifier"],
            }
        )
        satellite_rows.append(
            {
                "id": occurrence_id,
                "registration_number": tree["registration_number"],
                "gps_point": tree["gps_point"],
                "flower": tree["flower"],
                "fruit": tree["fruit"],
                "bole_height_m": tree["bole_height_m"],
                "total_height_m": tree["total_height_m"],
            }
        )
        stem_rows.extend(
            {"id_occurrence": occurrence_id, "stem_number": stem["stem_number"], "gbh_cm": stem["gbh_cm"]}
            for stem in tree["stems"]
        )
        if tree["latitude"] is not None and tree["longitude"] is not None:
            points.append((occurrence_id, tree["longitude"], tree["latitude"]))
    return occurrence_rows, satellite_rows, stem_rows, points, tree_ids


def _tree_reasons(tree: dict) -> list[str]:
    # A consolidação junta os motivos já ordenados; a pendência guarda um por linha
    if tree["review_reason"] is None:
        return []
    return tree["review_reason"].split(config.ARBORETUM_INVENTORY_REVIEW_REASON_SEPARATOR)


def _review_item_row(item_id, occurrence_id, reason, note, status) -> dict:
    # Mesma ordem de colunas em toda linha: o upsert_rows exige
    return {
        "id": item_id,
        "id_occurrence": occurrence_id,
        "id_bibliographic_citation": None,
        "reason": reason,
        "note": note,
        "source": config.REVIEW_ITEM_SOURCE_ETL,
        "status": status,
    }


def build_review_items(existing_items: list[dict], next_id: int, trees: list[dict], tree_ids: dict) -> list[dict]:
    """Linhas de review_item a gravar: só as novas e as que mudam de status.
    existing_items: review_item já gravado. Só as pendências do ETL das ocorrências desta
    carga entram na decisão; as manuais e as de outras fontes nunca são tocadas.
    Uma pendência por (árvore, motivo):
      - motivo que continua: a linha fica como está, ou reabre se estava resolvida;
      - motivo que sumiu da árvore: a linha passa a resolvida (nada é apagado);
      - motivo novo: linha nova, com id a partir de next_id, na ordem das árvores e dos motivos.
    A árvore que sumiu da planilha não é desta carga: as pendências dela ficam como estão,
    porque fechá-las esconderia o sumiço.
    """
    load_occurrence_ids = set(tree_ids.values())
    etl_items = [
        item for item in existing_items
        if item["source"] == config.REVIEW_ITEM_SOURCE_ETL
        and taxonomy._none_if_nan(item["id_occurrence"]) in load_occurrence_ids
    ]
    items_by_key = {(item["id_occurrence"], item["reason"]): item for item in etl_items}

    rows, current_keys = [], set()
    for tree in trees:
        occurrence_id = tree_ids[tree["tree_key"]]
        for reason in _tree_reasons(tree):
            current_keys.add((occurrence_id, reason))
            item = items_by_key.get((occurrence_id, reason))
            if item is None:
                rows.append(_review_item_row(next_id, occurrence_id, reason, None, config.REVIEW_ITEM_STATUS_OPEN))
                next_id += 1
            elif item["status"] != config.REVIEW_ITEM_STATUS_OPEN:
                rows.append(_review_item_row(
                    item["id"], occurrence_id, reason, item["note"], config.REVIEW_ITEM_STATUS_OPEN
                ))
    for item in etl_items:
        key = (item["id_occurrence"], item["reason"])
        if key not in current_keys and item["status"] != config.REVIEW_ITEM_STATUS_RESOLVED:
            rows.append(_review_item_row(
                item["id"], item["id_occurrence"], item["reason"], item["note"], config.REVIEW_ITEM_STATUS_RESOLVED
            ))
    return rows


def build_links(links: list[tuple], tree_ids: dict) -> list[tuple]:
    """[(origem, id da occurrence)] a partir dos vínculos [(origem, tree_key)] da consolidação."""
    return [(origin, tree_ids[tree_key]) for origin, tree_key in links]


def populate_normalized_tables() -> None:
    # Uma transação para o load inteiro, coordenada incluída: um erro no meio desfaz todas
    # as tabelas deste load (os loads anteriores ficam)
    written = []
    with db_utils.postgres_duckdb() as con, db_utils.transaction(con):
        consolidated = inventory_trees.consolidate_trees(*inventory_trees.load_inventory_rows(con))
        trees = prepare(consolidated.trees)

        phylum_dim, phylum_ids = taxonomy.build_phylum_rows(con, trees)
        family_dim, family_by_name = taxonomy.build_family_rows(con, trees, phylum_ids, phylum_dim)
        genus_dim, genus_by_name = taxonomy.build_genus_rows(con, trees, family_by_name, family_dim)
        author_dim, author_ids = taxonomy.build_author_rows(con, trees)
        species_dim, species_ids = taxonomy.build_species_rows(
            con, trees, genus_by_name, author_ids, genus_dim
        )

        # A occurrence é compartilhada com as outras fontes: o próximo id vem da tabela inteira
        lineage_ids = lineage.load_lineage_ids(con)
        existing_keys_to_id = lineage.fact_ids_by_origin(
            lineage_ids,
            lineage.load_fact_ids_by_lineage(con, config.TB_OCCURRENCE_LINEAGE, "id_occurrence"),
        )
        existing_ids = [row["id"] for row in taxonomy._load_existing_rows(con, config.TB_OCCURRENCE)]
        next_id = (max(existing_ids) + 1) if existing_ids else 1
        occurrence_rows, satellite_rows, stem_rows, points, tree_ids = build_occurrence_inventory(
            existing_keys_to_id, next_id, trees, species_ids
        )

        links = build_links(consolidated.links, tree_ids)
        lineage_rows, lineage_ids = lineage.build_lineage_rows(lineage_ids, [key for key, _ in links])
        occurrence_lineage_rows = lineage.build_bridge_rows("id_occurrence", links, lineage_ids)

        # review_item é compartilhada com as pendências manuais: o próximo id vem da tabela inteira
        existing_items = db_utils.read_rows(con, config.TB_REVIEW_ITEM)
        next_item_id = (max(item["id"] for item in existing_items) + 1) if existing_items else 1
        review_item_rows = build_review_items(existing_items, next_item_id, trees, tree_ids)

        # A ordem respeita as chaves estrangeiras: o Postgres as confere a cada comando
        upsert_tables = {
            config.TB_PHYLUM: phylum_dim,
            config.TB_FAMILY: family_dim,
            config.TB_GENUS: genus_dim,
            config.TB_AUTHOR: author_dim,
            config.TB_SPECIES: species_dim,
            config.TB_LINEAGE: lineage_rows,
            config.TB_OCCURRENCE: occurrence_rows,
            config.TB_OCCURRENCE_INVENTORY: satellite_rows,
            config.TB_REVIEW_ITEM: review_item_rows,
        }
        for table_name, table_rows in upsert_tables.items():
            db_utils.upsert_rows(con, table_name, table_rows)
            written.append((table_name, len(table_rows)))

        # O upsert_rows só resolve conflito por id e stem_measurement tem PK composta: o
        # fuste já gravado fica como está, e um CAP corrigido na planilha não é regravado
        # numa segunda rodada sobre o mesmo banco
        insert_ignore_tables = {
            config.TB_STEM_MEASUREMENT: (stem_rows, ["id_occurrence", "stem_number"]),
            config.TB_OCCURRENCE_LINEAGE: (occurrence_lineage_rows, ["id_occurrence", "id_lineage"]),
        }
        for table_name, (table_rows, key_columns) in insert_ignore_tables.items():
            db_utils.insert_ignore_rows(con, table_name, table_rows, key_columns)
            written.append((table_name, len(table_rows)))

        coordinates.set_point_coordinates(con, points)
        written.append((f"{config.TB_OCCURRENCE}.{config.OCCURRENCE_COORDINATES_COL}", len(points)))

    for table_name, total in written:
        print(f"[load_arboretum_inventory] {table_name}: {total} linhas gravadas.")
    for entry in consolidated.log:
        _, source_sheet, source_row = entry["origin_key"]
        print(
            f"[load_arboretum_inventory] aba {source_sheet!r} linha {source_row}: "
            f"fora da carga ({entry['reason']})."
        )


if __name__ == "__main__":
    populate_normalized_tables()
