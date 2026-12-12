-- Esquema das tabelas finais do JabotUR, aplicado por init_postgres().
-- Idempotente: só CREATE ... IF NOT EXISTS, sem DROP. Não migra banco antigo.
-- Chaves estrangeiras sem ON DELETE CASCADE: uma violação é achado a investigar.
-- Banco criado antes delas não ganha as FKs aqui; é preciso recriar o esquema.
-- Tabelas stg_* e cln_* ficam de fora: o staging e o clean de cada fonte as recriam
-- (replace_table; no Canteiro C, write_dataframe_to_postgres).

-- PostGIS para occurrence.coordinates; exige um usuário que possa criar a extensão
CREATE EXTENSION IF NOT EXISTS postgis;

-- Núcleo taxonômico
CREATE TABLE IF NOT EXISTS phylum (
    id bigint PRIMARY KEY,
    name text
);

CREATE TABLE IF NOT EXISTS family (
    id bigint PRIMARY KEY,
    id_phylum bigint,
    name text,
    FOREIGN KEY (id_phylum) REFERENCES phylum (id)
);

CREATE TABLE IF NOT EXISTS genus (
    id bigint PRIMARY KEY,
    id_family bigint,
    name text,
    FOREIGN KEY (id_family) REFERENCES family (id)
);

CREATE TABLE IF NOT EXISTS author (
    id bigint PRIMARY KEY,
    name text
);

CREATE TABLE IF NOT EXISTS species (
    id bigint PRIMARY KEY,
    id_genus bigint,
    id_author bigint,
    epithet text,
    infraspecific text,
    FOREIGN KEY (id_genus) REFERENCES genus (id),
    FOREIGN KEY (id_author) REFERENCES author (id)
);

-- Índices únicos parciais por causa do infraspecific NULL (ADR-0002)
CREATE UNIQUE INDEX IF NOT EXISTS species_uniq_with_infra
ON species (id_genus, epithet, infraspecific, id_author)
WHERE infraspecific IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS species_uniq_without_infra
ON species (id_genus, epithet, id_author)
WHERE infraspecific IS NULL;

-- Dimensões das fontes
CREATE TABLE IF NOT EXISTS life_form (
    id bigint PRIMARY KEY,
    type text
);

CREATE TABLE IF NOT EXISTS plot (
    id bigint PRIMARY KEY,
    code text,
    coordinate text
);

CREATE TABLE IF NOT EXISTS identification_status (
    id bigint PRIMARY KEY,
    description text
);

CREATE TABLE IF NOT EXISTS substrate (
    id bigint PRIMARY KEY,
    name text,
    abbreviation text
);

CREATE TABLE IF NOT EXISTS remark (
    id bigint PRIMARY KEY,
    comment text
);

CREATE TABLE IF NOT EXISTS sector (
    id bigint PRIMARY KEY,
    name text
);

CREATE TABLE IF NOT EXISTS reproductive_status (
    id bigint PRIMARY KEY,
    name text
);

-- Linhagem: a linha da planilha que originou cada fato, ligada a ele pelas pontes *_lineage
-- origin_sheet aceita NULL (o SPP não grava aba); nas fontes multiaba, a presença
-- da aba é garantida pelo teste test_multisheet_origin_sheet_is_not_null
CREATE TABLE IF NOT EXISTS lineage (
    id bigint PRIMARY KEY,
    origin_file text NOT NULL,
    origin_sheet text,
    origin_row bigint NOT NULL
);

-- Índices únicos parciais por causa do origin_sheet NULL, como no species (ADR-0002)
CREATE UNIQUE INDEX IF NOT EXISTS lineage_uniq_with_sheet
ON lineage (origin_file, origin_sheet, origin_row)
WHERE origin_sheet IS NOT NULL;

CREATE UNIQUE INDEX IF NOT EXISTS lineage_uniq_without_sheet
ON lineage (origin_file, origin_row)
WHERE origin_sheet IS NULL;

-- Ocorrência (base) e satélites
-- id_species aceita NULL: ocorrência de Espécimes sem identificação
-- coordinates aceita NULL: fonte sem ponto (SPP, Espécimes, árvore morta do Inventário)
CREATE TABLE IF NOT EXISTS occurrence (
    id bigint PRIMARY KEY,
    id_species bigint,
    basis_of_record text,
    identification_qualifier text,
    coordinates geography(Point, 4326),
    FOREIGN KEY (id_species) REFERENCES species (id)
);

CREATE INDEX IF NOT EXISTS occurrence_coordinates_gist
ON occurrence USING GIST (coordinates);

CREATE TABLE IF NOT EXISTS occurrence_bryophyte (
    id bigint PRIMARY KEY,
    id_life_form bigint,
    id_identification_status bigint,
    id_plot bigint,
    sample bigint,
    FOREIGN KEY (id) REFERENCES occurrence (id),
    FOREIGN KEY (id_life_form) REFERENCES life_form (id),
    FOREIGN KEY (id_identification_status) REFERENCES identification_status (id),
    FOREIGN KEY (id_plot) REFERENCES plot (id)
);

