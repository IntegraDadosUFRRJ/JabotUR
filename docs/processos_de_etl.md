# Processos de ETL — JabotUR

> Manter este arquivo como fonte única daqui pra frente,
> os PDFs originais ficam como referência histórica.
> Ligado a `ONBOARDING.md` (visão geral de convenções), `data_dictionary.md`
> (colunas e regras de negócio entre fontes) e `JabotUR_DER.md` (schema e
> ADRs), onde uma regra já está documentada em um desses, aqui só aponta
> pra ela, pra não duplicar e divergir com o tempo.

---

## 1. Fluxo geral: staging -> clean -> load

O pipeline mantém a origem do dado rastreável e organiza a limpeza em
camadas progressivas, cada uma com uma responsabilidade específica:

**Staging:** leitura das abas da planilha pelo `read_xlsx` do DuckDB com
`all_varchar = true` e `stop_at_empty = false` (`scripts/staging/xlsx_sheet.py`).
O staging troca inteiros exportados com decimal (`'1.0'` -> `'1'` via
`regexp_replace`), deixa de fora linhas que não têm nenhum dado nas colunas
mapeadas (`WHERE coalesce(...) IS NOT NULL`, `xlsx_sheet.py`) e
acrescenta a linhagem (`_source_file`, `_source_sheet`, `_source_row`) e
`_loaded_at`.

**Clean:** segunda camada de tabelas, recebendo o staging. Aqui sim
acontece transformação: limpeza de digitação, fill-down, normalização de
vocabulário, parsing de campos compostos. A transformação roda no DuckDB
(**ADR-0013**), que lê o staging do Postgres anexado, executa a query do
arquivo `.sql` de cada fonte (chamando os parsers Python registrados em
`scripts/clean/duckdb_parsers.py`) e grava a tabela `cln_*` direto no
Postgres com `db_utils.replace_table`. **Regra central: clean
nunca descarta linha.** Problema de qualidade de dado vira **coluna**
(`parse_status`, `needs_review`, `reconcile_across_sources`, conforme a
fonte), nunca uma linha removida ou um dataframe separado. Quem decide o
que fazer com a sinalização é a camada de load, não o clean.

**Load:** lê a tabela clean e resolve pras tabelas normalizadas finais no
Postgres. A resolução de chave natural (get-or-create) é feita inteiramente
em **Python puro** (`load/taxonomy.py`), não em SQL, um dict com tupla
como chave decide se uma família/gênero/autor/espécie já existe ou precisa
de um id novo. Isso é o que garante que a mesma espécie citada em fontes
diferentes resolva pro mesmo registro. A gravação usa o DuckDB anexado ao
Postgres (`db_utils.postgres_duckdb()`): `db_utils.replace_table` recria as
tabelas de staging e clean, e nos loads `db_utils.upsert_rows` (upsert por
`id` via `_upsert_by_id_statement`) grava dimensões e fatos e
`db_utils.insert_ignore_rows` grava tabelas associativas, tudo dentro de uma
única transação por fonte (`db_utils.transaction(con)`).
`db_utils.write_dataframe_to_postgres` agora aceita apenas `mode="replace"`
(default) e só é usada pelo Canteiro C (os modos `"upsert"` e
`"append_composite"` saíram).

Toda fonte nova segue essas três camadas, reaproveitando `taxonomy.py`
sempre que o conceito for compartilhado (família/gênero/autor/epíteto) e
só criando tabela/lógica nova para o que for exclusivo daquela fonte.

---

## 2. Regras de transformação por fonte

### 2.1 SPP (Briófitas)

| Coluna | Regra |
|---|---|
| Parcela | Fill-down; substituir "4*" por "4" (o asterisco é sufixo na planilha original) |
| Amostra | Fill-down |
| StatusIdentificacao | Significado em tabela externa, conforme legenda |
| Filo | Juntar sigla + nome completo |
| Família | Transpor os dados |
| Gênero | Transpor os dados |
| Espécie | Vira `epithet` (`transforms/epithet.py` remove a abreviação de gênero; separa `cf.`/`aff.` para `occurrence.identification_qualifier` conforme ADR-0006; se sobrar vazio, `sp` ou `sp.`, como em `G. sp.`, `G. sp` ou `G.`, devolve `None` e a espécie entra como gênero-só conforme ADR-0003) |
| Autor | Transpor os dados |
| Forma de Vida | Ausente -> NULL |
| Substrato | Fill-down; significado da sigla via legenda; multivalorado, separado por "+" |
| Observações | Conversões pontuais (`"poste de cimento"`/`"cimento de placa de pau brasil"` -> `"cimento"`, `"acro [fotos]"` -> `"acrocárpico"` (as regras de `REMARK_REGEX_FIXES` se aplicam em cadeia)); ausente -> NULL; multivalorado por ";" |

