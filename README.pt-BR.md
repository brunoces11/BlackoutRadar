# BTC Graph - Histórico de Preços e Vencimentos Deribit

[English](README.md) | [Português](README.pt-BR.md)

---

Este repositório contém a automação em Python para coleta de dados de mercado do Bitcoin via APIs públicas (sem necessidade de chaves de autenticação ou cadastro).

## Gráfico local BTC

A interface React consulta o histórico público de BTC-PERPETUAL da Deribit e recebe atualizações de candles por WebSocket, em intervalos de 15 minutos a uma semana. O indicador no rodapé mostra o estado da conexão e o horário da última atualização recebida. Após desconexão, o histórico recente é consultado novamente antes da retomada; se indisponível, o gráfico pode mostrar o histórico local com aviso de desconexão. Os CSVs não são alterados automaticamente. O Streamlit continua independente.

O histórico local alternativo em 1H e seus derivados depende de `btc_ohlc_deribit_1h.csv` na raiz do projeto.

No PowerShell, com Node.js instalado, prepare o ambiente virtual e as dependências a partir da raiz do projeto:

```powershell
python -m venv .venv; .\.venv\Scripts\python.exe -m pip install -r requirements.txt; npm --prefix frontend install
```
**O que este código faz exatamente?**
1. Prepara o ambiente Python e instala as dependências da API, do Streamlit e da interface gráfica.

Depois, inicie a interface:

```powershell
.\iniciar_grafico.ps1
```
**O que este código faz exatamente?**
1. Inicia a API e o front-end localmente e informa o endereço do gráfico; mantenha o terminal aberto.

O endereço esperado é `http://127.0.0.1:5173/`. Se as portas 8765 ou 5173 estiverem ocupadas, o iniciador informa o conflito sem encerrar outros processos.

## Simulador de PUTs e projeção complementar

O simulador local usa Python, Streamlit e pandas, conforme `requirements.txt`. A combinação Python 3.14.7, Streamlit 1.68.0 e pandas 3.1.2 foi usada nos testes. Instale as dependências e inicie a interface a partir da raiz do projeto:

```powershell
python -m pip install -r requirements.txt
```
**O que este código faz exatamente?**
1. Instala as dependências da interface no ambiente Python selecionado.

```powershell
python -m streamlit run app.py
```
**O que este código faz exatamente?**
1. Inicia a interface local do simulador no navegador.

