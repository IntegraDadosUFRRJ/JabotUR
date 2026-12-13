# ADR-0016 — Integração do inventário do Gabriel, tabela ponte de lineage e `origin_sheet`

**Data:** 03/12/2026
**Status:** Proposto
**Autor(es):** Davidson
**Relação com outras decisões:** Altera o ADR-0011 (tira `id_lineage` dos fatos e cria a tabela `lineage` com pontes) e a forma física da chave de origem nos ADRs 0001 e 0007; alinha a regra de `origin_sheet` entre ADR-0007, DER, `schema.sql` e ADR-0011.

---

## Contexto

O inventário do Gabriel é um levantamento das árvores do Jardim Botânico. Em campo, cada árvore recebe um lacre, tem a circunferência medida em cada fuste (cada tronco ou ramificação principal da mesma árvore medida separadamente) e ganha coordenadas de GPS em WGS84. Esse levantamento não cabe em `occurrence_arboretum`, porque a tabela foi feita para setor e estado reprodutivo, campos que não existem aqui. Além disso, na planilha original o número do lacre vem cortado, alguns lacres se repetem em indivíduos diferentes, e os fustes extras aparecem espalhados entre colunas adicionais e linhas sem identificação.

O trabalho também esbarrou em dois problemas de lineage (rastreabilidade que liga cada registro no banco ao arquivo, aba e linha exata da planilha de origem):

1. **Cardinalidade de lineage:** Uma mesma árvore do inventário reúne dados de várias abas e linhas, enquanto o ADR-0011 previa um único `id_lineage` dentro de cada tabela de fato (e a tabela `lineage` ainda nem existe no `schema.sql`).
2. **Divergência de regra de obrigatoriedade:** Os documentos do projeto divergiam sobre `origin_sheet`: o ADR-0007 e o DER tratavam a coluna como obrigatória a partir do arboreto, enquanto o `schema.sql` e o ADR-0011 a deixavam aceitando NULL por causa do SPP, que tem uma única aba por arquivo.

## Decisão

Cada árvore viva do inventário vira um registro em `occurrence` (`basis_of_record = 'LivingSpecimen'`), ligado 1:1 a uma tabela própria (`occurrence_inventory`) com o lacre, as alturas e os dados de campo, e 1:N a uma tabela de fustes (`stem_measurement`), uma linha por tronco medido. A árvore é identificada pela coluna `Lacre completo (TCC)`, transcrita da Tabela 5 do TCC para a planilha do Inventário. A coordenada passa a ser uma coluna de `occurrence`, valendo para qualquer fonte com ponto. A rastreabilidade passa a ficar na tabela `lineage`, ligada aos registros por tabelas ponte para todas as fontes do banco.