### 2.2 Arboreto — observações gerais sobre a coluna "Espécie"

A coluna de espécie do arboreto não segue um padrão único, o parser
(`transforms/scientific_name.py`) precisa cobrir, todos vistos em dados
reais:

- **Padrão simples**: `"Astronium concinnum Schott"` → Astronium(gênero) +
  concinnum(epíteto) + Schott(autor)
- **Infraespecífico antes do autor**: `"Anadenanthera colubrina var. cebil
  (Griseb.) Altschul"`, "var. cebil" logo após o epíteto, autor depois
- **Infraespecífico depois do autor**: `"Anadenanthera colubrina (Vell.)
  Brenan var. colubrina"` autor da espécie primeiro, "var. colubrina"
  depois (convenção botânica: a variedade autônima herda o autor da
  espécie)
- **Só gênero**: alguns registros têm só o gênero, sem epíteto,
  planilha incompleta na fonte
- **Gênero + "sp."**: `"Citrus sp."`, `"Eugenia sp"`, marcador de espécie
  indeterminada; tratado como gênero-só (ADR-0003). O escopo é só `sp.`/`sp`
  sem nenhum texto depois: `spp.`, `sp. 1` e `sp.` seguido de autor não estão
  cobertos
- **Morfo-espécie**: placeholder tipo `"Morfo-Espécie 1"` pra espécime
  ainda não identificado a nível de espécie/gênero
- **Qualificador de incerteza**: `"Handroanthus cf ochraceus (Cham.)
  Mattos"`, "cf"/"aff" entre gênero e epíteto, indicando identificação
  não confirmada

Ver **ADR-0003** e `JabotUR_DER.md` (nota em `species`) pra decisão de produto
sobre como cada um desses casos é registrado hoje.

### 2.3 Arboreto — Lista Completa (SPS)

| Coluna | Regra |
|---|---|
| Família | Transpor os dados |
| Espécie | Script de parsing -> Gênero + Epíteto + Infraespecífico + Autor |
| Distribuição | Transpor dados (mapeia pra `species_status.origin`) |
| Grau de Ameaça | Transpor dados |
| Domínios Fitogeográficos | Multivalorado, separado por "," |
| Endemismo | Converter pra boolean |
| Distribuição geográfica | Multivalorado por ","; separar entre países e estados (com a conexão estado→país); menções que não decompõem em país/estado (regiões, áreas livres tipo "W. Indian Ocean") vão pra tabela separada (`species_geographic_area`) |

*(Ainda não implementado.)*

### 2.4 Arboreto — Espécimes

> **Nota sobre Extração e Linhas Ocultas:** O `read_xlsx` do DuckDB (`scripts/staging/xlsx_sheet.py`) lê todas as linhas da aba que tenham dado nas colunas mapeadas, inclusive linhas ocultas no Excel (se houver), gravando em `stg_arboretum_specimens` e `cln_arboretum_specimens`. Quando faltam dados botânicos ou há placeholders (ex.: "Cássia Rosa", "sem identificação"), as linhas recebem `needs_review = True` na camada clean e entram em `occurrence` com `id_species = NULL` durante o load (`scripts/load/load_arboretum_specimens.py`).

| Coluna | Regra |
|---|---|
| Família | Transpor os dados |
| Espécie | Script de parsing (mesmo do item 2.2) |
| N° de Registro | Identificar tipo de lacre (amarelo = prefixo "RBRv"; azul = só numeração). Quando os dois existirem na mesma linha, o azul prevalece por ser o mais recente. Ex.: `RBRv90000293 (LACRE AZUL 0015124)` -> mantém só o azul |
| Setor | Transpor os dados |
| Canteiro | Excluir coluna (sem dados na fonte) |
| Descrição da localização | Transpor; maioria NULL, tratar como NULL de verdade no load, nunca string `"N/A"` |
| Estado reprodutivo | Mesma regra acima, NULL de verdade; nunca criar uma linha `"N/A"` em `reproductive_status` via get-or-create |
| Procedência | Excluir coluna (sem dados na fonte) |
| ADICIONAR | Excluir coluna (sem dados na fonte) |


### 2.5 Arboreto — Canteiro C

> **Nota sobre Estrutura das Fontes (Excel):** "Espécimes" e "Canteiro C" são **abas do mesmo arquivo** Excel (`data/arboretum_floristic_diversity.xlsx`), e não a mesma planilha com filtros aplicados. Cada aba é processada por rotinas de extração independentes, respeitando as colunas e regras de negócio específicas de cada uma.

