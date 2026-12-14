# Global Blackout Radar: dataset de produto para divulgação no LinkedIn

Material de referência para uma IA ou pessoa redigir uma publicação sobre o projeto. Os fatos abaixo foram extraídos da implementação disponível nesta codebase. Use como base; não transforme possibilidades ou objetivos em resultados já comprovados.

## 1. Identificação

- **Nome pedido para divulgação:** Global Blackout Radar.
- **Nome mostrado na interface:** Blackout Radar. Algumas telas e mensagens ainda conservam referências legadas a Internet Radar.
- **Categoria:** painel pessoal de observabilidade e monitoramento de sinais de interrupção e anomalia na atividade da internet.
- **Natureza:** projeto de software que coleta dados de APIs da Cloudflare Radar, organiza observações em um banco SQLite local, calcula indicadores comparativos e apresenta alertas e visualizações em um dashboard.
- **Idioma da interface:** português e inglês, com seletor de idioma.
- **Fuso de cálculo:** UTC. O fuso de exibição pode ser configurado; o padrão atual é America/Sao_Paulo.

## 2. Propósito

O Global Blackout Radar foi criado para acompanhar sinais públicos e agregados que podem ajudar a perceber alterações relevantes na conectividade e no tráfego da internet em diferentes regiões. Ele reúne várias perspectivas em um painel único para facilitar a observação de eventos, comparar a atividade recente com referências históricas e notificar o operador quando surgem novos eventos ou desvios configurados.

O projeto procura tornar mais visíveis perguntas como:

- Há interrupções de internet registradas pela fonte monitorada?
- Há anomalias de tráfego reportadas?
- A atividade observada em uma região está muito diferente de sua referência recente?
- A variação aparece em mais de um continente, país ou grupo de sistemas operacionais?
- Os dados estão atualizados e completos o bastante para interpretar o painel?

O radar é uma ferramenta de consciência situacional e investigação inicial. Não determina sozinho a causa de um evento nem certifica a ocorrência de um apagão global.

## 3. Fontes e sinais acompanhados

### Eventos publicados pela Cloudflare Radar

O coletor consulta os endpoints de anomalias de tráfego e de anotações de outages da Cloudflare Radar. Os registros incluem identificadores, início e fim quando disponíveis, estado/tipo, informações geográficas e payload original. O sistema identifica eventos novos, mantém histórico de alterações observadas e evita contar novamente o mesmo identificador.

Uma interrupção (*outage*) publicada e uma anomalia de tráfego são categorias diferentes. A interface e as notificações mantêm essa distinção. Outages podem ser apresentados por localidade quando essa informação está disponível. Anomalias podem incluir estado de verificação da própria fonte.

### Atividade por continente

O monitor consulta séries horárias agregadas para seis continentes: América do Norte, América do Sul, Europa, África, Ásia e Oceania. Mostra duas perspectivas:

- **NetFlows:** volume relativo de dados observado pela rede Cloudflare, com unidade de origem em bytes e normalização da API.
- **HTTP/HTTPS:** volume relativo de requisições classificadas pela Cloudflare como provavelmente humanas.

Cada observação horária é comparada com a mediana das mesmas 30 horas do dia da semana e hora UTC anteriores. O painel mostra um índice relativo no qual 50 representa a mediana de referência, junto da variação percentual calculada em relação a essa mediana. As séries permitem navegar por janelas de até um ano, quando há histórico disponível. O operador pode selecionar continentes e períodos e explorar o gráfico.

### Variação por país

O monitor de países usa requisições HTTP, não volume em bytes. A lista parte dos 30 países de maior participação no período de referência; o painel mostra os primeiros 10 por padrão e permite expandir para 30. A tabela informa participação média de referência, participação atual, variação e classificação normal, relevante, crítica ou sem dados.

Para cada país, a variação é comparada ao histórico do próprio país, levando em conta a mesma hora e dia da semana ao longo de até 90 dias. Limiares de relevância são calibrados a partir da distribuição histórica de quedas; os dados ausentes permanecem ausentes e não são tratados como tráfego zero. A coleta rotaciona os países para respeitar o orçamento de requisições da API, portanto a cobertura por país pode estar incompleta em um dado ciclo.

### Atividade por sistema operacional

O sistema também acompanha séries de requisições HTTP agrupadas pela Cloudflare por Windows, macOS, Linux, iOS e Android. Para cada grupo, compara uma hora completa com a mediana da mesma hora entre as quatro semanas anteriores. Limiares de alerta são calibrados com o histórico, e episódios são mantidos até que haja horas normais consecutivas segundo a regra implementada.