1. **Tabelas do inventário:** Cada árvore tem seus dados de campo em `occurrence_inventory` (`id` PK/FK de `occurrence`, `registration_number`, `gps_point`, `flower` e `fruit` como `boolean` (`X` ou `x` = verdadeiro; vazio = NULL), `bole_height_m` e `total_height_m`). Cada fuste vira uma linha em `stem_measurement` (PK composta por `id_occurrence` e `stem_number`, contendo `gbh_cm`). A coluna `Observação` da `Atualizada` é um contador usado só na soma de controle da linha de totais (ADR-0012) e não é carregada. O nome popular (`Popular`) fica para o PR de atributos da espécie.
2. **Chave da árvore e pareamento entre abas:** Na `tabela_campo_coordenadas`, o indivíduo é identificado pelo lacre completo com a coordenada; quando o lacre ou a coordenada se repete em mais de uma linha, as árvores recebem pendência em `review_item` até a conferência. Para ligar `Atualizada` e `CAP_Coluna` às árvores de `tabela_campo_coordenadas`, o pareamento usa o par `(Número, Ponto-GPS)`: quando a chave é única nos dois lados, o casamento é direto; quando o par se repete, as linhas casam pela ordem de aparição confirmada pelo CAP (tolerância de `0.05` cm em `ARBORETUM_INVENTORY_GBH_TOLERANCE_CM`), invertendo se só a inversão bater, e mantendo a ordem com pendência em `review_item` quando o CAP não confirma ou os lados têm quantidades diferentes. Chave com NULL nunca casa. A aba `CAP_Coluna` entra só para conferência e nunca cria árvore (linhas sem par ficam só no log). Árvores vivas presentes só na `Atualizada` entram sem lacre nem coordenada, com pendência em `review_item`. Uma árvore morta nunca se liga a uma árvore viva, nem quando `(Número, Ponto-GPS)` coincide: ficam separadas e recebem pendência em `review_item` (na `CAP_Coluna`, o conflito vai para o log e para a pendência da árvore).
3. **Fontes, alturas e DAP:** Três abas entram no staging (`CAP_Coluna`, `tabela_campo_coordenadas` e `Atualizada`), com a `Atualizada` como fonte principal de fustes e alturas. A altura vale para a árvore inteira, com precedência da linha principal da `Atualizada`; se vazia, `tabela_campo_coordenadas`; se vazia, o primeiro fuste extra com altura. Se as abas discordarem ou um fuste extra tiver altura diferente, o caso gera pendência em `review_item`. O DAP não é salvo no banco (é calculado do CAP); a coluna `dbh_cm` fica no clean só para conferência.
4. **Espécie e autor:** O nome vem das colunas `Gênero` e `Epíteto`, não de `Nome Científico`, o autor continua na chave da espécie pelo ADR-0015 e a morfoespécie segue o ADR-0003, com sufixo de origem. Divergências entre abas adotam o nome em que duas abas concordam (ou o da `Atualizada`, sem acordo) e geram pendência em `review_item`. A conferência com a tabela do Marcelo pelo lacre não é possível, porque os lacres do Inventário e dos Espécimes são de sistemas diferentes; ela fica para depois, por espécie ou local.
5. **Clean, árvores mortas e arboreto:** Nenhuma linha é descartada no clean (ADR-0012), que usa `dead_tree`, `extra_stem`, `total_row` e `measurement_status` (medida inválida ou serial de data do Excel vira NULL com `needs_review = True` no clean); na carga, qualquer linha de origem usada na árvore que veio do clean com `needs_review = True` gera pendência em `review_item`. Árvores mortas entram em `occurrence` com `basis_of_record = 'HumanObservation'`, `id_species = NULL` e sem coordenada, como registro histórico, sem contar como erro; `total_row` é ignorada no load com log. Não há reconciliação de indivíduos com o arboreto.
6. **Coordenadas em `occurrence`:** Cria a coluna `coordinates` (`geography(Point, 4326)`, nullable, com índice GiST) na própria `occurrence`, evitando o nome `location` por causa de `location_description`. Todas as fontes usam WGS84, fontes ou linhas sem ponto ficam com NULL (ADR-0008) e todas as coordenadas do inventário contam como do JB, sem filtro por polígono.
7. **Outras abas da planilha:** Abas de atributos de espécie ficam para o PR de atributos da espécie; resumos e cópias ficam fora do pipeline; `coordenadas_geográficas` fica fora por enquanto: os waypoints não casam com as árvores, o polígono não é o limite confirmado do JB e as datas aguardam confirmação.
8. **Lineage com pontes e `origin_sheet`:** Remove `origin_file`, `origin_sheet`, `origin_row` (e `occurrence_uniq_origin`) de `occurrence` e `bibliographic_citation`, e cria `lineage` (com índices únicos cobrindo `origin_sheet` nulo e não nulo, no padrão do ADR-0002) e as pontes `occurrence_lineage` e `bibliographic_citation_lineage` (PK composta e `UNIQUE (id_lineage)`: uma linha da planilha aponta para no máximo um fato, mas um fato pode reunir várias linhas). Nas fontes 1:1 (SPP, Espécimes e Citações), o loader reaproveita o fato já ligado ao `id_lineage` na ponte; no Inventário (N:1), resolve pela chave da árvore e grava cada linha de origem uma única vez nas pontes. Os ADRs 0001, 0007 e 0011 recebem nota de revisão. No banco, `origin_sheet` aceita NULL (caso do SPP); nas fontes multiaba, a presença da aba é garantida pelo teste `test_multisheet_origin_sheet_is_not_null`.
9. **Pendências de revisão (`review_item`):** Cria a tabela `review_item` com uma linha por pendência, ligada exatamente a uma `occurrence` ou a uma `bibliographic_citation` (`CHECK (num_nonnulls(id_occurrence, id_bibliographic_citation) = 1)`), contendo `reason` (código do motivo nas pendências do ETL, texto livre nas manuais), `note`, `source` (`'etl'` ou `'manual'`) e `status` (`'open'` ou `'resolved'`). Dois índices únicos parciais (`review_item_uniq_etl_occurrence` e `review_item_uniq_etl_citation`, filtrados por `WHERE source = 'etl'`) garantem no máximo uma pendência do ETL por registro e motivo. A carga abre motivos novos, reabre motivos resolvidos que voltaram a aparecer e marca como `'resolved'` motivos que deixaram de valer na árvore, sem apagar histórico; pendências `'manual'` e pendências de outras fontes nunca são tocadas pela carga.

## Alternativas consideradas

| Alternativa | Motivo da rejeição |
|---|---|
| Reaproveitar `occurrence_arboretum` | Setor e estado reprodutivo não existem no inventário; o padrão do projeto é uma tabela específica por fonte conectada ao supertipo `occurrence` (ADR-0001). |
| Chave só pelo `Número` | Na planilha o número vem cortado e, mesmo com o lacre completo, os lacres repetidos têm coordenadas e CAP diferentes e exigem desempate pela coordenada. |
| Agrupar os lacres repetidos como fustes da mesma árvore | Fustes da mesma árvore dividiriam a mesma coordenada, mas as linhas repetidas têm coordenadas e CAP diferentes. |
| Guardar coordenadas em `occurrence_inventory` | Obrigaria o app a juntar tabelas por fonte nas consultas de mapa e proximidade e impediria fontes futuras de reutilizar a mesma coluna; no Darwin Core a coordenada é atributo da ocorrência. |
| Filtrar coordenadas pelo polígono | O limite oficial do JB não é conhecido com precisão, então o filtro descartaria pontos válidos do levantamento. |
| Guardar altura por fuste em `stem_measurement` | Nas linhas de fuste extra quase não há altura preenchida, indicando que a altura é medida da árvore (`occurrence_inventory`). |
| Guardar o DAP no banco | Cria duas fontes de verdade para um valor calculado direto de CAP / π; a coluna `dbh_cm` fica no clean só para conferência. |
| Ponte de lineage só para o inventário | Manteria dois modelos diferentes de rastreabilidade no banco (`id_lineage` no fato para umas fontes e ponte para o inventário) sem resolver a divergência de `origin_sheet`. |
| Colunas `needs_review`/`review_reason` na satélite | Não permitem pendências cadastradas pelo JB nem histórico de resolução; a tabela `review_item` serve também ao futuro painel administrativo. |

