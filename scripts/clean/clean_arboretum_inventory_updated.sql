-- Clean da aba Atualizada do Inventário do arboreto, lido e preenchido por
-- clean_arboretum_inventory.py com str.format. Um fuste por linha: o Número e o nome só
-- aparecem na primeira linha de cada árvore. As linhas seguintes ficam como vieram, sem
-- fill-down nem junção de fustes (é a etapa que junta as abas que faz isso).
--
-- Resumo da query (CTEs encadeadas, cada passo lê só o anterior):
--   numbered:   numera as linhas do staging (rn) na ordem da planilha;
--   normalized: trim nos textos (vazio vira NULL), medidas pela macro {measure} e o remark
--               como número, para a soma de controle;
--   summed:     previous_remark_sum = soma dos remark numéricos das linhas ANTERIORES da
--               mesma aba, com ORDER BY explícito pela linha inteira (NULL conta como 0);
--               previous_remark_count = quantos remark numéricos vieram antes, na mesma janela;
--   remark_only: is_remark_only = linha só com remark numérico (candidata a linha de totais);
--   flagged:    is_total_row = candidata igual à soma anterior da aba (a linha de =SUM() da
--               coluna Observação; mesma regra das linhas de totais de Citações, ADR-0012),
--               com pelo menos um remark numérico antes dela: a soma vazia vale 0 e faria um
--               remark '0' no topo da aba passar por linha de totais.
--               Se a soma não bate ou não há o que somar, a linha não é de totais e cai no
--               status do parser (sem nome: unparseable, com needs_review);
--               is_extra_stem = sem Número, sem família, gênero e epíteto, com CAP: fuste
--               da árvore anterior, não pendência de identificação;
--   parsed:     nome científico de Gênero + Epíteto pelo parser Python registrado no DuckDB,
--               e o marcador de árvore morta;
--   statused:   parse_status final; total_row vence dead_tree, que vence extra_stem, que
--               vence o status do parser;
--   SELECT final: traz também as colunas da soma de controle, que o log usa e a tabela
--               limpa não grava; árvore morta fica sem família e sem nada que o parser tirou do nome
--               (gênero, epíteto, infraespecífico, autor, qualificador e nome normalizado: o
--               marcador não é nome; name_raw guarda o Gênero + Epíteto que o parser recebeu);
--               morfo-espécie usa o nome normalizado como epíteto, como em Citações e
--               Espécimes (o parser não tira gênero nem epíteto dela, e sem os dois a carga
--               não criaria espécie);
--               needs_review para status de nome fora da lista aceita ou medida que não virou número.
--
-- Placeholders: os mesmos de clean_arboretum_inventory_stems.sql, mais source_row_number (a
-- linha de origem convertida para inteiro, na soma de controle).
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
        {source_row_number} AS source_row_number,
        nullif(trim(number), '') AS number,
        nullif(trim(family), '') AS family_input,
        nullif(trim(genus), '') AS genus_input,
        nullif(trim(epithet), '') AS epithet_input,
        nullif(trim(vernacular_name), '') AS vernacular_name,
        nullif(trim(gps_point), '') AS gps_point,
        nullif(trim(flower), '') AS flower,
        nullif(trim(fruit), '') AS fruit,
        nullif(trim(gbh), '') IS NOT NULL AS has_gbh,
        nullif(trim(bole_height), '') IS NULL AND nullif(trim(total_height), '') IS NULL AS heights_empty,
        {measure}(gbh, NULL) AS gbh,
        {measure}(bole_height, {height_serial_min}) AS bole_height,
        {measure}(total_height, {height_serial_min}) AS total_height,
        nullif(trim(remark), '') AS remark,
        {measure}(remark, NULL).value AS remark_value
    FROM numbered
),
summed AS (
    SELECT
        *,
        coalesce(
            sum(remark_value) OVER (
                PARTITION BY {source_file}, {source_sheet}
                ORDER BY source_row_number
                ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING
            ),
            0
        ) AS previous_remark_sum,
        count(remark_value) OVER (
            PARTITION BY {source_file}, {source_sheet}
            ORDER BY source_row_number
            ROWS BETWEEN UNBOUNDED PRECEDING AND 1 PRECEDING
        ) AS previous_remark_count
    FROM normalized
),
remark_only AS (
    SELECT
        *,
        coalesce(
            number IS NULL AND family_input IS NULL AND genus_input IS NULL
            AND epithet_input IS NULL AND vernacular_name IS NULL AND gps_point IS NULL
            AND flower IS NULL AND fruit IS NULL AND NOT has_gbh AND heights_empty
            AND remark_value IS NOT NULL,
            FALSE
        ) AS is_remark_only
    FROM summed
),
flagged AS (
    SELECT
        *,
        is_remark_only AND previous_remark_count > 0 AND remark_value = previous_remark_sum
            AS is_total_row,
        coalesce(
            number IS NULL AND family_input IS NULL AND genus_input IS NULL
            AND epithet_input IS NULL AND has_gbh,
            FALSE
        ) AS is_extra_stem
    FROM remark_only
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
    FROM flagged
),
statused AS (
    SELECT
        *,
        CASE
            WHEN is_total_row THEN {status_total_row}
            WHEN is_dead_tree THEN {status_dead_tree}
            WHEN is_extra_stem THEN {status_extra_stem}
            ELSE name.parse_status
        END AS parse_status,
        {measurement_status}([gbh.status, bole_height.status, total_height.status]) AS measurement_status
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
    bole_height.value AS bole_height,
    total_height.value AS total_height,
    remark,
    remark_value,
    previous_remark_sum,
    previous_remark_count,
    is_remark_only,
    is_total_row,
    measurement_status,
    coalesce(parse_status NOT IN ({accepted_statuses}), TRUE)
        OR measurement_status <> {status_measurement_ok} AS needs_review
FROM statused
ORDER BY rn