Esses dados descrevem a atividade agregada observada pela fonte, agrupada por sistema operacional. Eles não identificam individualmente dispositivos, usuários ou a causa de uma variação.

## 4. Recursos do produto

- **Dashboard integrado:** reúne eventos, gráficos por continente, tabela por país, sinais por sistema operacional, estado das coletas e histórico dos ciclos.
- **Linha do tempo de eventos:** exibe contagens de anomalias e interrupções por período e permite consultar detalhes e registros históricos.
- **Comparação histórica:** usa referências específicas de continente, país ou sistema operacional, em vez de aplicar uma única média global a todos os grupos.
- **Indicadores de cobertura e atualização:** informa erros de coleta, disponibilidade por região/fonte, horário de referência e defasagem. Uma falha ou dado atrasado é mostrado como problema de disponibilidade, não como prova de outage.
- **Coleta recorrente configurável:** o intervalo padrão do coletor é de 15 minutos, configurável por variável de ambiente/argumento. As séries analisadas são horárias e a fonte pode publicar dados com atraso; não prometa observação instantânea.
- **Persistência local em SQLite:** guarda eventos, revisões, chamadas à API, séries históricas, medições, execuções e estado das notificações em uma base local do radar.
- **Alertas de desktop no Windows:** um cliente Windows dedicado pode tocar alertas sonoros localmente, inclusive quando o operador não está com o dashboard em primeiro plano. Há instalador/atalho de inicialização previstos na codebase.
- **Notificações push:** suporte implementado para Web Push no navegador e seleção de provedor ntfy ou Pushover na página administrativa. A entrega depende da configuração de credenciais, assinatura do navegador ou dispositivos/contas correspondentes e conectividade.
- **Teste e gestão de notificações:** tela administrativa para conferir configuração, escolher provedor e enviar notificação de teste.
- **Simulação de outage:** mecanismo explícito para testar o fluxo de alertas sem apresentar a simulação como ocorrência real.
- **Interface responsiva e bilíngue:** painel com português/inglês, gráficos interativos, controles por teclado e descrições/ajudas contextuais em elementos principais.
- **Diagnóstico operacional:** relatório de endpoints, status HTTP, falhas, cobertura por região e saúde da coleta ajudam a diferenciar falta de dados de um sinal de rede.

## 5. Benefícios que podem ser comunicados

1. **Contexto em um só lugar:** consultar tipos diferentes de sinais no mesmo painel, reduzindo a necessidade de alternar entre telas e interpretar cada dado isoladamente.
2. **Comparação adequada ao grupo:** avaliar uma região contra o próprio histórico de horário/dia da semana, ajudando a separar oscilações habituais de desvios menos comuns.
3. **Perspectiva geográfica e tecnológica:** cruzar eventos, continentes, países e categorias de sistema operacional para perceber onde uma mudança aparece e quais séries estão disponíveis.
4. **Atenção a possíveis eventos:** receber notificações de eventos novos ou episódios de desvio, conforme a configuração, em vez de depender apenas de inspeção manual contínua do painel.
5. **Transparência sobre qualidade dos dados:** visualizar falhas, lacunas, atrasos e cobertura incompleta como parte da análise, evitando interpretar ausência de informação como ausência de problema.
6. **Base para investigação:** guardar histórico observado e revisões dos eventos para permitir comparação e análise posterior.
7. **Projeto orientado a experimentação:** inclui simulação de alertas, testes e diagnóstico para verificar o comportamento operacional do fluxo.

Prefira dizer “ajuda a observar”, “sinaliza”, “acompanha” ou “permite investigar”. Evite prometer prevenção, previsão certeira ou garantia de detecção.

## 6. Como descrever o funcionamento em linguagem simples

O serviço consulta periodicamente a Cloudflare Radar, salva os registros e as séries recebidas, compara atividade recente com referências históricas e atualiza o painel. Quando um evento novo ou um desvio alcança as regras do monitor, o sistema pode registrar e encaminhar uma notificação. A interface também mostra quando uma coleta falha ou quando a fonte está atrasada, para que o usuário interprete os sinais com cautela.

## 7. Público que pode se interessar

- Pessoas curiosas sobre a resiliência e o comportamento da infraestrutura digital.
- Profissionais de tecnologia, operações, redes e segurança que queiram acompanhar sinais públicos agregados.
- Pesquisadores, jornalistas ou analistas que precisem de um ponto de partida visual para investigar mudanças de atividade.
- Criadores de ferramentas independentes e projetos de observabilidade.

