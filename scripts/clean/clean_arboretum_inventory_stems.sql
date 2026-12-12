-- Clean da aba CAP_Coluna do Inventário do arboreto, lido e preenchido por
-- clean_arboretum_inventory.py com str.format. Uma linha por árvore, com até oito CAPs
-- (gbh, gbh_1..gbh_7) lado a lado; cada CAP é convertido no lugar, sem unpivot.
--
-- Resumo da query (CTEs encadeadas, cada passo lê só o anterior):
--   numbered:   numera as linhas do staging (rn) na ordem da planilha;
--   normalized: trim nos textos (vazio vira NULL) e medidas pela macro {measure};
--   parsed:     nome científico de Gênero + Epíteto pelo parser Python registrado no DuckDB
--               (o mesmo de Citações e Espécimes), e o marcador de árvore morta;
--   statused:   parse_status final (dead_tree vence o status do parser);
--   SELECT final: árvore morta fica sem família e sem nada que o parser tirou do nome
--               (gênero, epíteto, infraespecífico, autor, qualificador e nome normalizado: o
--               marcador não é nome; name_raw guarda o Gênero + Epíteto que o parser recebeu);
--               morfo-espécie usa o nome normalizado como epíteto, como em Citações e
--               Espécimes (o parser não tira gênero nem epíteto dela, e sem os dois a carga
--               não criaria espécie);
--               needs_review para status de nome fora da lista aceita ou medida que não virou número. Status NULL fica
--               fora da lista aceita (coalesce com TRUE): nenhuma flag sai NULL.
--
-- Placeholders, preenchidos pelo Python:
--   staging / source_*: view do staging e colunas de linhagem (config.py);
--   staging_order: ordem da planilha, com a linha convertida para inteiro;
--   name_function / measure / measurement_status: funções e macros registradas no DuckDB;
--   height_serial_min: limite do serial de data nas colunas de altura;
--   dead_tree_marker, status_*, accepted_statuses: valores do config.py, já como literais SQL.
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
        nullif(trim(flower), '') AS flower,
        nullif(trim(fruit), '') AS fruit,
        {measure}(gbh, NULL) AS gbh,
        {measure}(gbh_1, NULL) AS gbh_1,
        {measure}(gbh_2, NULL) AS gbh_2,
        {measure}(gbh_3, NULL) AS gbh_3,
        {measure}(gbh_4, NULL) AS gbh_4,
        {measure}(gbh_5, NULL) AS gbh_5,
        {measure}(gbh_6, NULL) AS gbh_6,
        {measure}(gbh_7, NULL) AS gbh_7,
        {measure}(bole_height, {height_serial_min}) AS bole_height,
        {measure}(total_height, {height_serial_min}) AS total_height,
        nullif(trim(remark), '') AS remark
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
            gbh.status, gbh_1.status, gbh_2.status, gbh_3.status, gbh_4.status,
            gbh_5.status, gbh_6.status, gbh_7.status, bole_height.status, total_height.status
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
    flower,
    fruit,
    gbh.value AS gbh,
    gbh_1.value AS gbh_1,
    gbh_2.value AS gbh_2,
    gbh_3.value AS gbh_3,
    gbh_4.value AS gbh_4,
    gbh_5.value AS gbh_5,
    gbh_6.value AS gbh_6,
    gbh_7.value AS gbh_7,
    bole_height.value AS bole_height,
    total_height.value AS total_height,
    remark,
    measurement_status,
    coalesce(parse_status NOT IN ({accepted_statuses}), TRUE)
        OR measurement_status <> {status_measurement_ok} AS needs_review
FROM statused
ORDER BY rn
