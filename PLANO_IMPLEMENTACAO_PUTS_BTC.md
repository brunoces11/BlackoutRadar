# Plano de implementação — simulador de PUTs e projeção do BTC

## Objetivo e limites

Construir uma ferramenta Python local, com interface Streamlit, para simular e comparar PUTs inversas de BTC da Deribit, seguida de um módulo complementar de projeção estatística do BTC. O simulador deve funcionar sem a projeção e sem histórico antigo de opções. A precificação futura é condicional às hipóteses escolhidas; consistência com a cotação atual não comprova capacidade preditiva.

Este arquivo organiza o plano fornecido pelo usuário. Sua criação não inicia a implementação nem autoriza contratações, agendamentos ou coleta contínua. Na implementação futura, aplicar a regra 98 solicitada no plano original: antes de cada alteração, examinar código e impacto e só executá-la com confiança técnica de estabilidade de pelo menos 98/100; caso contrário, explicar o motivo e o que falta verificar. Esse número não é uma probabilidade de acerto financeiro.

## Protocolo para cada ciclo independente

1. Ler este arquivo, as instruções vigentes do projeto, o estado do Git e os arquivos e testes relevantes. Verificar o estado real: não presumir que a etapa anterior foi concluída apenas porque consta no plano.
2. Executar **uma etapa numerada por ciclo**, com seu escopo, dependências e critérios. A numeração determina a ordem; não iniciar a próxima etapa no mesmo ciclo. Se o trabalho exceder o contexto, interromper em um ponto seguro e relatar exatamente o que falta, sem marcar a etapa como concluída.
3. Antes de alterar, identificar reutilização, riscos, compatibilidade e avaliação da regra 98. Não modificar dados ou comportamentos fora do escopo, nem executar ações destrutivas sem autorização específica. Fazer testes offline com dados sintéticos e diretórios temporários quando possível.
4. Concluir somente após inspecionar o resultado e executar os testes pertinentes, inclusive os de regressão atingidos. Registrar no fechamento do ciclo: etapa, alterações, comandos e resultados, limitações, confiança e próximo passo. Se houver impedimento, indicar evidência, impacto e ação necessária; não declarar sucesso parcial como conclusão.
5. Para retomar, conferir a última entrega, testes e Git e então escolher a primeira etapa não comprovadamente concluída. Instruções de commit e push do AGENTS.md em vigor continuam aplicáveis; nunca incluir alterações alheias, credenciais, dados gerados ou arquivos temporários por acidente.

**Estado inicial:** nenhuma etapa de implementação abaixo foi executada como parte da criação deste plano. Resultados de mercado e datas devem ser revalidados no momento de cada ciclo.

## Evidências iniciais do projeto

- `coletar_dados.py` já coleta candles, contratos e vencimentos; o modo `--somente-volume` mescla dados recentes aos CSVs existentes. O modo padrão recompõe a série e também coleta fluxo e OI: não é uma atualização leve isolada.
- `volume_deribit.py` oferece `read_csv`, `atomic_csv` e `api_result`. A substituição é atômica **por arquivo**, não uma transação entre arquivos.
- `coletar_instrumentos_deribit` captura erros por consulta e pode retornar uma lista parcial. `processar_e_salvar_vencimentos` grava diretamente os dois CSVs de cadastro. Portanto, não assumir que uma atualização falha preserva o cadastro; também não reutilizar esse fluxo de escrita sem tratar o risco.
- O cadastro local contém nome, tipo, strike, vencimento e estado, mas não todos os metadados de negociação e precificação. A validade do campo `ativo` e de `dias_restantes` depende da data da coleta.
- Os CSVs de preços, fluxo, OI e cadastro existem e são versionados. O histórico fornecido termina em outubro de 2026; confirmar cobertura real e atualidade antes de qualquer uso. Fluxo horário não é candle horário; snapshots pontuais de OI não são histórico suficiente de opções.
- `analisar_eventos.py` e `criterios_analise.txt` são exploratórios; seu catálogo usa série combinada e critérios retrospectivos. Testes anteriores não demonstraram vantagem da similaridade sobre uma referência simples. Não incorporar classificações futuras como atributos conhecidos no passado.
- `internet_radar/` possui trabalho independente e não faz parte deste escopo. Preservar alterações preexistentes no repositório.