O produto, na configuração atual, é um radar de observação e alerta. Não o descreva como plataforma corporativa de resposta a incidentes, sistema de monitoramento de cada provedor ou serviço de disponibilidade com SLA.

## 8. Limites e precisão editorial

- A principal fonte de dados é a Cloudflare Radar. A cobertura da rede é ampla, mas não equivale a uma medição de todos os ISPs, países, aplicações, usuários ou dispositivos conectados à internet.
- A API fornece dados agregados e pode publicar observações com atraso. O coletor roda periodicamente, enquanto várias comparações usam granularidade horária.
- Um desvio de tráfego pode ter múltiplas explicações, incluindo variação de demanda, mudanças de roteamento, falhas locais, sazonalidade, alterações de medição ou outros fatores. O dashboard não atribui causalidade.
- Um outage anotado pela fonte não significa necessariamente que todo um país ou toda a internet mundial ficou sem conexão.
- Uma queda em uma série não comprova blackout; uma série sem dados também não comprova normalidade.
- Os grupos de sistemas operacionais são sinais agregados observados pela fonte, não telemetria direta dos aparelhos dos usuários.
- O ranking de países limita a visualização aos 30 países de maior participação no período de referência; a cobertura por país é atualizada em lotes e pode estar temporariamente incompleta.
- Não alegar “previsão de apagões”, “detecção de qualquer blackout em tempo real”, “cobertura total da internet”, “causa identificada automaticamente” ou “zero falsos positivos”.
- Não publicar números de cobertura global, precisão, quantidade de usuários, redução de incidentes, tempo de antecipação ou resultados de desempenho sem medição documentada e atualizada.

## 9. Mensagens e enquadramentos para o LinkedIn

### Ideia central

Construí um radar que organiza sinais públicos de interrupções e alterações incomuns no tráfego da internet, compara atividade por região com referências históricas e ajuda a acompanhar esses sinais em um painel com alertas.

### Possíveis ganchos

- “E se a gente pudesse acompanhar sinais de instabilidade da internet em diferentes regiões, em um único painel?”
- “Quando o assunto é conectividade, uma queda isolada não conta toda a história. Por isso construí um radar que compara diferentes sinais e referências históricas.”
- “Apresento o Global Blackout Radar: um projeto experimental para observar eventos e mudanças no tráfego agregado da internet.”

### Pontos de apoio para um post

- O problema que motivou o projeto: perceber sinais de interrupção e anomalias sem depender somente da navegação manual por diferentes páginas.
- A abordagem: combinar eventos publicados e séries agregadas com comparações históricas específicas para cada grupo.
- O que torna o painel útil: geografia, categorias de tráfego, histórico, estado das coletas e alertas em uma mesma experiência.
- O que o projeto não afirma: não prevê catástrofes, não mede toda a internet e não infere automaticamente a causa dos eventos.
- Chamada possível: convidar profissionais de redes, observabilidade, resiliência digital e análise de dados a conhecer o projeto e compartilhar sugestões.

### Descrição curta reaproveitável

**Global Blackout Radar é um projeto independente de observabilidade que reúne sinais públicos da Cloudflare Radar para acompanhar interrupções reportadas e mudanças incomuns no tráfego agregado da internet. O painel compara séries horárias por continente, país e sistema operacional com referências históricas, mantém contexto sobre a qualidade das coletas e pode emitir alertas configurados. É uma ferramenta para observar e investigar sinais, não para declarar sozinho a causa ou a ocorrência de um blackout global.**

## 10. Referências internas da codebase

- `internet_radar/radar.py`: API HTTP, ciclos de coleta, consolidação de eventos, histórico, alertas, notificações e configuração.
- `internet_radar/continental_monitor.py`: séries horárias por continente e metodologia da mediana de 30 dias.
- `internet_radar/country_monitor.py`: participação e variação horária por país, referência de 90 dias e classificação de desvios.
- `internet_radar/os_monitor.py`: acompanhamento agregado por sistema operacional e regras de calibração/episódios.
- `internet_radar/dashboard.html`, `continental_charts.js`, `country_traffic.js`, `event_details.js`: interface, gráficos, tabela e detalhes.
- `internet_radar/push_notifications.py`, `internet_radar/web_push.py`, `internet_radar/adm.html`: provedores e configuração de notificações.
- `internet_radar/audio_worker.py`, cliente em `internet_radar/windows_client/`: suporte à reprodução local de alertas no Windows.

**Nota de atualização:** este dataset descreve o que a codebase contém no momento da análise. Antes de usar números de cobertura ou afirmar que uma função está publicamente acessível, operacional ou configurada em produção, confirme o estado atual do ambiente implantado.
