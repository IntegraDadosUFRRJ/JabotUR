-- Macros do clean do Inventário do arboreto, criadas por clean_arboretum_inventory.py antes
-- das queries das três abas, que as chamam como funções.
--
-- {measure_macro}(raw, serial_min): converte o texto de uma medida ou coordenada em número.
--   Devolve STRUCT(value DOUBLE, status VARCHAR); a coluna limpa guarda o value e o status
--   entra no measurement_status da linha:
--   - vazio ou NULL: value NULL, status ok (célula vazia não é problema);
--   - inteiro, decimal com ponto ou com vírgula: a vírgula vira ponto só aqui, e o texto vira
--     DOUBLE (como a quantity de Citações; DECIMAL exigiria uma escala fixa, e as abas trazem
--     de 0 a 10 casas);
--   - qualquer outro texto (ex.: '5,,4'): value NULL, status invalid_number;
--   - inteiro >= serial_min: value NULL, status excel_date_serial. A célula de data chega ao
--     staging como o serial do Excel, em texto, e não pode virar medida; serial_min NULL
--     desliga a checagem (colunas que não são de altura).
--   Nenhuma unidade é suposta nem convertida: o número sai na unidade em que foi digitado.
--
-- {measurement_status_macro}(statuses): status da linha a partir da lista de status das
--   medidas; invalid_number vence excel_date_serial, e ok só quando todas estão ok.
--
-- Placeholders, preenchidos pelo Python: nomes das macros e valores de status, já como
-- literais SQL. Como o arquivo passa por str.format, uma chave literal precisa ser escrita
-- dobrada; por isso o STRUCT é montado com struct_pack, e não com a sintaxe de chaves.
CREATE OR REPLACE TEMP MACRO {measure_macro}(raw, serial_min) AS (
    CASE
        WHEN nullif(trim(raw), '') IS NULL
            THEN struct_pack(value := CAST(NULL AS DOUBLE), status := CAST({status_ok} AS VARCHAR))
        WHEN NOT regexp_full_match(trim(raw), '-?\d+([.,]\d+)?')
            THEN struct_pack(value := CAST(NULL AS DOUBLE), status := CAST({status_invalid_number} AS VARCHAR))
        WHEN serial_min IS NOT NULL
            AND regexp_full_match(trim(raw), '\d+')
            AND CAST(trim(raw) AS DOUBLE) >= serial_min
            THEN struct_pack(value := CAST(NULL AS DOUBLE), status := CAST({status_excel_date_serial} AS VARCHAR))
        ELSE struct_pack(
            value := CAST(replace(trim(raw), ',', '.') AS DOUBLE),
            status := CAST({status_ok} AS VARCHAR)
        )
    END
);

CREATE OR REPLACE TEMP MACRO {measurement_status_macro}(statuses) AS (
    CASE
        WHEN list_contains(statuses, {status_invalid_number}) THEN {status_invalid_number}
        WHEN list_contains(statuses, {status_excel_date_serial}) THEN {status_excel_date_serial}
        ELSE {status_ok}
    END
);