| Coluna | Regra |
|---|---|
| Família | Transpor os dados |
| Espécie | Script de parsing (mesmo do item 2.2) |
| Origem | Canonicalizar "Exótico"/"Exótica" para um valor único; `"na"`/vazio -> NULL |
| Domínio fitogeográfico | Multivalorado por vírgula; `"na"`/vazio -> nenhuma linha inserida na tabela associativa `species_domain` (ver ADR-0008), nunca criar um domínio "N/A" |
| Grau de Ameaça (Categoria CNCFlora) | Uppercase; `"na"`/vazio -> código IUCN real `NA` (ADR-0005), nunca NULL |
| Numeração lacre | Sem prefixo "RBRv" = lacre azul, mesmo sem a palavra "AZUL" escrita (ADR-0009) |
| Localização canteiro | "SCC1-4" e "S2C2"/"S2C4" são códigos legítimos (confirmados contra o Setor real de Espécimes), mapeados para o mesmo `sector` compartilhado |
| Altura (m) | Linhas 183, 184 e 185 têm erro de digitação que passa incólume pela conversão para número, forçar NULL nestas linhas e flagar o status |

*(Staging e clean já existem em `scripts/`; o load ainda não foi implementado.)*

### 2.6 Arboreto — Citações bibliográficas (Monografia Gabriel, Livro Pesquisas no JB, JABOT)

As 3 abas compartilham estrutura idêntica, um script parametrizado por
fonte em vez de três quase iguais.

| Coluna | Regra |
|---|---|
| Família | Fill-down |
| Espécie | Script de parsing (mesmo do item 2.2) |
| Quant | Converter para número (`TRY_CAST` + `isfinite`); quantidade ausente ou inválida vira `NULL` e só marca `needs_review = True`, sem mudar o `parse_status` do nome científico (`unparseable_quantidade` não é mais gravado; o valor bruto original se consulta no staging pela chave `_source_file`, `_source_sheet`, `_source_row`) |

**Linhas de totais.** Duas das três abas terminam em linha de somatório
(Monografia Gabriel e Livro Pesquisas no JB). O staging preserva todas as
linhas com dado nas colunas mapeadas (ADR-0012); o clean marca como
`parse_status = "total_row"` a linha com família original e espécie vazias
e quantidade igual à soma das linhas anteriores da mesma aba (soma acumulada
por aba, com ordem explícita), com `needs_review = False` e
`reconcile_across_sources = False`; o load a ignora com log, sem criar
citação. Linha vazia cuja quantidade não bate com a soma continua
`unparseable` (`needs_review = True`).

### 2.7 Arboreto — Inventário do JB (Gabriel)

O inventário (`data/arboretum_inventory.xlsx`) entra por três abas independentes no staging (`stage_arboretum_inventory.py`) e no clean (`clean_arboretum_inventory.py`, com um `.sql` por aba mais `clean_arboretum_inventory_measures.sql`):

- **`tabela_campo_coordenadas`** (`stg/cln_arboretum_inventory_field`): uma linha por árvore, com `Lacre completo (TCC)`, coordenadas WGS84 e medidas do primeiro fuste.
- **`Atualizada`** (`stg/cln_arboretum_inventory_updated`): um fuste por linha; a linha principal traz `Número` e nome, e os fustes extras (`extra_stem`) vêm logo abaixo sem `Número` nem nome; termina com linha de totais marcada por soma de controle na coluna `Observação` (`total_row`, ADR-0012).
- **`CAP_Coluna`** (`stg/cln_arboretum_inventory_stems`): uma linha por árvore com até oito CAPs lado a lado (`gbh..gbh_7`); na consolidação entra só para conferir o nome científico e registrar linhagem, sem criar árvore.

**Clean:** junta `Gênero` e `Epíteto` em `name_raw` e passa pelo mesmo parser de 2.2 (`transforms/scientific_name.py`); `Nome Científico` não é mapeado. Árvores marcadas como `"morta"` recebem `parse_status = "dead_tree"` e ficam sem família nem campos de nome. Medidas e coordenadas passam pela macro de conversão (`measurement_status`: `ok`, `invalid_number` ou `excel_date_serial` para inteiros a partir de `10000` em alturas). Qualquer status de nome fora da lista aceita ou `measurement_status <> 'ok'` liga `needs_review = True`. O lacre só passa por `trim`, sem a regra do lacre azul.

**Consolidação e pareamento (`scripts/load/inventory_trees.py`):**

