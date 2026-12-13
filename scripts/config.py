"""
Configuração central do pipeline de ETL do JabotUR

- caminhos de arquivo;
- nomes de planilha/aba;
- nomes de tabela no PostgreSQL;
- constantes de negócio usadas na etapa de limpeza;
"""

import os
from pathlib import Path

# === Caminhos ===

# Planilha de origem — SPP (briófitas)
SPP_XLSX_PATH = Path("data/bryophyte_collections.xlsx")

# Planilha de origem — arboreto
ARBORETO_XLSX_PATH = Path("data/arboretum_floristic_diversity.xlsx")

# Planilha de origem — inventário do arboreto
ARBORETUM_INVENTORY_XLSX_PATH = Path("data/arboretum_inventory.xlsx")

# Configuração de conexão com o PostgreSQL
POSTGRES_HOST = os.getenv("POSTGRES_HOST", "localhost")
POSTGRES_PORT = int(os.getenv("POSTGRES_PORT", "5432"))
POSTGRES_DB = os.getenv("POSTGRES_DB", "jabotur")
POSTGRES_USER = os.getenv("POSTGRES_USER", "postgres")
POSTGRES_PASSWORD = os.getenv("POSTGRES_PASSWORD", "postgres")

# Nome do banco Postgres anexado ao DuckDB (ATTACH ... AS <alias>)
DUCKDB_POSTGRES_ALIAS = "pg"
# Schema do Postgres com as tabelas do pipeline, como o DuckDB o enxerga dentro do alias;
# fixo, sem os.getenv: o schema.sql e o init_postgres não trocam de schema
POSTGRES_SCHEMA = "public"
# Espera máxima por lock na conexão do DuckDB com o Postgres: um lock preso vira erro
POSTGRES_LOCK_TIMEOUT = "30s"

# Nome da view do staging lida pela query de cada clean
DUCKDB_STAGING_ALIAS = "df_input"

# === Briofitas (SPP) ===
SPP_SHEET_NAME = "SPP - JB"

# === Arboreto (Especimes) ===
ARBORETUM_SPECIMENS_SHEET_NAME = "Espécimes"

# === Arboreto (Monografia Gabriel, Livro Pesquisas, JABOT) ===
ARBORETUM_CITATION_SHEETS = [
    "Monografia Gabriel",
    "Livro Pesquisas no JB",
    "JABOT",
]

# === Arboreto (Inventário) ===
ARBORETUM_INVENTORY_STEMS_SHEET_NAME = "CAP_Coluna"
ARBORETUM_INVENTORY_FIELD_SHEET_NAME = "tabela_campo_coordenadas"
ARBORETUM_INVENTORY_UPDATED_SHEET_NAME = "Atualizada"


# === COLUMN MAPS: Nome na planilha original -> nome da coluna normalizado ===

SPP_COLUMN_MAP = {
    "Parcela": "plot",
    "Amostra": "sample",
    "StatusIdentificacao*": "identification_status",
    "Filo": "phylum",
    "Família": "family",
    "Gênero": "genus",
    "Espécie": "epithet",
    "Autor": "author",
    "Forma de Vida": "life_form",
    "Substrato": "substrate",
    "Observações": "remark",
}

# Nome na planilha original -> nome da coluna normalizado
ARBORETUM_CITATION_COLUMN_MAP = {
    "Família": "family",
    "Espécie": "species_raw",
    "Quant": "quantity",
}

ARBORETUM_SPECIMENS_COLUMN_MAP = {
    "Família": "family",
    "Espécie": "species_raw",
    "N° de registro": "registration_number",
    "Setor": "sector",
    "Descrição da localização": "location_description",
    "Estado reprodutivo": "reproductive_status",
}

# Nome Científico fica de fora: a espécie vem de Gênero e Epíteto
ARBORETUM_INVENTORY_STEMS_COLUMN_MAP = {
    "Número": "number",
    "Família": "family",
    "Gênero": "genus",
    "Epíteto": "epithet",
    "Popular": "vernacular_name",
    "Gps": "gps_point",
    "Flor": "flower",
    "Fruto": "fruit",
    "CAP": "gbh",
    "CAP1": "gbh_1",
    "CAP2": "gbh_2",
    "CAP3": "gbh_3",
    "CAP4": "gbh_4",
    "CAP5": "gbh_5",
    "CAP6": "gbh_6",
    "CAP7": "gbh_7",
    "Hc": "bole_height",
    "Ht": "total_height",
    "Observação": "remark",
}