## Contratos gerais a preservar

- CSV com UTF-8 BOM, UTC, unidades e proveniência explícitas; preservar observações em instantes distintos e dados existentes. Validar integralmente antes de publicar; repetir coleta não deve duplicar registros. Publicação atômica por arquivo não garante consistência transacional de múltiplos arquivos: falhas parciais devem ser detectáveis e recuperáveis.
- Usar dados reais apenas quando disponíveis, sem preencher lacunas com zero ou valor atual. Dados manuais precisam de origem e validação. Separar instante da cotação, instante da coleta e eventual defasagem; consultas independentes não são simultâneas.
- Distinguir índice, perpétuo e forward, preço em BTC e USD, IV percentual e decimal, mark teórico e preço executável. Não tratar mark como bid, nem converter implicitamente o perpétuo em índice. Taxas e liquidez indisponíveis devem ser declaradas, não inventadas.
- O ponto de referência da projeção usa exclusivamente Deribit BTC-PERPETUAL; série Bitfinex/Deribit e catálogo existente são pesquisa separada. Não confundir probabilidades históricas com probabilidades implícitas.
- As ações **atualizar dados**, **calibrar/validar** e **simular** são separadas. Sliders usam dados em memória e nunca disparam rede ou backtest.

## Fase A — auditoria e contrato de dados

### Etapa 1 — Inventário reproduzível e decisões de integração

**Depende de:** nenhuma. **Entrega:** diagnóstico no fechamento do ciclo e critérios verificáveis para as etapas seguintes.

- Examinar coletores, testes, schemas, timestamps, unidades, intervalos, lacunas, duplicatas, candles abertos e dados realmente existentes; conferir também dependências e versão Python disponível.
- Conferir documentação oficial atual da Deribit para produto inverso BTC, contratos, resumo, ticker, livro, forward, índice, IV, taxas e liquidação; anotar fontes, data da consulta e pontos ainda não comprovados. Não presumir que o cadastro cobre todos os campos.
- Especificar contrato interno mínimo de instrumento, observação e cenário, com unidades, origem, timestamps, campos obrigatórios/opcionais, validade e erros. Definir política de atualidade configurável e identificar como detectar dados incompletos.
- Investigar cobertura efetivamente acessível de histórico de opções e distinguir mark de bid/ask/IV/forward. Se for insuficiente, registrar a limitação sem bloquear o simulador nem contratar fontes.

**Concluída quando:** diagnóstico distingue fatos de hipóteses, aponta funções reutilizáveis e riscos de escrita, identifica convenções comprovadas e pendências com fontes e define o caminho mínimo sem alterar arquivos de dados.

### Etapa 2 — Leitura e validação de instrumentos

**Depende de:** etapa 1. **Entrega:** leitura confiável do cadastro existente e normalização mínima para seleção de PUTs.

- Reutilizar o cadastro sem alterar seu formato desnecessariamente; interpretar vencimento exato em UTC, strike, tipo e estado. Não confiar em dias restantes armazenados: calculá-los a partir do instante atual e vencimento.
- Separar instrumento ativo, expirado, ausente e cadastro desatualizado; obter metadados adicionais somente quando necessários. Falhas ou campos desconhecidos devem ser explícitos; respeitar o modo manual.
- Cobrir arquivos ausentes, vazios, malformados, duplicados e expiração em testes com arquivos temporários.

**Concluída quando:** a leitura seleciona somente PUTs elegíveis, mantém compatibilidade com o CSV atual e comunica dados ausentes ou obsoletos sem alterá-lo.

### Etapa 3 — Atualização segura de instrumentos e cotações

**Depende de:** etapas 1–2. **Entrega:** coleta sob demanda dos dados mínimos de mercado.

