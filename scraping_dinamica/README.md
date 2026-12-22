# Raspagem ROWEB — Dinâmica dos Registros de Ocorrência

Coleta automatizada, via navegador controlado por [Playwright](https://playwright.dev/python/), dos campos de texto livre (principalmente a **Dinâmica** do fato) dos Registros de Ocorrência (ROs) do sistema **ROWEB** da Polícia Civil do RJ (<https://roweb.pcivil.rj.gov.br/>).

O ROWEB não tem API pública. Ao contrário do ISP-GEO (que tem API REST e alimenta os microdados no BigQuery), é preciso logar, navegar nas telas e abrir o detalhe de cada procedimento como um usuário humano faria.

> **Status:** login, navegação, filtro por data, listagem, paginação, extração do detalhe, filtro via BigQuery e coleta retomável por período estão implementados. O próprio notebook registra que a paginação em consultas grandes (300+ páginas) e alguns pontos de instabilidade do site foram os trechos mais delicados. Valide com 2–3 dias antes de rodar períodos longos.

---

## Sumário

0. [Demanda encaminhada à Engenharia](#demanda-encaminhada-à-engenharia)
1. [O que o projeto faz](#1-o-que-o-projeto-faz)
2. [Estrutura de arquivos](#2-estrutura-de-arquivos)
3. [Pré-requisitos e instalação](#3-pré-requisitos-e-instalação)
4. [Configuração](#4-configuração)
5. [Como executar](#5-como-executar)
6. [Fluxo da coleta, passo a passo](#6-fluxo-da-coleta-passo-a-passo)
7. [Referência do notebook](#7-referência-do-notebook)
8. [Formato dos arquivos de saída](#8-formato-dos-arquivos-de-saída)
9. [Retomada e tolerância a falhas](#9-retomada-e-tolerância-a-falhas)
10. [Acompanhando a coleta: `espiar_dinamica.py`](#10-acompanhando-a-coleta-espiar_dinamicapy)
11. [Decisões técnicas e armadilhas do ROWEB](#11-decisões-técnicas-e-armadilhas-do-roweb)
12. [Solução de problemas](#12-solução-de-problemas)
13. [Segurança e dados pessoais](#13-segurança-e-dados-pessoais)
14. [Limitações conhecidas](#14-limitações-conhecidas)

---

## Demanda encaminhada à Engenharia

### Objetivo

Coletar do ROWEB, para cada Registro de Ocorrência (RO), os campos:

- **Dinâmica**
- **Qualificados**
- **Objetos**

Hoje o notebook já coleta esses três campos (mais *Ocorrências*), mas só para os ROs dos 14 tipos de roubo e furto listados em `TIPOS_DESEJADOS`. A demanda é definir o **escopo** da coleta e industrializá-la. Há três alternativas (planos), que diferem no universo de ROs e na forma de descobrir quais ROs buscar.

### Plano A — Coletar toda a base de dinâmica disponível no ROWEB

Varrer o ROWEB por completo, dia a dia, e coletar os três campos de **todos** os procedimentos listados, sem filtrar por tipo de delito nem por cruzamento com outra base.

- **Fonte da lista de ROs:** o próprio ROWEB (tela *Procedimento → Procedimento*, filtrando por data de registro).
- **Cobertura:** máxima. Inclui ROs que não estejam no Datalake.
- **Custo:** o maior dos três. Cada detalhe leva ~50 s, e o ROWEB só aceita uma sessão por usuário (não há paralelização com um único login). Como referência, 15/03 a 15/05/2026 tem ~118.000 procedimentos, ou seja, na ordem de **~68 dias de coleta contínua** só para esses dois meses (estimativa: 118.000 × 50 s).
- **Mudança no código:** remover o filtro `ros_de_interesse` em `coletar_dia` (passar `None`); não depende do BigQuery.

### Plano B — Coletar a dinâmica de todos os ROs do Datalake

Usar o Datalake (BigQuery, microdados do ISP-GEO) como **lista-mestra**: verificar todos os ROs existentes lá e buscar cada um no ROWEB.

- **Fonte da lista de ROs:** Datalake (`microdados_crimes.microdados_crimes`, coluna `id_ro`).
- **Cobertura:** todos os ROs presentes no Datalake, de qualquer tipo de delito.
- **Custo:** menor que o Plano A, pois só abre o detalhe dos ROs que existem no Datalake. Segue a mesma lógica já implementada (o filtro por BigQuery reduziu 118.000 para 19.134 procedimentos com os 14 tipos), porém **sem** o filtro de `tipo_delito`.
- **Mudança no código:** em `carregar_ros_de_interesse`, retirar o filtro `tipo_delito IN UNNEST(@tipos)`. A normalização do número do RO (`_chave_ro`, que remove o sufixo `-01`) continua necessária para o cruzamento.
- **Ponto de atenção:** hoje a coleta ainda percorre a lista do ROWEB para achar cada RO. Se for preciso conferir "quais ROs do Datalake **não** foram encontrados no ROWEB", é necessário um relatório de reconciliação (Datalake × coletados), que ainda não existe.

### Plano C — Coletar a dinâmica apenas dos ROs de um arquivo (Google Sheets ou XLS), com retroalimentação

Coletar somente os ROs listados em um arquivo de controle (Google Sheets ou `.xls/.xlsx`) e **gravar o resultado de volta no próprio arquivo**.

- **Fonte da lista de ROs:** o arquivo, mantido pela área demandante.
- **Cobertura:** apenas o que for solicitado. É a opção de menor custo e a mais controlável.
- **Retroalimentação:** as colunas `dinamica`, `qualificados` e `objetos` (e `erro_coleta`) são preenchidas no arquivo à medida que a coleta avança. ROs já preenchidos são pulados; ROs com erro voltam para a fila, o mesmo princípio de retomada já usado nos CSVs diários.
- **Mudança no código:** substituir `carregar_ros_de_interesse` por uma leitura do arquivo e trocar a escrita em CSV diário por atualização do arquivo. Se for Google Sheets, é preciso definir a credencial de acesso (o repositório já usa Google Drive em `furtos_cetrio`).
- **Ponto de atenção:** o ROWEB é consultado por **data de registro**, não por número de RO. Para achar um RO específico é preciso saber (ou inferir) a data dele; sugere-se que o arquivo traga a coluna de data de registro.

### Comparativo

| | Plano A | Plano B | Plano C |
|---|---|---|---|
| Universo de ROs | Tudo o que existe no ROWEB | Tudo o que existe no Datalake | Só o que está no arquivo |
| Lista de ROs vem de | ROWEB | Datalake (BigQuery) | Google Sheets / XLS |
| Depende do BigQuery | Não | Sim | Não |
| Depende de arquivo externo | Não | Não | Sim |
| Volume e tempo | Maior | Intermediário | Menor |
| Código a alterar | Remover o filtro | Remover o filtro por tipo | Nova entrada e saída (arquivo) |
| Retroalimenta o arquivo | Não (gera CSVs diários) | Não (gera CSVs diários) | Sim |

### Pontos a decidir pela Engenharia

1. Qual plano (ou combinação) será adotado? Os planos não são excludentes: o C pode servir para demandas pontuais enquanto o A ou o B roda como carga histórica.
2. Período a cobrir (ex.: desde 2020 até hoje) e frequência de atualização (carga única ou incremental diária).
3. Onde roda a coleta. Hoje é um notebook em máquina local com navegador; uma execução recorrente pede um ambiente dedicado, com a regra de **uma sessão por usuário** no ROWEB.
4. Destino dos dados: CSVs locais (como hoje), tabela no Datalake ou o arquivo do Plano C.
5. Tratamento de **dados pessoais**: os campos coletados trazem nomes, CPFs e endereços (ver [seção 13](#13-segurança-e-dados-pessoais)). É preciso definir armazenamento, acesso e eventual anonimização.

---

## 1. O que o projeto faz

Para cada dia do período escolhido:

1. Faz login no ROWEB (usuário + teclado numérico virtual).
2. Consulta **Procedimento → Procedimento** filtrando por *Data Inicial/Final de Registro*.
3. Abre a lista de resultados (nova janela) e pagina por ela inteira.
4. Descarta, **ainda na lista**, os ROs que não interessam, comparando o número do RO com um conjunto obtido do **BigQuery** (microdados do ISP-GEO) filtrado pelos tipos de delito desejados.
5. Para os ROs que interessam, abre a janela de detalhe e lê **Ocorrências, Dinâmica, Qualificados e Objetos**.
6. Grava cada RO no CSV do dia **assim que é coletado**, e marca o dia como concluído (`.done`) quando a lista inteira foi percorrida.

O resultado é um CSV por dia com o texto narrativo (dinâmica) de roubos e furtos, pronto para ser cruzado com os microdados do ISP-GEO pelo número do RO.

### Tipos de delito coletados

Definidos em `TIPOS_DESEJADOS` (vocabulário do ISP-GEO, comparado sem acento e em minúsculas):

| Roubos | Furtos |
|---|---|
| Roubo a estabelecimento comercial | Furto de veículos |
| Roubo de veículo | Furto de telefone celular |
| Roubo de carga | Furto a transeunte |
| Roubo a transeunte | Furto em coletivo |
| Roubo em coletivo | Furto a turista |
| Roubo de aparelho celular | Furto de bicicleta |
| Roubo a turista | |
| Roubo de bicicleta | |

**Ganho do filtro:** de ~118.000 procedimentos (15/03 a 15/05/2026) para **19.134** ROs de interesse. Abrir o detalhe custa ~50 s por procedimento e é praticamente todo o custo da coleta, então esse filtro é o que torna o projeto viável.

---

## 2. Estrutura de arquivos

```
scraping_dinamica/
├── README.md
├── .env.example                 # modelo das credenciais (copiar para .env)
├── scrap_dinamica.ipynb         # notebook principal: toda a lógica de coleta
├── espiar_dinamica.py           # script auxiliar para acompanhar a coleta em andamento
├── scrap_output_dynamic/        # saída principal (OUTPUT_DIR do notebook)
│   ├── scrap_dinamica_<dia>_a_<dia>.csv        # um CSV por dia
│   ├── scrap_dinamica_<dia>_a_<dia>.csv.done   # marcador de dia concluído
│   ├── ros_interesse_<ini>_a_<fim>.txt         # cache dos ROs de interesse (BigQuery)
│   └── roweb_pos_login.png                     # screenshot pós-login (diagnóstico)
└── scrap_output_data_crimes/    # saída de uma versão anterior/alternativa (ver nota)
```

Na raiz do repositório (`pipelines/`) há outros projetos independentes (`furtos_cetrio/`, `ispgeo_compstat/`) e um `.gitignore` compartilhado que já ignora `.env`, chaves de service account (`rj-ssm-dev-*.json`, `credentials*.json`, `service_account*.json`), `.venv/`, `__pycache__/` e `.ipynb_checkpoints/`.

> **Nota sobre `scrap_output_data_crimes/`:** contém um CSV com colunas `ro;dinamica;objetos;erro_coleta` e um screenshot. É um layout diferente do atual (`numero_procedimento;data_registro;ocorrencias;dinamica;qualificados;objetos;erro_coleta`) e não é gerado pelo notebook atual (que escreve em `scrap_output_dynamic/`).

---

## 3. Pré-requisitos e instalação

- **Python 3.10+** (o código usa `X | None` e `dict[str, ...]` em anotações de tipo).
- **Jupyter** (Notebook, Lab ou o suporte a notebooks do VS Code).
- Acesso válido ao ROWEB (usuário e senha numérica).
- Para o filtro por BigQuery: uma **service account** com permissão de consulta no projeto `rj-ssm-dev`.

Não há `requirements.txt` neste diretório. Pelos imports do notebook, as dependências são:

```bash
python -m venv .venv
.venv\Scripts\activate            # Windows
pip install playwright pandas python-dotenv google-cloud-bigquery google-auth db-dtypes ipykernel
playwright install chromium       # baixa o navegador usado pelo Playwright
```

`db-dtypes` é necessário para o `to_dataframe()` do BigQuery. O notebook desabilita a BigQuery Storage API de propósito (ver [seção 11](#11-decisões-técnicas-e-armadilhas-do-roweb)), então `google-cloud-bigquery-storage` não é exigido.

---

## 4. Configuração

### 4.1 Credenciais do ROWEB

```bash
copy .env.example .env
```

Edite `.env`:

```env
ROWEB_USER=seu_usuario
ROWEB_PASS=sua_senha
# ISPGEO_USER / ISPGEO_PASS existem no modelo por compartilhamento com outros projetos
# do repositório; este notebook usa apenas ROWEB_USER e ROWEB_PASS.
```

A senha deve conter apenas dígitos (o teclado virtual do ROWEB é numérico). O `.env` está no `.gitignore` — **nunca o versione**.

### 4.2 Credencial do BigQuery

O notebook espera o arquivo JSON da service account no diretório de trabalho com o nome definido em `BQ_CREDENCIAL` (`rj-ssm-dev-15e415551892.json`). Ele também é ignorado pelo `.gitignore` (padrão `rj-ssm-dev-*.json`). Parâmetros relevantes na célula de filtro:

| Constante | Valor | Significado |
|---|---|---|
| `BQ_PROJECT` | `rj-ssm-dev` | Projeto do BigQuery |
| `BQ_TABELA` | `microdados_crimes.microdados_crimes` | Tabela com `id_ro`, `data_registro`, `tipo_delito` |
| `BQ_CREDENCIAL` | `rj-ssm-dev-15e415551892.json` | Arquivo da service account |
| `TIPOS_DESEJADOS` | lista de 14 tipos | Tipos de delito a coletar |

### 4.3 Parâmetros de execução (no notebook)

| Constante | Padrão | Função |
|---|---|---|
| `HEADLESS` | `True` | `False` abre o navegador visível, útil para depurar |
| `DATA_INICIO_REGISTRO` / `DATA_FIM_REGISTRO` | `01/01/2026` | Período usado nas células de teste (`DD/MM/AAAA`) |
| `TESTE_INICIO` / `TESTE_FIM` | `01/01/2026` / `02/01/2026` | Período passado a `coletar_periodo` |
| `OUTPUT_DIR` | `scrap_output_dynamic` | Pasta de saída |
| `OUTPUT_PREFIX` | `scrap_dinamica` | Prefixo dos CSVs |
| `TIMEOUT_POSTBACK_MS` | `90000` | Timeout para cliques que disparam postback |
| `TENTATIVAS_DETALHE` | `3` | Tentativas para abrir o detalhe de um RO |
| `TIMEOUT_DETALHE_POR_TENTATIVA_MS` | `20000` | Timeout por tentativa de abrir o detalhe |
| `TENTATIVAS_BUSCA` | `3` | Tentativas para abrir a busca de um dia |
| `MAX_DIAS_SEGUIDOS_COM_ERRO` | `3` | Interrompe o período após N dias seguidos com erro |

---

## 5. Como executar

1. Abra `scrap_dinamica.ipynb` com o diretório de trabalho em `scraping_dinamica/` (para o `.env`, a credencial e as pastas de saída serem encontrados).
2. Execute as células em ordem até **“Testar login”**. O navegador fica aberto e logado nas variáveis globais `playwright_ctx`, `browser`, `context`, `page`.
3. Execute as células de definição (navegação, extração, filtro BigQuery, `coletar_dia`, `coletar_periodo`).
4. Ajuste `TESTE_INICIO` / `TESTE_FIM` e execute a célula **“Testar `coletar_periodo`”**:
   ```python
   TESTE_INICIO = "01/01/2026"
   TESTE_FIM = "02/01/2026"
   resultados_periodo = run(lambda: coletar_periodo(page, TESTE_INICIO, TESTE_FIM))
   ```
   Para um período grande, apenas troque as datas (ex.: `"01/01/2020"` a `"31/12/2026"`).
5. Se interromper (ou o site travar), **basta rodar a célula de novo**: a coleta retoma de onde parou (ver [seção 9](#9-retomada-e-tolerância-a-falhas)). Se a sessão caiu, rode antes a célula “Testar login”.
6. **Ao terminar, execute a célula “Encerrar navegador”.** Ela libera a sessão no servidor — sem isso o próximo login pode receber “Acesso Negado” (ver [seção 11](#11-decisões-técnicas-e-armadilhas-do-roweb)).

> **Toda chamada que toque objetos do Playwright precisa passar por `run(...)`**, inclusive explorações ad hoc: `run(lambda: page.content())`. Chamar direto de outra célula falha, pois o Playwright só aceita chamadas da thread onde foi criado.

As células “Testar só a paginação” (`testar_paginacao_lista`) e “Rodar a coleta e salvar em CSV” (`coletar_tudo` com `limite_registros=3`) são utilitários de teste/depuração; o caminho de produção é `coletar_periodo`.

---

## 6. Fluxo da coleta, passo a passo

```
coletar_periodo(page, ini, fim)
 ├─ carregar_ros_de_interesse(ini, fim)      # 1 consulta ao BigQuery p/ o período inteiro (com cache em disco)
 └─ para cada dia:
     └─ coletar_dia(page, dia, ros_de_interesse)
         ├─ pula se existe .done
         ├─ _ja_coletados_no_csv()            # retomada: lê o CSV parcial, remove linhas com erro
         ├─ abrir_busca(dia, dia)
         │    ├─ navegar_procedimento()       # menu Procedimento → Procedimento
         │    ├─ preencher_data_registro()    # campos com máscara
         │    ├─ consultar_base()             # captura o alert() "Foram encontrados N registros"
         │    └─ abrir_lista_resultado()      # popup List_proc.aspx
         └─ loop de páginas da lista
              ├─ extrair_linhas_pagina_atual()    # tabela #DBG_resultado
              ├─ descarta RO fora do conjunto do BigQuery
              ├─ pula RO já coletado
              ├─ abre detalhe (popup det_proc) com retentativas
              ├─ extrair_detalhe_procedimento()
              ├─ grava a linha no CSV + flush
              └─ ir_para_proxima_pagina()
```

### Login com teclado numérico virtual

O campo de senha é `readonly` e só aceita cliques num teclado virtual cujos botões agrupam dígitos (`0-6`, `4-7`, `2-3`, `1-8`, `5-9`) e **mudam de posição a cada carregamento** (proteção contra keyloggers). Por isso:

- os botões são localizados pelo **texto**, nunca por posição/coordenada;
- o teclado é **re-mapeado a cada dígito** clicado, protegendo contra reembaralhamento a cada clique;
- `PADRAO_BOTAO_DIGITO` só aceita botões de dígitos (as teclas de letras ficam de fora).

Após clicar em *Entrar*, o texto de todos os frames é inspecionado; se aparecer “Acesso Negado”, é levantado um erro claro (e não um timeout confuso 90 s depois).

### Estrutura de telas do ROWEB (descobertas via DevTools)

- O app inteiro roda dentro de `<iframe name="central">`; só o `src` muda por tela. Tudo (login, menu, formulário) passa por `_frame_central(page)`.
- “Listar Resultado” (`List_proc.aspx`) e o detalhe (`det_proc`) abrem como **janelas novas**, tratadas direto via `context.pages`.
- A tabela de resultados é o GridView `#DBG_resultado`; a paginação é numérica (`1 2 3 … 10 ...`) com o link `...` para avançar o bloco.
- No detalhe, tudo é lido por **id**:

| Campo | Elemento | Tipo |
|---|---|---|
| Ocorrências | `LBX_ocorrencia` | `<select size=4>` (várias `<option>`) |
| Dinâmica | `TXT_dinamica` | `<textarea readonly>` |
| Qualificados | `LBX_qualificado` | `<select>` |
| Objetos | `LBX_obj` | `<select>` (geralmente várias `<option>`) |
| Despachos/Justificativas | `TXT_despacho` | `<textarea>` — **não coletado** |
| Unidade Policial / Última Atualização | `LBL_dp` / `LBL_atual` | label — **não coletados** |

Os campos não coletados têm os ids documentados no código para reativação (`IDS_LABEL_DETALHE`).

---

## 7. Referência do notebook

| Função | Papel |
|---|---|
| `run(fn)` | Executa `fn` na thread dedicada do Playwright |
| `_frame_central(page)` | Locator do iframe `central` |
| `login_roweb`, `preencher_usuario`, `digitar_senha_teclado`, `mapear_teclado_numerico` | Login com teclado virtual |
| `_texto_pagina_login` | Junta o texto de todos os frames (detecta “Acesso Negado”) |
| `navegar_procedimento` | Menu → Procedimento → Procedimento (idempotente) |
| `preencher_data_registro` | Preenche as duas datas (Ctrl+A e digita, por causa da máscara) |
| `consultar_base` | Clica em *Consultar Base*, lê e aceita o `alert()`, devolve o total de registros |
| `abrir_lista_resultado` | Abre o popup da lista, fechando popups órfãos antes |
| `abrir_busca` | Junta os 4 passos acima, com até 3 tentativas |
| `_abrir_ou_reaproveitar_popup`, `_abrir_com_retentativas`, `_fechar_popups_orfaos` | Abertura robusta de janelas instáveis |
| `ler_info_paginacao` | Lê “Número de Registros / Total de Páginas / Página Atual” |
| `ir_para_proxima_pagina` | Clica no número da próxima página ou em `...` |
| `extrair_linhas_pagina_atual` | Lê as linhas válidas de `#DBG_resultado` |
| `extrair_detalhe_procedimento` | Lê os campos do detalhe por id |
| `carregar_ros_de_interesse` | Consulta o BigQuery (com cache em `ros_interesse_*.txt`) |
| `_chave_ro` | Normaliza o número do RO (remove sufixo `-01`) |
| `_normalizar_tipo` | Remove acento e coloca em minúsculas |
| `coletar_dia` | Coleta um dia, retomável em dois níveis |
| `coletar_periodo` | Itera os dias, tolerante a falhas |
| `coletar_tudo` | Coleta sem retomada (testes) |
| `verificar_integridade` | Compara total do servidor × coletado |
| `encerrar_sessao` | Visita `encerra.aspx` para liberar a sessão |

---

## 8. Formato dos arquivos de saída

### CSV diário — `scrap_dinamica_<AAAA-MM-DD>_a_<AAAA-MM-DD>.csv`

- Separador `;`, codificação `utf-8-sig` (BOM) — abre corretamente no Excel em português.
- Cabeçalho fixo (`COLUNAS_FINAIS`):

| Coluna | Descrição |
|---|---|
| `numero_procedimento` | Número do RO, ex.: `001-01450/2026` (pode ter sufixo, ex.: `-01`) |
| `data_registro` | Data do registro conforme a lista do ROWEB |
| `ocorrencias` | Opções do listbox, separadas por quebra de linha |
| `dinamica` | Texto narrativo do fato |
| `qualificados` | Envolvidos qualificados (listbox) |
| `objetos` | Objetos (listbox) |
| `erro_coleta` | Vazio se OK; caso contrário, o motivo da falha |

### Marcador `.done`

Arquivo vazio `<csv>.done`. Significa que **a lista inteira do dia foi percorrida** (`len(vistos) == total_no_servidor`) — *não* que todos os ROs do dia foram baixados, já que o filtro descarta a maioria de propósito.

### Cache `ros_interesse_<ini>_a_<fim>.txt`

Um RO por linha (já normalizado por `_chave_ro`). Evita reconsultar o BigQuery nas retomadas. **Se mudar `TIPOS_DESEJADOS`, apague o cache**, senão o conjunto antigo continua sendo usado.

### Outros

- `roweb_pos_login.png`: screenshot logo após o login, para diagnosticar “Acesso Negado” mesmo em modo headless.
- `<csv>.bak-AAAAMMDD_HHMMSS`: backup criado automaticamente antes de remover linhas com erro (ver seção seguinte).

---

## 9. Retomada e tolerância a falhas

O ROWEB é um sistema legado cujo tempo de resposta oscila de poucos segundos a mais de 3 minutos, às vezes abrindo janelas em branco ou não abrindo nada. O notebook foi desenhado em torno disso:

**Retomada em dois níveis**

1. **Dia:** dia com `.done` é pulado inteiro (`forcar=True` ignora o marcador e recoleta do zero).
2. **Registro:** cada RO é gravado e `flush`ado imediatamente. Ao retomar, `_ja_coletados_no_csv` lê o CSV parcial e pula os ROs já coletados.

**Linhas com erro voltam para a fila:** ROs com `erro_coleta` preenchido são removidos do CSV na retomada para serem coletados de novo. A reescrita é segura: backup datado do arquivo, escrita em `.tmp` e troca atômica via `os.replace`. Se o cabeçalho do CSV for de um formato antigo, o arquivo não é tocado.

**Retentativas em camadas**

| Operação | Tentativas | Timeout |
|---|---|---|
| Abrir a busca do dia (`abrir_busca`) | 3 | 90 s por postback |
| Abrir popup da lista | 3 | 90 s |
| Abrir detalhe de um RO | 3 | 20 s |

Um detalhe que falha vira `erro_coleta` naquele RO e a coleta segue. Uma exceção em um dia não derruba o período: o dia é registrado como incompleto e o próximo é tentado. Após **3 dias seguidos com erro** (`MAX_DIAS_SEGUIDOS_COM_ERRO`) o período é interrompido, pois quase sempre significa sessão caída — refaça o login e rode de novo.

**Detecção de lista incompleta:** se a paginação pular páginas, `len(vistos)` fica abaixo do total do servidor e o dia **não** recebe `.done`, sendo reprocessado na próxima execução.

---

## 10. Acompanhando a coleta: `espiar_dinamica.py`

Lê o andamento **sem interferir**: copia cada CSV para a pasta temporária antes de ler (o Excel travaria o arquivo, e um salvamento acidental apagaria linhas gravadas depois da abertura).

```bash
python espiar_dinamica.py              # resumo de todos os dias
python espiar_dinamica.py 2026-03-15   # detalhe de um dia (3 últimas linhas)
```

Saída do resumo:

```
arquivo                                              linhas  erros  done
scrap_dinamica_2026-03-15_a_2026-03-15.csv                5      0  sim
TOTAL                                                     5
```

Executar a partir de `scraping_dinamica/` (a pasta `scrap_output_dynamic` é relativa).

---

## 11. Decisões técnicas e armadilhas do ROWEB

- **Thread dedicada para o Playwright (Jupyter + Windows).** O kernel do Jupyter mantém um loop `asyncio` ativo, e a Sync API do Playwright se recusa a rodar nele. Além disso, no Windows a policy padrão (`WindowsSelectorEventLoopPolicy`) não suporta subprocessos (`NotImplementedError`), necessários para lançar o Chromium. A solução é um `ThreadPoolExecutor(max_workers=1)` cujo inicializador troca a policy para `WindowsProactorEventLoopPolicy`; tudo passa por `run(...)`.
- **Uma sessão por usuário.** O ROWEB só permite uma sessão ativa. `browser.close()` não dispara o `onunload` que o site usa para deslogar, então a sessão fica presa e o próximo login (inclusive manual) recebe “Acesso Negado. Existe outra conexão aberta”. Por isso sempre se visita `encerra.aspx` antes de fechar. Se uma sessão ficar presa, é preciso esperar ela expirar no servidor.
- **`<select>` vs `<textarea>`.** Ocorrências, Qualificados e Objetos são listboxes, não textareas. Um bug antigo usava `following::textarea[1]` a partir do rótulo, pulando o `<select>` e duplicando valores entre campos. Hoje tudo é lido por id.
- **Campos de data com máscara.** `Home`+`Delete` não limpava corretamente; o que funciona é `Control+A` seguido de digitação sequencial dos dígitos.
- **`alert()` nativo.** *Consultar Base* dispara “Foram encontrados N registros”. É capturado com `page.expect_event("dialog")` (listener registrado *antes* do clique, evitando corrida com `networkidle`), e o total é extraído por regex.
- **Popups órfãos.** Uma `List_proc.aspx` esquecida de uma busca anterior já fez a coleta pular da página 21 para a 1, misturando duas buscas. Por isso `_fechar_popups_orfaos` roda antes de abrir a lista.
- **Polling em `context.pages`** em vez de `expect_page()`, mais robusto com o comportamento intermitente do site.
- **Normalização do número do RO.** O ROWEB às vezes acrescenta um sufixo de sequência (`012-03225/2026-01`) que o ISP-GEO não usa (`012-03225/2026`). `_chave_ro` remove o sufixo para o cruzamento; sem isso, numa amostra de 15/03 eram reconhecidos 38 ROs em vez de 52.
- **Comparação de tipos sem acento.** O BigQuery grava “Roubo de veículo” com acento. Comparar literalmente perderia esse tipo e “Furto de veículos” (mais de 2.000 ROs só em março/2026). A normalização (`NFD` + remoção de marcas `\p{Mn}` + minúsculas) é aplicada nos dois lados.
- **Consulta ao BigQuery pelo período inteiro**, não dia a dia: o filtro não depende de a data de registro do ROWEB coincidir exatamente com a do ISP-GEO.
- **`create_bqstorage_client=False`.** A service account não tem `bigquery.readsessions.create`, e `to_dataframe` usaria a Storage API sozinho quando o pacote está instalado.
- **`slow_mo=0`.** O atraso artificial por ação (150 ms) só servia para acompanhar testes visualmente; em milhares de ações viraria horas perdidas. O gargalo é o servidor.
- **CSV com `;` e `utf-8-sig`.** O Excel em português espera ponto e vírgula; com vírgula, as quebras de linha internas de `dinamica` desalinhavam as linhas da planilha.

---

## 12. Solução de problemas

| Sintoma | Causa provável | O que fazer |
|---|---|---|
| `KeyError: 'ROWEB_USER'` | `.env` ausente ou kernel iniciado em outra pasta | Criar `.env` e abrir o notebook em `scraping_dinamica/` |
| `RuntimeError: Login recusado pelo ROWEB: 'Acesso Negado'` | Sessão anterior presa no servidor | Conferir `roweb_pos_login.png`; aguardar a sessão expirar; evitar fechar o kernel sem rodar “Encerrar navegador” |
| `Please use the Async API instead` | Chamada ao Playwright fora de `run(...)` | Envolver em `run(lambda: ...)` |
| `NotImplementedError` em `_make_subprocess_transport` | Policy de event loop incorreta | Garantir que a célula da thread dedicada foi executada |
| `Digito 'X' ... nao encontrado no teclado` | Seletor do teclado mudou ou senha com caracteres não numéricos | Rodar com `HEADLESS=False` e inspecionar `#teclas` |
| `Nenhuma janela nova ... (filtro 'List_proc')` | Instabilidade do site | Rodar de novo; a retomada preserva o que já foi coletado |
| Dia sem `.done` e “INCOMPLETO” | Paginação travou ou exceção no dia | Rodar a célula de novo |
| “3 dias seguidos com erro — interrompendo” | Sessão caiu | Refazer o login e rodar de novo |
| Linhas com `erro_coleta` no CSV | Detalhe não abriu / contexto destruído | Rodar de novo: elas são recoletadas automaticamente |
| `BQ_CREDENCIAL` não encontrado | JSON da service account ausente | Colocar o arquivo na pasta ou ajustar a constante |
| Filtro ignora mudança em `TIPOS_DESEJADOS` | Cache `ros_interesse_*.txt` antigo | Apagar o cache do período |
| CSV não abre/atualiza no Excel | Arquivo travado pelo Excel | Usar `espiar_dinamica.py` em vez de abrir o CSV original |

---

## 13. Segurança e dados pessoais

- **Os CSVs contêm dados pessoais sensíveis.** O campo `dinamica` traz nomes, CPFs, endereços e relatos de vítimas (ex.: nas amostras versionadas). Trate a pasta de saída como dado restrito: não compartilhe, não publique e avalie anonimização antes de qualquer uso analítico fora do ambiente autorizado.
- Os arquivos de saída hoje **não estão no `.gitignore`** e há CSVs de exemplo rastreados pelo git (`scrap_output_dynamic/*.csv`, `scrap_output_data_crimes/*.csv`). Recomenda-se adicionar `scrap_output_*/` ao `.gitignore` e removê-los do histórico/índice se o repositório for compartilhado ou remoto.
- Nunca versione `.env` nem o JSON da service account (já cobertos pelo `.gitignore`).
- Use o acesso ao ROWEB somente conforme as normas e autorizações da instituição; a automação mantém uma única sessão e respeita o limite de uma conexão por usuário.

---

## 14. Limitações conhecidas

- A coleta é **sequencial e lenta** (~50 s por RO de interesse); o ROWEB só permite uma sessão por usuário, então não há como paralelizar com o mesmo login.
- Dependência de **seletores e ids do ROWEB** (`#DBG_resultado`, `LBX_*`, `TXT_dinamica`, `iframe[name='central']`); mudanças no site quebram a extração.
- A paginação por `...` foi a parte menos testada em consultas muito grandes; o critério `len(vistos) == total_no_servidor` serve como rede de segurança.
- O filtro depende do BigQuery estar atualizado para o período; ROs ausentes dos microdados não serão coletados.
- Só são coletados Ocorrências, Dinâmica, Qualificados e Objetos. Despachos/Justificativas, Unidade Policial e Última Atualização estão mapeados mas desativados.
- Não há `requirements.txt` neste diretório nem script de linha de comando: a execução é via notebook.