Preencha os parâmetros manualmente ou atualize o cadastro em memória, consulte o resumo agregado e, quando necessário, os metadados e o livro de uma PUT. A seleção exige cadastro verificado de até 24 horas e contrato ativo e não vencido. A profundidade só é utilizável quando os dados são recentes e metadados e livro indicam estado `open`. A ação **Aplicar dados observados** copia os campos disponíveis de índice, IV e tamanho; para contratos de 1 BTC também preenche mínimo e incremento a partir de `min_trade_amount`, conforme a [documentação da Deribit](https://docs.deribit.com/api-reference/market-data/public-get_instrument). O motor aceita somente contratos de 1 BTC. Informe o forward separadamente: o underlying informado pela API precisa ter sua convenção confirmada. A observação tem horário de origem e coleta e deixa de ser utilizável após cinco minutos. É possível gravar a observação atual em `opcoes_btc_snapshots.csv` pelo botão específico; isso forma histórico futuro e não recupera histórico antigo. Um escritor por vez deve operar esse arquivo.

Na área de projeção, selecione a resolução e use **Atualizar dados da resolução selecionada** para atualizar somente o CSV Deribit diário ou horário correspondente. A ação consulta a rede e altera esse arquivo; valida as páginas antes da substituição atômica. A atualização invalida a calibração e avaliação em memória. Para calcular as faixas e métricas, use os botões separados de calibração e avaliação. A referência usa BTC-PERPETUAL, em resolução diária para 10 dias ou horária para 240 horas; candles abertos são excluídos. Ao enviar uma faixa ao simulador, informe a diferença hipotética entre índice e perpétuo. Dados defasados não podem ser transferidos.

O prêmio de entrada é informado manualmente em BTC ou USD por contrato ou estimado usando os asks e a profundidade observados; o livro não garante execução. O prêmio manual em USD é convertido em BTC pelo índice de entrada. O resultado futuro é teórico, não um bid. A IV é anual em percentual; o forward do cenário mantém a base contínua anualizada observada entre o forward e o índice, com ano de 365 dias. Os valores e retornos são mostrados em BTC e USD, com conversão pelo índice de cada instante. Informe as taxas de entrada e saída em BTC por contrato: quando ausentes, o resultado líquido é desconhecido. Impostos, câmbio e spread futuro não são modelados. No vencimento o preço informado é uma hipótese de liquidação, não o preço oficial observado.

O modelo foi testado matematicamente, mas o histórico público disponível de opções não fornece uma série completa de bid, ask, IV e forward; reproduzir um mark atual não comprova previsão do prêmio futuro. Resultados de cotações independentes podem diferir por horário e convenções. A projeção é uma referência histórica do perpétuo, sem previsão direcional ou probabilidades implícitas. A avaliação usa divisões temporais fixadas e retornos não sobrepostos na avaliação; dependência serial e extremos além da amostra continuam limitações.

Em uma consulta pública pontual em 06/12/2026 às 06:27:38 UTC, 12 PUTs próximas ao preço do forward apresentaram diferenças absolutas entre o mark e o cálculo teórico de 0,00000806 a 0,00008649 BTC por contrato, todas inferiores a meio tick de negociação (0,00025 BTC nessa amostra). O intervalo de preços calculado com IV variando em ±0,005 ponto percentual não incluiu o mark nesses casos; a causa específica das diferenças não foi comprovada. Meio tick é apenas uma referência prática para essa amostra: não implica que o mark seja arredondado ao tick nem estabelece uma tolerância universal. A [Deribit](https://support.deribit.com/hc/en-us/articles/31424939096093-Inverse-Options) descreve a fórmula, o cálculo do mark pelo sistema de risco e a dificuldade de mantê-lo exatamente igual ao preço teórico em todos os instantes.

Exemplo reproduzível de uma segunda consulta ao [ticker público](https://docs.deribit.com/api-reference/market-data/public-ticker): `BTC-25DEC26-44000-P`, em 06/12/2026 às 06:29:27,361 UTC, com vencimento em 25/12/2026 às 08:00 UTC, strike US$ 44.000, índice US$ 43.913,43, forward US$ 43.882,86 (`BTC-25DEC26`) e IV de 93,66% ao ano. Com ano de 365 dias, o prazo é 0,05222706237316083 ano e o desconto implícito índice/forward é 1,000696627339239. O mark informado foi 0,08670000 BTC por contrato; o motor calculou 0,08668329395933366 BTC, diferença de -0,00001670604066634 BTC. Um cálculo independente da fórmula de Black-Scholes publicada pela Deribit, em USD e convertido pelo índice para BTC, resultou em 0,08668329395933370 BTC; a diferença em relação ao motor foi inferior a 10⁻¹² BTC. O mark ficou dentro da tolerância prática de meio tick, 0,00025 BTC, aplicada apenas a esta comparação. O cálculo independente verifica a implementação da mesma fórmula; não é uma fonte independente de preços nem demonstra capacidade preditiva.

Em uma medição local de 06/12/2026, uma interação com um contrato no teste de interface AppTest levou 0,146 segundo, com Python 3.14 e Streamlit 1.68. É uma observação pontual, não uma garantia de latência em outros ambientes ou cenários.

Na avaliação local dos CSVs disponíveis em 06/12/2026, a referência diária teve 70 observações no teste final, erro absoluto médio central de US$ 4.577,84, cobertura de 95,71% e interval score médio de US$ 37.229,23. O experimento de contextos teve erro de US$ 4.711,84 e interval score de US$ 38.830,05, não atingindo o critério de adoção; permanece experimental. Os valores dependem da cobertura dos arquivos e não garantem desempenho futuro.

## Volume, agressão e Open Interest

O coletor agora adiciona volume explícito em BTC e USD, RVOL de 20 sessões e, nas sessões de fluxo coletadas, volume por agressão compradora/vendedora, delta e CVD. Também mantém um histórico local de snapshots de Open Interest.

| Informação | Já existia? | Coleta/cálculo e utilidade para análise |
| :--- | :--- | :--- |
| Volume BTC e volume financeiro USD | Sim, mas com nomes ambíguos | `get_tradingview_chart_data`: ajuda a medir contração/expansão da atividade. `volume_btc` é o volume base; `volume_usd` é o financeiro. |
| RVOL de 20 sessões | Não | Volume BTC do candle fechado dividido pela média dos **20 candles anteriores fechados**, da mesma fonte. Permite comparar a atividade com sua própria referência recente. |
| Agressão compradora/vendedora, delta e CVD | Não | Negócios individuais via servidor `history.deribit.com`. Delta = compras agressoras menos vendas agressoras; CVD = soma dos deltas a partir da âncora informada. Ajuda a investigar pressão e divergências com preço. |
| Open Interest e variação entre observações | Não | `public/ticker`: posições em aberto em USD no BTC-PERPETUAL. É uma medida de estoque de posições, complementar ao fluxo negociado, e não indica direção sozinha. |

São **três fontes públicas da Deribit** (candles, negócios e ticker); RVOL, delta e CVD são métricas derivadas, não fontes independentes. Nenhuma delas, isoladamente, comprova antecipação ou confirma um rompimento. A capacidade preditiva precisa ser medida em backtest com regras e resultados fora da amostra.

### Arquivos e cobertura

- `btc_ohlc_deribit_puro.csv` e `btc_ohlc_10_anos.csv`: preservam as colunas originais e acrescentam `timestamp_ms`, início/fim do candle em UTC, `candle_closed`, `volume_btc`, `volume_usd`, `volume_usd_estimated`, `volume_sma20_btc`, `rvol20`, `buy_volume_usd`, `sell_volume_usd`, `delta_usd`, `cvd_usd`, `cvd_start_utc` e `flow_coverage_complete`.
- `btc_fluxo_deribit_diario.csv`: fluxo das sessões coletadas, incluindo volumes compradores/vendedores em BTC/USD, deltas, proporção compradora, número de negócios e CVD.
- `btc_fluxo_deribit_1h.csv`: as mesmas métricas em janelas de uma hora, para permitir examinar a evolução dentro das sessões diárias.
- `btc_open_interest_deribit.csv`: um snapshot por timestamp do ticker, variação absoluta/percentual e segundos desde a observação anterior.

**O fluxo padrão cobre as duas últimas sessões fechadas.** Não há backfill automático de milhões de negócios de todos os anos. Períodos históricos podem ser pedidos pelas opções abaixo; as sessões já coletadas são reutilizadas. O arquivo de uma hora contém as mesmas sessões históricas fechadas; ele não é uma assinatura em tempo real. OI é observado a cada execução, sem agendamento automático. O primeiro snapshot tem variação vazia, pois não há observação anterior. O coletor não preenche OI de 2018–2026 com o valor atual: os endpoints utilizados não fornecem essa série histórica.

### Unidades, horários e dados ausentes

- **Deribit diário: 08:00 até 08:00 UTC do dia seguinte.** O timestamp real é preservado. Bitfinex usa seus timestamps originais; ao migrar CSVs antigos, suas datas são interpretadas às 00:00 UTC, e as da Deribit às 08:00 UTC. Portanto, a série combinada muda de mercado (spot para perpétuo) e de janela diária. O RVOL reinicia na mudança de fonte e em lacunas.
- `cost_btc` é um **nome legado incorreto**: seus valores sempre vieram de `cost`, o volume financeiro USD da Deribit. A coluna é mantida para compatibilidade; use `volume_usd`. `volume` continua sendo BTC.
- Na Bitfinex, `volume_usd` permanece uma **estimativa** (`volume × close`), marcada por `volume_usd_estimated=true`; na Deribit é o valor informado pela API.
- O RVOL fica vazio nos primeiros 20 candles de cada trecho e em candles ainda abertos. Não mistura spot/perpétuo nem usa o próprio candle na média.
- Fluxo não coletado fica vazio e `flow_coverage_complete=false`, não zero. CVD reinicia depois de lacunas e informa sua âncora em `cvd_start_utc`. CVD diário e horário compartilham a âncora quando cobrem as mesmas sessões.
- A quantidade `amount` de um negócio de BTC-PERPETUAL já está em USD; `amount / price` produz BTC. Não se multiplica por `contract_size` novamente.

### Atualizar somente volume

```powershell
python coletar_dados.py --somente-volume
```
**O que este código faz exatamente?**
1. Lê os CSVs existentes, atualiza candles recentes e calcula volume/RVOL.
2. Coleta as duas últimas sessões fechadas de fluxo e registra o OI observado agora, sem atualizar os contratos de vencimento.

### Coletar um período histórico de fluxo

```powershell
python coletar_dados.py --somente-volume --inicio-fluxo 2018-08-15 --fim-fluxo 2018-08-16
```
**O que este código faz exatamente?**
1. Coleta as sessões com abertura às 08:00 UTC de 15 e 16 de agosto de 2018, incluindo a sessão final inteira.
2. Salva fluxo diário e horário e incorpora as métricas nos CSVs de preços; preserva as sessões já coletadas.

`--dias-fluxo N` altera a quantidade de sessões recentes (padrão: 2).
`--inicio-fluxo` sem `--fim-fluxo` coleta até a última sessão fechada disponível.
Datas fora do histórico disponível ou de candles ainda abertos são rejeitadas.

### Validação e publicação

Páginas com `has_more=true` são subdivididas em intervalos de tempo disjuntos, até obter respostas completas. Isso evita perder negócios com o mesmo milissegundo ou sequência fora de ordem. Duplicatas de `trade_id` são eliminadas; truncamento irredutível, erros da API e dados inválidos interrompem a coleta.
Antes de publicar, o volume USD agregado deve bater com o candle a US$ 0,01; para BTC, a tolerância é o maior entre 0,00001 BTC e 0,0001% do candle, devido ao arredondamento dos negócios. Divergências não são publicadas como fluxo completo.
Cada CSV de volume/preço é substituído atomicamente; os arquivos não formam uma transação conjunta. O cache exige o diário e suas 24 horas correspondentes, permitindo reparar uma execução interrompida entre publicações.

```powershell
python -m unittest -v test_volume_deribit
```
**O que este código faz exatamente?**
1. Verifica unidades, janelas de sessão, RVOL sem dados futuros, CVD com lacunas e paginação com timestamps repetidos.
2. Verifica reconciliação, compatibilidade dos CSVs, cache, snapshots e falhas sem publicação de fluxo incompleto.

Referências oficiais:
[candles e unidades](https://docs.deribit.com/api-reference/market-data/public-get_tradingview_chart_data),
[negócios e direção do agressor](https://docs.deribit.com/api-reference/market-data/public-get_last_trades_by_instrument),
[ticker e Open Interest](https://docs.deribit.com/api-reference/market-data/public-ticker),
[servidor de histórico, guia institucional, p. 31](https://statics.deribit.com/files/DeribitInstitutionalSetupGuide.pdf),
[sessões às 08:00 UTC](https://support.deribit.com/hc/en-us/articles/29734325712413-Settlement).

Validação real em **25/10/2026**: 14 testes automatizados aprovados e 601.529 negócios coletados nas sessões abaixo, com reconciliação de volume BTC/USD contra os candles. Os 48 intervalos de uma hora somam os mesmos totais diários. A reexecução preservou os dois arquivos de fluxo byte a byte, e dois snapshots reais de OI validaram o cálculo da variação entre observações.

| Abertura da sessão (UTC) | Negócios | Volume financeiro USD | Delta USD |
| :--- | ---: | ---: | ---: |
| 2026-10-23 08:00 | 366.908 | 984.537.870 | +8.713.410 |
| 2026-10-24 08:00 | 234.621 | 765.445.100 | -3.890.140 |

O histórico anterior a 23/10/2026 manteve todos os valores das colunas originais. Os CSVs passaram a conter 3.650 registros na série combinada e 2.995 na Deribit, incluindo o candle aberto de 25/10/2026, identificado como `candle_closed=false`.

---

## 📁 Arquivos Gerados

| Arquivo | Descrição | Registros | Cobertura / Período |
| :--- | :--- | :--- | :--- |
| **[`btc_ohlc_10_anos.csv`](btc_ohlc_10_anos.csv)** | Histórico completo de 10 anos de velas diárias (OHLCV). Transição contínua de Bitfinex (Spot) para Deribit (Perpétuo). | ~3.650 linhas | 2016 até o presente |
| **[`btc_ohlc_deribit_puro.csv`](btc_ohlc_deribit_puro.csv)** | Histórico integral da Deribit (`BTC-PERPETUAL`) desde o primeiro dia de negociação do contrato contínuo. | ~3.000 linhas | 14/08/2018 até o presente |
| **[`btc_fluxo_deribit_diario.csv`](btc_fluxo_deribit_diario.csv)** | Fluxo de ordens das sessões diárias fechadas com métricas de agressão, delta e CVD. | Sessões coletadas | Sessões recentes e histórico sob demanda |
| **[`btc_fluxo_deribit_1h.csv`](btc_fluxo_deribit_1h.csv)** | Detalhamento horário (1 hora) do fluxo das sessões diárias fechadas. | Janelas horárias | 24 janelas por sessão diária |
| **[`btc_open_interest_deribit.csv`](btc_open_interest_deribit.csv)** | Snapshots pontuais de Open Interest do `BTC-PERPETUAL` e variação entre coletas. | Histórico cumulativo | Cada execução do script |
| **[`deribit_ciclos_vencimento.csv`](deribit_ciclos_vencimento.csv)** | Tabela consolidada de todos os **ciclos de vencimento** na Deribit, indicando data de publicação, vida útil e contratos vinculados. | 14 ciclos | Diários, Semanais, Mensais, Trimestrais e Anuais |
| **[`deribit_todos_contratos.csv`](deribit_todos_contratos.csv)** | Mapeamento detalhado de **todos os 1.000+ contratos individuais** (Futuros e Opções por strike/put/call), com timestamps de criação e expiração. | ~1.000 linhas | Todos os contratos ativos e recentes |
| **[`coletar_dados.py`](coletar_dados.py)** | Script principal em Python que orquestra a coleta de todos os dados acima. | Script executável | - |
| **[`volume_deribit.py`](volume_deribit.py)** | Módulo dedicado de coleta, paginação resiliente, cálculo de fluxo e reconciliação de volume. | Módulo Python | - |
| **[`test_volume_deribit.py`](test_volume_deribit.py)** | Suíte de testes unitários para cálculo de volume, reconciliação, RVOL, CVD e integridade dos CSVs. | Suíte de Testes | - |

---

## 📅 Ciclos de Vencimento Deribit (Publicação vs Expiração)

Abaixo estão os ciclos mapeados diretamente da API da Deribit:

| Vencimento (UTC) | Publicado em (UTC) | Duração do Contrato | Período | Tipos | Instrumento de Referência |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **2026-10-25 08:00:00** | 2026-10-21 08:00:11 | 4 dias | Diário (`day`) | Futuro / Opções | `BTC-25OCT26` |
| **2026-10-26 08:00:00** | 2026-10-22 08:00:11 | 4 dias | Diário (`day`) | Futuro / Opções | `BTC-26OCT26` |
| **2026-10-27 08:00:00** | 2026-10-23 08:00:11 | 4 dias | Diário (`day`) | Futuro / Opções | `BTC-27OCT26` |
| **2026-10-28 08:00:00** | 2026-10-24 08:00:10 | 4 dias | Diário (`day`) | Futuro / Opções | `BTC-28OCT26` |
| **2026-10-30 08:00:00** | 2026-07-30 08:00:13 | 92 dias (~3 meses) | Mensal (`month`) | Futuro / Opções | `BTC-30OCT26` |
| **2026-11-06 08:00:00** | 2026-10-15 08:00:11 | 22 dias (~3 semanas) | Semanal (`week`) | Futuro / Opções | `BTC-6NOV26` |
| **2026-11-13 08:00:00** | 2026-10-22 08:00:11 | 22 dias (~3 semanas) | Semanal (`week`) | Futuro / Opções | `BTC-13NOV26` |
| **2026-11-27 08:00:00** | 2026-08-27 08:00:24 | 92 dias (~3 meses) | Mensal (`month`) | Futuro / Opções | `BTC-27NOV26` |
| **2026-12-25 08:00:00** | 2025-12-25 08:00:15 | 365 dias (1 ano) | Anual (`month`) | Futuro / Opções | `BTC-25DEC26` |
| **2027-03-26 08:00:00** | 2026-03-26 08:00:27 | 365 dias (1 ano) | Anual (`month`) | Futuro / Opções | `BTC-26MAR27` |
| **2027-06-25 08:00:00** | 2026-06-25 08:00:14 | 365 dias (1 ano) | Anual (`month`) | Futuro / Opções | `BTC-25JUN27` |
| **2027-09-24 08:00:00** | 2026-09-24 08:00:23 | 365 dias (1 ano) | Anual (`month`) | Futuro / Opções | `BTC-24SEP27` |
| **Sem vencimento** | 2018-08-14 10:24:47 | Perpétuo | Perpétuo | Futuro | `BTC-PERPETUAL` |

> **Nota sobre o exemplo citado (`BTC-26MAR27`)**:
> O contrato com vencimento em **26 de março de 2027 às 08:00 UTC** foi criado e publicado pela Deribit em **26 de março de 2026 às 08:00:27 UTC** (exatamente 365 dias antes de seu vencimento, seguindo o ciclo padrão de 1 ano de antecedência para contratos de março/junho/setembro/dezembro).

---

## 🚀 Como Executar / Atualizar os Dados

Para atualizar todos os arquivos a qualquer momento, abra o terminal nesta pasta e execute:

```powershell
python coletar_dados.py
```
**O que este código faz exatamente?**
1. Atualiza preços, volumes e métricas de fluxo e registra um snapshot de Open Interest.
2. Atualiza os arquivos de contratos e ciclos de vencimento da Deribit.

- **Coletor sem dependências extras**: `coletar_dados.py` usa módulos nativos do Python; a interface Streamlit tem as dependências listadas acima.
- **Codificação UTF-8 com BOM (`utf-8-sig`)**: Abre diretamente no Microsoft Excel, LibreOffice, Google Sheets e bibliotecas de dados sem erros de acentuação.