- Priorizar cadastro local, atualizar quando desatualizado ou instrumento ausente, buscar resumo agregado e consultar ticker/livro individual apenas quando necessário. Usar chamadas públicas e tratamento de erros, limites e respostas parciais; não consultar a cadeia em alterações de cenário.
- Validar instrumento, índice, forward, bid/ask, mark, IV, volume, OI, timestamps e metadados necessários antes do uso; cada campo ausente permanece ausente. Não substituir o cadastro existente após falha parcial. Se modificar o fluxo atual de cadastro, preservar compatibilidade e cobrir a publicação de ambos os arquivos e recuperação de falhas sem presumir atomicidade conjunta.
- Testar offline respostas válidas, incompletas, obsoletas, erro da API e instrumento inesperado; uma verificação real de leitura pode ser feita separadamente quando a rede estiver disponível.

**Concluída quando:** coleta explícita retorna dados identificados e consistentes ou erro claro, sem corromper os arquivos existentes; sliders permanecem independentes da rede.

### Etapa 4 — Persistência opcional de snapshots de opções

**Depende de:** etapa 3. **Entrega:** gravação sob demanda em `opcoes_btc_snapshots.csv`, sem serviço contínuo.

- Definir schema com fonte, instrumento, timestamps de origem e coleta, moeda, parâmetros disponíveis e versão; preservar lacunas e observações de instantes diferentes. Definir chave e tratamento de conflitos com base nos timestamps realmente fornecidos pela API.
- Validar todo o lote, mesclar e deduplicar antes de escrever com `atomic_csv`; nenhuma publicação de lote inválido. Não gerar histórico retroativo nem sobrescrever cotações distintas.
- Testar reexecução, conflito, falha de escrita e preservação do arquivo anterior em diretório temporário.

**Concluída quando:** os snapshots são reprodutíveis e íntegros; a falta de histórico antigo permanece documentada como limitação de validação.

## Fase B — simulador de PUTs independente

### Etapa 5 — Núcleo matemático e vencimento

**Depende de:** etapa 1; pode usar entradas manuais sem etapas 2–4. **Entrega:** funções puras de precificação e payoff, candidatas a `motor.py`.

- Implementar modelo baseado em forward e convenções inversas confirmadas na documentação oficial: desconto, unidade de IV, ano, instante de vencimento e conversões BTC/USD. Definir claramente valor por contrato e multiplicador; não assumir unidade contratual sem confirmação.
- Tratar preço e parâmetros inválidos, IV e tempo próximos de zero, no vencimento e depois dele. A liquidação exige o preço oficial aplicável; um preço hipotético é cenário, não liquidação observada. Depois do vencimento não simular venda da opção viva.
- Testar payoff e limites matemáticos, casos de borda e valores de referência independentes, incluindo unidade e desconto. Usar valores fixos verificáveis e não apenas testes que reproduzam a própria fórmula.

**Concluída quando:** resultados conferem com referências independentes nas convenções selecionadas e erros de unidades ou prazo são rejeitados explicitamente.

### Etapa 6 — Cenários de forward e IV

**Depende de:** etapa 5. **Entrega:** cálculo de cenário sem rede.

- Aplicar IV atual como hipótese inicial ajustável e, quando entradas forem válidas, calcular `b0 = ln(F0/S0)/τ0` e `F* = S* × exp(b0 × τ*)`. Documentar referência de preço e convenções de tempo e desconto; pedir entradas ou identificar hipótese se faltar parâmetro, sem usar zero silenciosamente.
- Tratar prazo inicial zero ou próximo de zero com política explícita e verificável; validar os limites dos parâmetros. Produzir sensibilidades à IV, especialmente em PUTs fora do dinheiro, sem atribuir probabilidades arbitrárias.
- Testar monotonicidade e efeitos de BTC, forward, prazo e IV dentro das hipóteses fixadas, incluindo expiração e casos inválidos.

**Concluída quando:** mudança de BTC recalcula o forward conforme a hipótese, cenários são reproduzíveis e todas as hipóteses aparecem no resultado.

### Etapa 7 — Posição, execução de entrada e resultados

**Depende de:** etapas 5–6; metadados da etapa 3 quando houver contrato real. **Entrega:** cálculo consistente de posição, custos e comparação.

