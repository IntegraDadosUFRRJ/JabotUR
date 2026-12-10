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

1. **Tabelas do inventário:** Cada árvore tem seus dados de campo em `occurrence_inventory` (`id` PK/FK de `occurrence`, `registration_number`, `gps_point`, `flower` e `fruit` como `boolean` (`X` ou `x` = verdadeiro; vazio = NULL), `bole_height_m` e `total_height_m`). Cada fuste vira uma linha em `stem_measurement` (PK composta por `id_occurrence` e `stem_number`, contendo `gbh_cm`). As observações em texto usam `occurrence_remark`, cuja FK passa a apontar para `occurrence` em vez de `occurrence_bryophyte`. O nome popular entra com os atributos da espécie, e a marcação numérica da coluna `Observação` da `Atualizada` fica só no clean até o significado ser documentado.
2. **Chave da árvore:** O indivíduo é identificado pelo lacre completo; nos poucos lacres repetidos (árvores diferentes com coordenadas diferentes), a coordenada desempata e essas árvores ficam com `needs_review` até a conferência. Nas abas sem coordenada, o cruzamento usa lacre e ponto de GPS, e qualquer caso ambíguo ou sem par (incluindo árvores presentes só nas abas sem coordenada) fica sinalizado com `needs_review`. Uma árvore morta nunca se liga a uma árvore viva, nem quando o número e o ponto de GPS coincidem; esses casos ficam com `needs_review`.
3. **Fontes, alturas e DAP:** Três abas entram no staging (`CAP_Coluna`, `tabela_campo_coordenadas` e `Atualizada`), com a `Atualizada` como fonte principal de fustes e alturas. A altura vale para a árvore inteira: se as abas discordarem ou um fuste extra tiver altura diferente, vence a linha principal da `Atualizada` e o caso fica sinalizado com `needs_review`. O DAP não é salvo no banco (é calculado do CAP); a coluna `dbh_cm` fica no clean só para conferência.
4. **Espécie e autor:** O nome vem das colunas `Gênero` e `Epíteto`, não de `Nome Científico`, e o autor continua na chave da espécie pelo ADR-0015. Divergências entre abas são conferidas na tabela do Marcelo; o que não resolver adota o nome em que duas abas concordam e fica com `needs_review`.
5. **Clean, árvores mortas e arboreto:** Nenhuma linha é descartada no clean (ADR-0012), que usa `dead_tree`, `extra_stem`, `total_row` e `measurement_status` (medida inválida ou serial de data do Excel vira NULL com `needs_review`). Árvores mortas entram em `occurrence` com `basis_of_record = 'HumanObservation'`, `id_species = NULL` e sem coordenada, como registro histórico, sem contar como erro; `total_row` é ignorada no load com log. Não há reconciliação de indivíduos com o arboreto; a conferência dos lacres com a tabela do Marcelo fica para depois.
6. **Coordenadas em `occurrence`:** Cria a coluna `coordinates` (`geography(Point, 4326)`, nullable, com índice GiST) na própria `occurrence`, evitando o nome `location` por causa de `location_description`. Todas as fontes usam WGS84, fontes ou linhas sem ponto ficam com NULL (ADR-0008) e todas as coordenadas do inventário contam como do JB, sem filtro por polígono.
7. **Outras abas da planilha:** Abas de atributos de espécie ficam para uma etapa posterior; resumos e cópias ficam fora do pipeline; `coordenadas_geográficas` fica fora por enquanto: os waypoints não casam com as árvores, o polígono não é o limite confirmado do JB e as datas aguardam confirmação.
8. **Lineage com pontes e `origin_sheet`:** Remove `origin_file`, `origin_sheet`, `origin_row` (e `occurrence_uniq_origin`) de `occurrence` e `bibliographic_citation`, e cria `lineage` (com índices únicos cobrindo `origin_sheet` nulo e não nulo, no padrão do ADR-0002) e as pontes `occurrence_lineage` e `bibliographic_citation_lineage` (PK composta e `UNIQUE (id_lineage)`: uma linha da planilha aponta para no máximo um fato, mas um fato pode reunir várias linhas). Nas fontes 1:1 (SPP, Espécimes e Citações), o loader reaproveita o fato já ligado ao `id_lineage` na ponte; no Inventário (N:1), resolve pela chave da árvore e grava cada linha de origem uma única vez nas pontes. Os ADRs 0001, 0007 e 0011 recebem nota de revisão. No banco, `origin_sheet` aceita NULL (caso do SPP); nas fontes multiaba, a presença da aba é garantida pelo teste `test_multisheet_origin_sheet_is_not_null`.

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