## Consequências

**Positivas:**
- Cada indivíduo do inventário gera uma única `occurrence` com seus fustes em `stem_measurement`, preservando árvores mortas e sinalizando divergências sem descartar dados no clean.
- Coordenadas em `occurrence.coordinates` (PostGIS WGS84 com índice GiST) centralizam mapa e busca por proximidade numa tabela só, pronta para fontes futuras com ponto.
- Um único modelo de rastreabilidade (`lineage` + tabelas ponte) passa a valer para todos os fatos do banco, resolvendo a divergência de `origin_sheet`.

**Negativas / trade-offs aceitos:**
- Exige PostGIS ativo no Postgres, alteração de `occurrence` e `occurrence_remark`, e atualização dos loaders e testes de origem das fontes já carregadas (SPP, Citações e Espécimes); a coordenada é gravada por um `UPDATE` no próprio Postgres (`scripts/load/coordinates.py`), porque o upsert pelo DuckDB não grava `geography`.
- Nas abas sem coordenada (`CAP_Coluna` e `Atualizada`), pares `(Número, Ponto-GPS)` repetidos e linhas ausentes de `tabela_campo_coordenadas` dependem de pendências em `review_item` e da regra de pareamento por ordem confirmada pelo CAP.
- Pelo ADR-0015, espécies do inventário sem autor entram com `id_author = NULL` e ficam separadas na chave de registros de outras fontes que tenham autor preenchido.

**Impacto no código existente:**
- Arquivos/tabelas afetados: `scripts/db/schema.sql` (PostGIS, `occurrence.coordinates` com índice GiST, remoção de `origin_*` dos fatos, FK de `occurrence_remark` apontando para `occurrence`, `lineage`, `occurrence_lineage`, `bibliographic_citation_lineage`, `occurrence_inventory`, `stem_measurement` e `review_item`), planilha `data/arboretum_inventory.xlsx` com a coluna `Lacre completo (TCC)`, módulos de `staging/`, `clean/` e `load/` do inventário (`scripts/load/lineage.py`, `scripts/load/inventory_trees.py`, `scripts/load/load_arboretum_inventory.py`, `scripts/load/coordinates.py`), `scripts/run_pipeline.py`, loaders e testes de origem de SPP, Citações e Espécimes e `scripts/config.py` (em CODEOWNERS). Também atualiza `README.md`, `docs/ONBOARDING.md`, `docs/der/JabotUR_DER.md`, `docs/data_dictionary.md`, `docs/processos_de_etl.md`, `docs/panorama_tecnico_jabotur.md` e notas de revisão nos ADRs 0001, 0003, 0006, 0007, 0011 e 0012.
- Precisa de migração? Não: o banco é recriado do zero a partir do `schema.sql` até o fim do Inventário, e depois dele as mudanças viram migrations.
- É retroativo? Sim, porque a criação de `lineage`, das tabelas ponte, da FK em `occurrence_remark` e de `occurrence.coordinates` muda o esquema e os loaders de todas as fontes já carregadas.
- Verificação exigida:
  - Cada árvore do inventário aparece uma vez em `occurrence`, com seus fustes em `stem_measurement`; as árvores mortas ficam com `basis_of_record = 'HumanObservation'` e `id_species = NULL`, e nenhuma morta se liga a uma árvore viva.
  - Nenhuma linha mapeada da planilha se perde no clean, e divergências ou medidas inválidas saem sinalizadas.
  - Coordenadas aparecem em `occurrence.coordinates` (WGS84) apenas nas fontes e registros que têm ponto.
  - Rodar o pipeline duas vezes seguidas mantém as contagens idênticas nas tabelas de fatos e nas pontes de lineage.

## Referências

- Issue/PR relacionado: issue #18, PR #26 (staging do Inventário), PR #27 (clean do Inventário) e PR #28 (ADR-0016, esquema e lineage).
- Documentação e ADRs afetados: `README.md`, `docs/ONBOARDING.md`, `docs/der/JabotUR_DER.md`, `docs/panorama_tecnico_jabotur.md`, `docs/processos_de_etl.md`, `docs/data_dictionary.md`, ADR-0001, ADR-0003, ADR-0006, ADR-0007, ADR-0011 e ADR-0012.

---
_Ao aprovar, mover status para "Aprovado"_