- Respeitar quantidade mínima, incremento, tamanho contratual, orçamento, saldo restante e moeda; evitar arredondamento que ultrapasse o orçamento. Quando solicitado, usar ask e níveis de profundidade disponíveis para custo de aquisição, apresentando quantidade atendida e insuficiência de liquidez. Para entrada manual, identificar preço como hipótese.
- Modelar somente taxas documentadas e disponíveis ou informadas explicitamente; mostrar separadamente bruto, líquido e custos não modelados. Converter fluxos em BTC/USD usando as referências de cada instante e explicitar a convenção de P&L e conversão para não misturar câmbio e lucro da opção.
- Saída futura é valor teórico, não bid ou execução garantida; comparar contratos com as mesmas hipóteses de mercado e regras de orçamento. Tratar liquidação segundo regras oficiais verificadas.
- Testar precisão de quantidade, bordas de orçamento, múltiplos níveis de livro, taxas, moeda e valores antes/no/após vencimento.

**Concluída quando:** contas reconciliam custo, saldo, posição e retorno em ambas as moedas e sinalizam toda hipótese ou limitação de liquidez.

### Etapa 8 — Interface local do simulador

**Depende de:** etapas 2–3 e 5–7. **Entrega:** `app.py` ou equivalente e dependências estritamente necessárias.

- Criar tela única Streamlit: contrato real ou manual, compra, orçamento/quantidade, data/hora UTC de revenda, preço BTC por campo e slider, IV, hipótese de forward, resultados BTC/USD e custos. Mostrar horários, origem, atualidade, liquidez e entradas faltantes.
- Acrescentar comparação de contratos e gráfico do preço teórico da PUT versus BTC com cenários de IV; mesmas hipóteses entre contratos. Uma eventual ação de salvar snapshots deve ser explícita.
- Separar atualização de dados da simulação; cache/estado deve impedir chamadas em cada slider e invalidar dados de forma controlada. A interface deve continuar utilizável com dados manuais e API indisponível.
- Testar fluxo manual, real simulado por mocks, validações, estados vazios e ausência de rede; medir latência de recálculo e apresentar valor e ambiente observados, sem inventar meta já comprovada.

**Concluída quando:** o simulador opera localmente sem o módulo de projeção, altera cenários sem rede e exibe de forma compreensível entradas, hipóteses e resultados.

### Etapa 9 — Validação de mercado do simulador

**Depende de:** etapas 3 e 5–8. **Entrega:** evidência de consistência e limitações.

- Comparar modelo e referência independente com cotações atuais identificadas: instrumento, timestamp, índice, forward, IV, desconto e moeda. Fixar tolerâncias justificadas e documentar fontes e divergências; não exigir igualdade onde as convenções ou horários diferem.
- Confirmar manualmente fluxos de ponta a ponta, preço, quantidade, custos, profundidade e expiração. Cotações reais são observações de instantes diferentes; não tratá-las como transação simultânea.
- Se a API ou referência independente estiver indisponível, registrar verificação pendente; não declarar essa etapa concluída com base apenas em mocks.

**Concluída quando:** comparações e testes críticos passam com evidências, divergências são explicadas e consistência de mark não é apresentada como previsão de prêmio futuro.

## Fase C — projeção complementar do BTC

### Etapa 10 — Atualização segura da série diária

**Depende de:** etapa 1. **Entrega:** série Deribit diária verificável e atualizável para pesquisa.

- Investigar se é possível reutilizar o modo incremental sem coleta desnecessária de fluxo e OI; caso precise de atualização isolada, implementar a menor adaptação preservando o comportamento existente. Nunca executar o modo padrão supondo que ele só adiciona candles.
- Validar intervalos e continuidade das sessões 08:00 UTC, origem, OHLC e indicador de fechamento; mesclar somente trechos novos/recentes, sem duplicatas. Excluir candles abertos do treinamento e preservar série combinada e histórico.
- Testar lacunas, duplicatas, atualização/reexecução e falhas de API em arquivos temporários; conferir limites da API e paginação quando aplicável.