CREATE TABLE IF NOT EXISTS occurrence_arboretum (
    id bigint PRIMARY KEY,
    id_reproductive_status bigint,
    id_sector bigint,
    registration_number text,
    location_description text,
    height_m double precision,
    FOREIGN KEY (id) REFERENCES occurrence (id),
    FOREIGN KEY (id_reproductive_status) REFERENCES reproductive_status (id),
    FOREIGN KEY (id_sector) REFERENCES sector (id)
);

CREATE TABLE IF NOT EXISTS occurrence_inventory (
    id bigint PRIMARY KEY,
    registration_number text,
    gps_point text,
    flower boolean,
    fruit boolean,
    bole_height_m double precision,
    total_height_m double precision,
    -- Provisório: a revisão da carga mora aqui até decidir onde ela fica; review_reason
    -- junta os motivos da consolidação
    needs_review boolean NOT NULL DEFAULT false,
    review_reason text,
    FOREIGN KEY (id) REFERENCES occurrence (id)
);

-- Medida por fuste (PK composta, com dado próprio; não é associativa). Fuste só existe
-- para árvore do inventário: FK para o satélite, não para occurrence
CREATE TABLE IF NOT EXISTS stem_measurement (
    id_occurrence bigint,
    stem_number bigint,
    gbh_cm double precision,
    PRIMARY KEY (id_occurrence, stem_number),
    FOREIGN KEY (id_occurrence) REFERENCES occurrence_inventory (id)
);

-- Associativas (sem id; PK composta)
CREATE TABLE IF NOT EXISTS occurrence_substrate (
    id_occurrence bigint,
    id_substrate bigint,
    PRIMARY KEY (id_occurrence, id_substrate),
    FOREIGN KEY (id_occurrence) REFERENCES occurrence_bryophyte (id),
    FOREIGN KEY (id_substrate) REFERENCES substrate (id)
);

CREATE TABLE IF NOT EXISTS occurrence_remark (
    id_occurrence bigint,
    id_remark bigint,
    PRIMARY KEY (id_occurrence, id_remark),
    FOREIGN KEY (id_occurrence) REFERENCES occurrence (id),
    FOREIGN KEY (id_remark) REFERENCES remark (id)
);

-- Citações bibliográficas
CREATE TABLE IF NOT EXISTS bibliographic_citation (
    id bigint PRIMARY KEY,
    id_species bigint,
    source text,
    quantity bigint,
    identification_qualifier text,
    FOREIGN KEY (id_species) REFERENCES species (id)
);

-- Pendências de revisão de um registro: as do ETL (a carga abre e resolve) e as cadastradas
-- por uma pessoa (manual). "Precisa de revisão" é ter pendência aberta; nada é apagado
CREATE TABLE IF NOT EXISTS review_item (
    id bigint PRIMARY KEY,
    id_occurrence bigint,
    id_bibliographic_citation bigint,
    -- Código do motivo na pendência do ETL; texto livre na manual
    reason text NOT NULL,
    note text,
    source text NOT NULL,
    status text NOT NULL,
    -- Cada pendência é de exatamente um registro
    CHECK (num_nonnulls(id_occurrence, id_bibliographic_citation) = 1),
    CHECK (source IN ('etl', 'manual')),
    CHECK (status IN ('open', 'resolved')),
    FOREIGN KEY (id_occurrence) REFERENCES occurrence (id),
    FOREIGN KEY (id_bibliographic_citation) REFERENCES bibliographic_citation (id)
);

-- Uma pendência do ETL por registro e motivo: a segunda rodada reabre a mesma linha em vez
-- de criar outra. As manuais ficam de fora, podem repetir o texto
CREATE UNIQUE INDEX IF NOT EXISTS review_item_uniq_etl_occurrence
ON review_item (id_occurrence, reason)
WHERE source = 'etl';

CREATE UNIQUE INDEX IF NOT EXISTS review_item_uniq_etl_citation
ON review_item (id_bibliographic_citation, reason)
WHERE source = 'etl';

-- Pontes fato -> linhagem (sem id; PK composta). Um fato pode vir de várias linhas
-- da planilha, mas cada linha aponta para no máximo um fato: daí o índice único em id_lineage
CREATE TABLE IF NOT EXISTS occurrence_lineage (
    id_occurrence bigint,
    id_lineage bigint,
    PRIMARY KEY (id_occurrence, id_lineage),
    FOREIGN KEY (id_occurrence) REFERENCES occurrence (id),
    FOREIGN KEY (id_lineage) REFERENCES lineage (id)
);

CREATE UNIQUE INDEX IF NOT EXISTS occurrence_lineage_uniq_lineage
ON occurrence_lineage (id_lineage);

CREATE TABLE IF NOT EXISTS bibliographic_citation_lineage (
    id_bibliographic_citation bigint,
    id_lineage bigint,
    PRIMARY KEY (id_bibliographic_citation, id_lineage),
    FOREIGN KEY (id_bibliographic_citation) REFERENCES bibliographic_citation (id),
    FOREIGN KEY (id_lineage) REFERENCES lineage (id)
);

CREATE UNIQUE INDEX IF NOT EXISTS bibliographic_citation_lineage_uniq_lineage
ON bibliographic_citation_lineage (id_lineage);