1. Cada linha de `tabela_campo_coordenadas` vira uma árvore; cada linha principal de `Atualizada` sem par em `tabela_campo_coordenadas` vira uma árvore só de `Atualizada` (sem lacre nem coordenada). Fustes `extra_stem` de `Atualizada` se ligam à linha principal anterior.
2. O pareamento entre abas usa a chave `(Número, Ponto-GPS)`. Chave com `NULL` nunca casa. Quando a chave é única nos dois lados, o casamento é direto. Quando a chave se repete, o par casa pela ordem de aparição confirmada pelo CAP (tolerância de `0.05` cm em `ARBORETUM_INVENTORY_GBH_TOLERANCE_CM`), invertendo se só a inversão bater, e mantendo a ordem com pendência (`unconfirmed_pair`) quando o CAP não confirma ou os dois lados têm quantidades diferentes.
3. `CAP_Coluna` casa com as árvores já montadas pela mesma regra, mas nunca cria árvore.
4. Árvore morta nunca se junta a árvore viva, mesmo quando `(Número, Ponto-GPS)` coincide: ficam separadas e recebem pendência `dead_live_conflict`.

**Precedência dos campos na árvore consolidada:**

| Campo | Regra de precedência |
|---|---|
| Espécie (`family`, `genus`, `epithet`, `infraspecific`, `author`, `identification_qualifier`) | vence o `name_normalized` em que duas abas concordam; sem acordo, vence `Atualizada` (`Atualizada > tabela_campo > CAP_Coluna`). Divergência abre `species_divergence` |
| Alturas (`bole_height_m`, `total_height_m`) | linha principal de `Atualizada` > `tabela_campo_coordenadas` > primeiro `extra_stem` com valor. Divergência entre abas ou em fuste extra abre `height_divergence` |
| Flor e Fruto (`flower`, `fruit`) | `tabela_campo_coordenadas` > `Atualizada`; apenas `X`/`x` vira `TRUE` (vazio vira `NULL`). Divergência abre `flower_fruit_divergence` |
| Fustes (`stem_measurement`) | `Atualizada` (principal + `extra_stem`) quando há par; senão o fuste 1 de `tabela_campo_coordenadas` |
| Lacre e coordenadas | exclusivos de `tabela_campo_coordenadas` (árvore morta fica sem coordenada); lacre ou coordenada repetidos abrem `repeated_seal` / `repeated_coordinates` |
| `gps_point` | `tabela_campo_coordenadas`, ou `Atualizada` nas árvores só de `Atualizada` |

**Carga e pendências (`scripts/load/load_arboretum_inventory.py`):** grava uma `occurrence` por árvore (`LivingSpecimen` para viva, `HumanObservation` com `id_species = NULL` para morta), `occurrence_inventory`, `stem_measurement`, `occurrence.coordinates` (PostGIS WGS84 via `coordinates.py`) e todas as linhas de origem usadas na árvore em `lineage` + `occurrence_lineage` (N:1). Cada motivo acumulado na árvore vira uma linha `source = 'etl'` em `review_item`: a carga abre motivos novos, reabre motivos resolvidos que voltaram e marca como `resolved` motivos que sumiram da árvore, sem apagar histórico nem tocar em pendências `manual` ou de outras fontes (lista completa dos códigos em `data_dictionary.md`).

**O que fica fora da carga:**

- Saem só no log da carga (não entram em `occurrence` nem em `lineage`): linhas `total_row` da `Atualizada`, fuste `extra_stem` sem linha principal anterior, e linhas de `CAP_Coluna` sem par (`unpaired_row`) ou em conflito morta x viva (`dead_live_conflict`).
- Colunas fora das tabelas finais: `Observação` da `Atualizada` (contador usado só na soma de controle da `total_row`), `DAP (cm)` (calculável do CAP, fica só no clean) e `Popular` (fica para o PR de atributos da espécie).
- Abas fora do pipeline: `coordenadas_geográficas` (waypoints não casam com as árvores, polígono não é limite confirmado do JB e datas aguardam confirmação, ADR-0016), resumos, cópias e abas de atributos da espécie.

A carga supõe o banco recriado a partir do `schema.sql`; com a planilha alterada num banco já carregado, CAP e coordenadas não são regravados e uma mudança de pareamento faz a carga parar com erro. Isso se resolve com as migrations, depois do Inventário.


---

## 3. Pendências

- Inventário do JB (Gabriel): a aba `coordenadas_geográficas` fica fora do pipeline por enquanto (os waypoints não casam com as árvores, o polígono não é o limite confirmado do JB e as datas aguardam confirmação, ADR-0016), e o nome popular (`Popular`) entra no PR de atributos da espécie.
- Canteiro C (já tem `stage_arboreto_canteiro_c.py` e `clean_arboreto_canteiro_c.py` em `scripts/`, faltando o load) e Lista Completa (Sps) do arboreto (ainda não iniciada).
- Limpador de nomes: ainda não integrado.
  Ponto de encaixe já definido: pré-processamento antes de
  `stage_arboretum_*`, substituindo a coluna "Espécie" bruta pela versão
  corrigida, sem mudar o resto do pipeline.