**Concluída quando:** atualização incremental é verificável, falhas não publicam dados incompletos e os arquivos existentes mantêm compatibilidade. A execução real é uma ação separada e deve explicitar quais CSVs serão modificados.

### Etapa 11 — Referência estatística sem tendência

**Depende de:** etapa 10. **Entrega:** faixas por quantis e referência central sem direção prevista.

- Definir instante de referência, horizonte e resolução. Calcular `R(t,h) = ln(P(t+h)/P(t))`, estimar quantis no treinamento e converter pela exponencial. Se centralizar por ausência de tendência, subtrair a mediana estimada no treinamento. Sem dados horários, mostrar resolução diária efetiva e não afirmar precisão intradiária.
- Garantir que cada retorno usado esteja totalmente conhecido na data de corte e que nenhum candle aberto, lacuna ou transição de fonte contamine os resultados. Tratar amostra insuficiente e extrapolação fora da experiência histórica.
- Testar retornos e quantis com exemplos conhecidos, fronteiras temporais e ausência de vazamento.

**Concluída quando:** faixas são reproduzíveis, registram origem, janela, horizonte, amostra e parâmetros e não atribuem previsão ao índice de opções.

### Etapa 12 — Avaliação temporal e referência final

**Depende de:** etapa 11. **Entrega:** protocolo e métricas de avaliação reproduzíveis.

- Separar cronologicamente treino, seleção interna e teste final intocado; purgar fronteiras conforme horizonte para que rótulos terminem antes de cada corte. Definir janelas, horizontes, quantis, métricas e regra de decisão antes de observar teste final; não ajustar após o teste.
- Avaliar nos mesmos instantes e horizontes erro, direção, cobertura e largura; incluir pontuação que penalize intervalos excessivamente largos e comparação com referência central simples. Tratar dependência de retornos sobrepostos com agregação ou incerteza apropriada e relatar tamanho efetivo/limitações.
- Testar que parâmetros e mediana usam somente treino, que cortes excluem informações futuras e que todos os métodos usam períodos equivalentes.

**Concluída quando:** relatório de execução apresenta protocolo, amostras, métricas e limitações, incluindo quando o resultado não supera a referência. Não criar artefato persistente de relatório sem necessidade ou solicitação.

### Etapa 13 — Experimento de contextos semelhantes

**Depende de:** etapas 11–12. **Entrega:** avaliação experimental comparável à referência, sem mudança automática do método principal.

- Construir atributos observáveis na data: retornos, velocidade, volatilidade realizada, duração conhecida da consolidação, posição no canal e RVOL quando comparável. Não usar duração final, rompimento futuro ou etiquetas retrospectivas; não limitar candidatos às 73 consolidações catalogadas.
- Ajustar normalização, vizinhança, seleção e hiperparâmetros dentro do treinamento, sem acesso ao teste final; considerar dependência entre episódios e casos insuficientes. Comparar com referência exatamente nos mesmos períodos, horizontes e métricas.
- Adotar como principal somente com melhora consistente fora da amostra conforme critério previamente definido; caso contrário, manter experimental ou dispensar. Funding, DVOL e outros filtros exigem hipótese específica e cobertura adequada.

**Concluída quando:** o resultado é reproduzível, mostra casos e dependência, descreve a decisão de adoção e evidencia ausência de vazamento; ausência de melhora é resultado válido.

### Etapa 14 — Candles horários, se necessários

**Depende de:** etapas 10–12 e necessidade demonstrada de horizontes intradiários. **Entrega:** série horária Deribit validada ou decisão documentada de não adotá-la.

- Verificar cobertura, paginação e limites atuais do endpoint de candles; implementar coleta incremental em `btc_ohlc_deribit_1h.csv` apenas se viável e necessária. Não usar fluxo horário como OHLC. Preservar histórico e validar intervalos, unidades, duplicatas e candle aberto.
- Testar reexecução e falhas como na etapa 10. Reavaliar a referência e a separação temporal em frequência horária; dez dias correspondem a 240 horas, não a uma estimativa com precisão de minutos.