ARBORETUM_INVENTORY_FIELD_COLUMN_MAP = {
    "Número": "number",
    "Família": "family",
    "Gênero": "genus",
    "Epíteto": "epithet",
    "Popular": "vernacular_name",
    "Ponto-GPS": "gps_point",
    "Latitude WGS 84": "latitude",
    "Longitude WGS 84": "longitude",
    "Flor": "flower",
    "Fruto": "fruit",
    "CAP (cm)": "gbh_cm",
    "DAP (cm)": "dbh_cm",
    "Hc (m)": "bole_height_m",
    "Ht (m)": "total_height_m",
    "Lacre completo (TCC)": "registration_number",
}

# Um fuste por linha: o Número só aparece na primeira linha de cada árvore
ARBORETUM_INVENTORY_UPDATED_COLUMN_MAP = {
    "Número": "number",
    "Família": "family",
    "Gênero": "genus",
    "Epíteto": "epithet",
    "Popular": "vernacular_name",
    "Gps": "gps_point",
    "Flor": "flower",
    "Fruto": "fruit",
    "Cap": "gbh",
    "Hc": "bole_height",
    "Ht": "total_height",
    "Observação": "remark",
}

STG_SPP_TABLE = "stg_spp_bryophytes"
CLN_SPP_TABLE = "cln_spp_bryophytes"
STG_ARBORETUM_CITATIONS_TABLE = "stg_arboretum_citations"
CLN_ARBORETUM_CITATIONS_TABLE = "cln_arboretum_citations"
STG_ARBORETUM_SPECIMENS_TABLE = "stg_arboretum_specimens"
CLN_ARBORETUM_SPECIMENS_TABLE = "cln_arboretum_specimens"
STG_ARBORETUM_INVENTORY_STEMS_TABLE = "stg_arboretum_inventory_stems"
STG_ARBORETUM_INVENTORY_FIELD_TABLE = "stg_arboretum_inventory_field"
STG_ARBORETUM_INVENTORY_UPDATED_TABLE = "stg_arboretum_inventory_updated"
CLN_ARBORETUM_INVENTORY_STEMS_TABLE = "cln_arboretum_inventory_stems"
CLN_ARBORETUM_INVENTORY_FIELD_TABLE = "cln_arboretum_inventory_field"
CLN_ARBORETUM_INVENTORY_UPDATED_TABLE = "cln_arboretum_inventory_updated"

# parse_status do nome científico (scripts/transforms/scientific_name.py)
PARSE_STATUS_OK = "ok"
PARSE_STATUS_GENUS_ONLY = "genus_only"
PARSE_STATUS_MORPHOSPECIES = "morphospecies"
PARSE_STATUS_UNPARSEABLE = "unparseable"

# Citações do arboreto: linhas de totais
PARSE_STATUS_TOTAL_ROW = "total_row"
ARBORETUM_CITATION_COL_FAMILY_RAW = "family_raw"

# Inventário do arboreto: árvore morta (sem espécie) e fuste extra da Atualizada
# (linha sem Número nem nome, que pertence à árvore anterior)
PARSE_STATUS_DEAD_TREE = "dead_tree"
PARSE_STATUS_EXTRA_STEM = "extra_stem"
# Texto que marca a árvore morta nas colunas de nome, comparado com lower(trim())
ARBORETUM_INVENTORY_DEAD_TREE_MARKER = "morta"

# Inventário do arboreto: resultado da conversão das medidas e coordenadas em número
MEASUREMENT_STATUS_OK = "ok"
MEASUREMENT_STATUS_INVALID_NUMBER = "invalid_number"
MEASUREMENT_STATUS_EXCEL_DATE_SERIAL = "excel_date_serial"
# Célula de data chega ao staging como o serial do Excel; numa coluna de altura, um inteiro
# a partir deste valor é serial, porque não é altura de árvore nem em metros nem em centímetros
ARBORETUM_INVENTORY_HEIGHT_EXCEL_SERIAL_MIN = 10000

# === Inventário: consolidação da árvore a partir das três abas ===

