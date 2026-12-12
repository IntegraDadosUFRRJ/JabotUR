-- Clean da aba tabela_campo_coordenadas do Inventário do arboreto, lido e preenchido por
-- clean_arboretum_inventory.py com str.format. Uma linha por árvore, com coordenadas e as
-- medidas que o cabeçalho da aba traz com unidade (gbh_cm, dbh_cm, bole_height_m, total_height_m).
-- Latitude e longitude viram número pela mesma macro das medidas; não há geometria aqui.
-- O lacre (registration_number) só passa pelo trim: o formato fica o da planilha, sem a
-- regra do lacre azul dos Espécimes, e o clean não o valida, por isso ele não entra no needs_review.
--
-- Resumo da query (CTEs encadeadas, cada passo lê só o anterior):
--   numbered:   numera as linhas do staging (rn) na ordem da planilha;
--   normalized: trim nos textos (vazio vira NULL) e medidas e coordenadas pela macro {measure};
--   parsed:     nome científico de Gênero + Epíteto pelo parser Python registrado no DuckDB,
--               e o marcador de árvore morta;
--   statused:   parse_status final (dead_tree vence o status do parser);
--   SELECT final: árvore morta fica sem família e sem nada que o parser tirou do nome
--               (gênero, epíteto, infraespecífico, autor, qualificador e nome normalizado: o
--               marcador não é nome; name_raw guarda o Gênero + Epíteto que o parser recebeu);
--               morfo-espécie usa o nome normalizado como epíteto, como em Citações e
--               Espécimes (o parser não tira gênero nem epíteto dela, e sem os dois a carga
--               não criaria espécie);
--               needs_review para status de nome fora da lista aceita ou medida/coordenada que não virou número.
--
-- Placeholders: os mesmos de clean_arboretum_inventory_stems.sql.
-- Como o arquivo passa por str.format, uma chave literal precisa ser escrita dobrada.
WITH numbered AS (
    SELECT row_number() OVER (ORDER BY {staging_order}) AS rn, * FROM {staging}
),
normalized AS (
    SELECT
        rn,
        {source_file},
        {source_sheet},
        {source_row},
        nullif(trim(number), '') AS number,
        nullif(trim(family), '') AS family_input,
        nullif(trim(genus), '') AS genus_input,
        nullif(trim(epithet), '') AS epithet_input,
        nullif(trim(vernacular_name), '') AS vernacular_name,
        nullif(trim(gps_point), '') AS gps_point,
        {measure}(latitude, NULL) AS latitude,
        {measure}(longitude, NULL) AS longitude,
        nullif(trim(flower), '') AS flower,
        nullif(trim(fruit), '') AS fruit,
        {measure}(gbh_cm, NULL) AS gbh_cm,
        {measure}(dbh_cm, NULL) AS dbh_cm,
        {measure}(bole_height_m, {height_serial_min}) AS bole_height_m,
        {measure}(total_height_m, {height_serial_min}) AS total_height_m,
        nullif(trim(registration_number), '') AS registration_number
    FROM numbered
),
parsed AS (
    SELECT
        *,
        {name_function}(nullif(concat_ws(' ', genus_input, epithet_input), '')) AS name,
        coalesce(
            lower(genus_input) = {dead_tree_marker}
            OR (
                genus_input IS NULL AND epithet_input IS NULL
                AND (lower(family_input) = {dead_tree_marker} OR lower(vernacular_name) = {dead_tree_marker})
            ),
            FALSE
        ) AS is_dead_tree
    FROM normalized
),
statused AS (
    SELECT
        *,
        CASE WHEN is_dead_tree THEN {status_dead_tree} ELSE name.parse_status END AS parse_status,
        {measurement_status}([
            latitude.status, longitude.status, gbh_cm.status, dbh_cm.status,
            bole_height_m.status, total_height_m.status
        ]) AS measurement_status
    FROM parsed
)
SELECT
    rn,
    {source_file},
    {source_sheet},
    {source_row},
    number,
    CASE WHEN is_dead_tree THEN NULL ELSE family_input END AS family,
    CASE WHEN is_dead_tree THEN NULL ELSE name.genus END AS genus,
    CASE
        WHEN is_dead_tree THEN NULL
        WHEN parse_status = {status_morphospecies} THEN name.name_normalized
        ELSE name.epithet
    END AS epithet,
    CASE WHEN is_dead_tree THEN NULL ELSE name.infraspecific END AS infraspecific,
    CASE WHEN is_dead_tree THEN NULL ELSE name.author END AS author,
    CASE WHEN is_dead_tree THEN NULL ELSE name.identification_qualifier END AS identification_qualifier,
    name.name_raw AS name_raw,
    CASE WHEN is_dead_tree THEN NULL ELSE name.name_normalized END AS name_normalized,
    parse_status,
    vernacular_name,
    gps_point,
    latitude.value AS latitude,
    longitude.value AS longitude,
    flower,
    fruit,
    gbh_cm.value AS gbh_cm,
    dbh_cm.value AS dbh_cm,
    bole_height_m.value AS bole_height_m,
    total_height_m.value AS total_height_m,
    registration_number,
    measurement_status,
    coalesce(parse_status NOT IN ({accepted_statuses}), TRUE)
        OR measurement_status <> {status_measurement_ok} AS needs_review
FROM statused
ORDER BY rn