**Concluída quando:** há série horária e avaliação verificadas ou limitação justificada com resolução diária explicitada. A falta de cobertura não deve produzir precisão fictícia.

### Etapa 15 — Integração da projeção à interface

**Depende de:** etapas 8, 11–13; etapa 14 decidida. **Entrega:** área complementar de projeção com desempenho e envio de cenário.

- Exibir horizonte, preço de referência, instante, resolução, faixas, amostra, métricas e status do método; separar calibração/validação da simulação. Se não superar a referência, informar e manter referência como padrão.
- Permitir enviar um preço de cenário ao simulador apenas com identificação de que a projeção é do perpétuo. Se a PUT exigir índice, solicitar hipótese explícita para a diferença e não fazer conversão silenciosa. Nenhuma probabilidade histórica deve ser apresentada como probabilidade implícita da opção.
- Testar comunicação entre áreas, ausência de dados, referência obsoleta, parâmetros incompatíveis e ausência de rede/backtest ao mover sliders.

**Concluída quando:** o usuário entende origem, grau de validação e limitações, consegue transferir um cenário com conversão explícita e mantém o simulador independente.

## Fase D — entrega e encerramento

### Etapa 16 — Verificação integrada e documentação

**Depende de:** etapas 1–15, com exceções justificadas expressamente nas próprias etapas. **Entrega:** aplicação local documentada e validação final.

- Executar testes críticos e regressões relevantes, verificar instalação limpa, instruções simples de execução, fluxo manual, atualização, comparação, projeção e cenários de falha. Testar estado sem rede e confirmar que sliders não acionam rede nem calibração.
- Atualizar documentação existente com dependências reais, instruções locais, fontes, timestamps, resolução, unidades, fluxo de atualização, hipóteses de modelo/forward/IV, custos e liquidez, limites de validação histórica e resultados efetivamente medidos. Não criar base separada por análise, banco, serviço ou agendamento.
- Auditar cada critério de conclusão abaixo contra evidência concreta. Apontar pendências reais e não apresentar qualquer recurso não verificado como concluído.

**Concluída quando:** todos os critérios aplicáveis são demonstrados; falhas externas ou validações indisponíveis ficam explícitas e impedem declarar a entrega integral concluída.

## Critérios finais de aceite

1. Atualizar e identificar dados usados, preservando integridade e origem; falhas não publicam lotes inválidos.
2. Selecionar ou informar PUT e simular revenda com horário, strike, preço, IV e hipótese de forward explícitos, inclusive bordas de vencimento.
3. Alterar preço, data e IV com resposta rápida medida, sem coleta ou backtest em sliders.
4. Comparar contratos em BTC/USD sob hipóteses equivalentes, mostrando quantidade, saldo, custos modelados, liquidez e ausência de preço futuro executável.
5. Validar matemática e conversões com referências independentes e cotações atuais identificadas, sem extrapolar essa validação para a previsão de prêmios futuros.
6. Disponibilizar projeção do perpétuo com avaliação temporal, métricas, resolução e limitações explícitas; informar se o método experimental não supera a referência.
7. Executar testes críticos e fluxo integrado localmente, com instruções simples e sem dependência da projeção para usar o simulador.

## Fora do escopo inicial e decisões condicionais

- Histórico completo de opções desde 2019 não é pressuposto. Verificar disponibilidade e custo somente para uma necessidade de validação concreta; nenhuma contratação sem autorização. Snapshots atuais só constroem histórico futuro.
- Não criar automaticamente funding, DVOL, indicadores adicionais, fonte externa equivalente, modelos condicionais de IV/skew ou múltiplos regimes de mercado sem hipótese, cobertura e benefício demonstrados.
- Não baixar anos de negócios individuais, misturar Bitfinex spot com Deribit perpétuo automaticamente, criar Neo4j, agendamento ou monitoramento contínuo.
- Atualizações ou remoções potencialmente destrutivas exigem análise de impacto e autorização específica quando não estiverem claramente autorizadas. A regra 98 continua aplicável a cada alteração futura.