# Motivos de revisão da árvore consolidada: juntos no campo review_reason que a consolidação
# devolve (não é coluna; separados por ARBORETUM_INVENTORY_REVIEW_REASON_SEPARATOR), e cada
# um vira uma pendência em review_item
# Linha casada num par (Número, Ponto GPS) repetido, desempatada pela ordem ou pelo CAP
ARBORETUM_INVENTORY_REVIEW_AMBIGUOUS_PAIR = "ambiguous_pair"
# Par repetido em que o CAP não confirmou nem a ordem nem a inversão: ficou a ordem
ARBORETUM_INVENTORY_REVIEW_UNCONFIRMED_PAIR = "unconfirmed_pair"
# Uma aba diz que a árvore está morta e outra, com a mesma chave, diz que está viva
ARBORETUM_INVENTORY_REVIEW_DEAD_LIVE_CONFLICT = "dead_live_conflict"
# As abas não concordam no nome, ou a CAP_Coluna diverge das outras duas
ARBORETUM_INVENTORY_REVIEW_SPECIES_DIVERGENCE = "species_divergence"
# Alturas diferentes entre Atualizada e tabela_campo, ou num fuste extra
ARBORETUM_INVENTORY_REVIEW_HEIGHT_DIVERGENCE = "height_divergence"
# Flor ou fruto diferentes entre tabela_campo e Atualizada
ARBORETUM_INVENTORY_REVIEW_FLOWER_FRUIT_DIVERGENCE = "flower_fruit_divergence"
# O lacre da árvore aparece em mais de uma linha da tabela_campo
ARBORETUM_INVENTORY_REVIEW_REPEATED_SEAL = "repeated_seal"
# O par latitude/longitude da árvore aparece em mais de uma linha da tabela_campo
ARBORETUM_INVENTORY_REVIEW_REPEATED_COORDINATES = "repeated_coordinates"
# Árvore viva que só existe nas abas sem coordenada (sem par na tabela_campo)
ARBORETUM_INVENTORY_REVIEW_ONLY_WITHOUT_COORDINATES = "only_without_coordinates"
# Alguma linha de origem usada na árvore veio do clean com needs_review
ARBORETUM_INVENTORY_REVIEW_CLEAN_NEEDS_REVIEW = "clean_needs_review"
# Separa os motivos no review_reason
ARBORETUM_INVENTORY_REVIEW_REASON_SEPARATOR = ";"
# Motivo de log da linha da CAP_Coluna que não casa com nenhuma árvore
ARBORETUM_INVENTORY_LOG_UNPAIRED = "unpaired_row"
# Diferença máxima, em cm, para dois CAPs confirmarem o casamento de linhas de abas diferentes
ARBORETUM_INVENTORY_GBH_TOLERANCE_CM = 0.05
# Marca de presença em Flor e Fruto, comparada com lower(trim()): vira verdadeiro
ARBORETUM_INVENTORY_PRESENCE_MARKER = "x"
# Árvore morta é registro histórico de observação, não espécime vivo (Darwin Core basisOfRecord)
ARBORETUM_INVENTORY_DEAD_TREE_BASIS_OF_RECORD = "HumanObservation"

# Colunas de linhagem que o staging grava em toda fonte
SOURCE_FILE_COL = "_source_file"
SOURCE_SHEET_COL = "_source_sheet"
SOURCE_ROW_COL = "_source_row"

# Ordem da planilha de cada fonte, usada na leitura do staging, no row_number() do clean
# (scripts/clean/sql_support.py, com a linha comparada como número) e na leitura do clean pelos loads
ARBORETUM_CITATIONS_SOURCE_ORDER = [SOURCE_FILE_COL, SOURCE_SHEET_COL, SOURCE_ROW_COL]
ARBORETUM_SPECIMENS_SOURCE_ORDER = [SOURCE_FILE_COL, SOURCE_SHEET_COL, SOURCE_ROW_COL]
SPP_SOURCE_ORDER = [SOURCE_FILE_COL, SOURCE_ROW_COL]
ARBORETUM_INVENTORY_SOURCE_ORDER = [SOURCE_FILE_COL, SOURCE_SHEET_COL, SOURCE_ROW_COL]

# === Nomes das tabelas finais normalizadas ===
TB_PHYLUM = "phylum"
TB_FAMILY = "family"
TB_GENUS = "genus"
TB_AUTHOR = "author"
TB_SPECIES = "species"
TB_LIFE_FORM = "life_form"
TB_PLOT = "plot"
TB_SUBSTRATE = "substrate"
TB_IDENTIFICATION_STATUS = "identification_status"
TB_OCCURRENCE = "occurrence"
TB_OCCURRENCE_BRYOPHYTE = "occurrence_bryophyte"
TB_OCCURRENCE_SUBSTRATE = "occurrence_substrate"
TB_OCCURRENCE_REMARK = "occurrence_remark"
TB_REMARK = "remark"
TB_BIBLIOGRAPHIC_CITATION = "bibliographic_citation"
TB_SECTOR = "sector"
TB_REPRODUCTIVE_STATUS = "reproductive_status"
TB_OCCURRENCE_ARBORETUM = "occurrence_arboretum"
TB_LINEAGE = "lineage"
TB_OCCURRENCE_LINEAGE = "occurrence_lineage"
TB_BIBLIOGRAPHIC_CITATION_LINEAGE = "bibliographic_citation_lineage"
TB_OCCURRENCE_INVENTORY = "occurrence_inventory"
TB_STEM_MEASUREMENT = "stem_measurement"
TB_REVIEW_ITEM = "review_item"
# Coluna geography(Point) de occurrence com o ponto da ocorrência; fica fora do upsert_rows (ver scripts/load/coordinates.py)
OCCURRENCE_COORDINATES_COL = "coordinates"
# SRID das coordenadas das ocorrências (WGS 84, o do GPS de campo), o mesmo do geography(Point, 4326) do schema.sql
COORDINATES_SRID = 4326