## Consequências

**Positivas:**
- Cada indivíduo do inventário gera uma única `occurrence` com seus fustes em `stem_measurement`, preservando árvores mortas e sinalizando divergências sem descartar dados no clean.
- Coordenadas em `occurrence.coordinates` (PostGIS WGS84 com índice GiST) centralizam mapa e busca por proximidade numa tabela só, pronta para fontes futuras com ponto.
- Um único modelo de rastreabilidade (`lineage` + tabelas ponte) passa a valer para todos os fatos do banco, resolvendo a divergência de `origin_sheet`.

**Negativas / trade-offs aceitos:**
- Exige PostGIS ativo no Postgres, alteração de `occurrence` e `occurrence_remark`, e atualização dos loaders e testes de origem das fontes já carregadas (SPP, Citações e Espécimes), além de validar a leitura/escrita de `geography` via `ATTACH` do DuckDB.
- Nas abas sem coordenada (`CAP_Coluna` e `Atualizada`), os lacres repetidos e as linhas ausentes de `tabela_campo_coordenadas` dependem de sinalização em `needs_review` e de uma regra de pareamento definida na carga do Inventário.
- Pelo ADR-0015, espécies do inventário sem autor entram com `id_author = NULL` e ficam separadas na chave de registros de outras fontes que tenham autor preenchido.

**Impacto no código existente:**
- Arquivos/tabelas afetados: `scripts/db/schema.sql` (PostGIS, `occurrence.coordinates` com índice GiST, remoção de `origin_*` dos fatos, FK de `occurrence_remark` apontando para `occurrence`, `lineage`, `occurrence_lineage`, `bibliographic_citation_lineage`, `occurrence_inventory` e `stem_measurement`), planilha `data/arboretum_inventory.xlsx` com a coluna `Lacre completo (TCC)`, módulos de `staging/`, `clean/` e `load/` do inventário (incluindo `scripts/load/lineage.py`), loaders e testes de origem de SPP, Citações e Espécimes, `scripts/config.py` e eventualmente `scripts/db/db_utils.py` se o tipo `geography` exigir ajuste no `ATTACH` (ambos em CODEOWNERS). Também atualiza `docs/der/JabotUR_DER.md`, `docs/data_dictionary.md`, `docs/processos_de_etl.md`, `docs/panorama_tecnico_jabotur.md` e notas de revisão nos ADRs 0001, 0007 e 0011.
- Precisa de migração? Não: o banco é recriado do zero a partir do `schema.sql` até o fim do Inventário, e depois dele as mudanças viram migrations.
- É retroativo? Sim, porque a criação de `lineage`, das tabelas ponte, da FK em `occurrence_remark` e de `occurrence.coordinates` muda o esquema e os loaders de todas as fontes já carregadas.
- Verificação exigida:
  - Cada árvore do inventário aparece uma vez em `occurrence`, com seus fustes em `stem_measurement`; as árvores mortas ficam com `basis_of_record = 'HumanObservation'` e `id_species = NULL`, e nenhuma morta se liga a uma árvore viva.
  - Nenhuma linha mapeada da planilha se perde no clean, e divergências ou medidas inválidas saem sinalizadas.
  - Coordenadas aparecem em `occurrence.coordinates` (WGS84) apenas nas fontes e registros que têm ponto.
  - Rodar o pipeline duas vezes seguidas mantém as contagens idênticas nas tabelas de fatos e nas pontes de lineage.

## Referências

- Issue/PR relacionado: #26 (staging do Inventário) e #27 (clean do Inventário).
- Documentação e ADRs afetados: `docs/der/JabotUR_DER.md`, `docs/panorama_tecnico_jabotur.md`, `docs/processos_de_etl.md`, `docs/data_dictionary.md`, ADR-0001, ADR-0007 e ADR-0011.

---
_Ao aprovar, mover status para "Aprovado"_