# === Pendências de revisão (review_item) ===
# Pendência registrada pela carga; só a carga abre e resolve as suas
REVIEW_ITEM_SOURCE_ETL = "etl"
# Pendência cadastrada por uma pessoa; a carga nunca lê nem altera
REVIEW_ITEM_SOURCE_MANUAL = "manual"
# Pendência que ainda pede revisão
REVIEW_ITEM_STATUS_OPEN = "open"
# Pendência que deixou de valer; a linha fica, como histórico
REVIEW_ITEM_STATUS_RESOLVED = "resolved"

# === Constantes de negócio usadas na etapa clean ===

# Correções de vocabulário em Observações (SPP)
REMARK_REGEX_FIXES = [
    (r"poste de cimento", "cimento"),
    (r"cimento de placa[^;]*pau[\s\-]?brasil", "cimento"),
    (r"acro\s*\[\s*fotos\s*\]", "acro"),
    (r"\bacro\b", "acrocárpico"),
    (r"\bpleuro\b", "pleurocárpico"),
    (r"\bc(?:\s*[\./]\s*|\s+)?esp\b", "com esporófito"),
]

# === Constantes de negócio usadas no load final ===
 
# Legendas Tabela_Briofitas: FILO id/nome/sigla
PHYLUM_NAME_MAP = {
    "M": "Musgos",
    "H": "Hepáticas",
}
 
# Legendas Tabela_Briofitas: Substrato
SUBSTRATE_NAME_MAP = {
    "RZ": "Raiz de árvore",
    "S": "Solo",
    "TD": "Tronco em decomposição",
    "TV": "Tronco vivo",
    "A": "Artificial",
}
 
# Legendas Tabela_Briofitas: StatusIdentificacao
IDENTIFICATION_STATUS_DESCRIPTION_MAP = {
    1: "Identificada",
    2: "Parcialmente Identificada",
    3: "Dúvida",
}
 
# Coordenadas das parcelas 
PLOT_COORDINATES = {
    "1": "22° 45' 54.2\"S 43° 41' 31.1\"O",  
    "2": "22° 45' 57.3\"S 43° 41' 34\"O",     
    "3": "22° 45' 54.3\"S 43° 41' 33.7\"O",   
    "4": "22° 45' 54.9\"S 43° 41' 34.5\"O",   
    "5": "22° 45' 59.3\"S 43° 41' 37.5\"O",   
}

# Briófitas coletadas e herborizadas (Darwin Core basisOfRecord)
SPP_BASIS_OF_RECORD = "PreservedSpecimen"

# São as árvores vivas do arboreto, não material herborizado como o SPP;
# vale também para as árvores vivas do Inventário
ARBORETUM_SPECIMENS_BASIS_OF_RECORD = "LivingSpecimen"

# Sufixo de origem do epíteto que não reconcilia entre fontes (ADR-0003); entra na chave
# da espécie, então mudar um caractere muda as espécies gravadas
ORIGIN_SUFFIX_FORMAT = " [{sheet}#{row}]"
 

# Canteiro C 
CANTEIRO_C_SHEET_NAME = "Canteiro C - Rosa dos Ventos"

COL_CANTEIRO_C_FAMILIA = "Família"
COL_CANTEIRO_C_ESPECIE = "Espécie"
COL_CANTEIRO_C_ORIGEM = "Origem"
COL_CANTEIRO_C_DOMINIO = "Domínio fitogeográfico"
COL_CANTEIRO_C_CATEGORIA_CNCFLORA = "Categoria CNCFlora"
COL_CANTEIRO_C_NUMERO_LACRE = "Numeração lacre"
COL_CANTEIRO_C_LOCALIZACAO = "Localização canteiro"
COL_CANTEIRO_C_ALTURA = "height_m"

CLN_CANTEIRO_C_TABLE = "cln_canteiro_c"
