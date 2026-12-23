/* Fixed interface copy. Source data and live values are never translated. */
(function (root) {
  'use strict';
  const english = new URLSearchParams(root.location.search).get('lang') === 'en';
  const dictionary = {
    'Internet Radar · Tráfego por continente': 'Internet Radar · Traffic by continent',
    'Verificando serviço…': 'Checking service…', 'Última atualização: aguardando coleta': 'Last update: awaiting collection',
    'Português': 'Portuguese', 'Carregando…': 'Loading…', 'Aguardando coleta': 'Awaiting collection',
    'Erro': 'Error', 'Detalhes do erro de coleta': 'Collection error details', 'Fechar detalhes do erro': 'Close error details',
    'Este aviso indica uma falha na coleta ou na atualização do painel. Não confirma uma interrupção real da internet. Os dados exibidos podem estar incompletos ou desatualizados.': 'This notice indicates a collection or dashboard update failure. It does not confirm an actual internet outage. Displayed data may be incomplete or out of date.',
    'Aguardando calibração.': 'Awaiting calibration.', 'Média no período: —': 'Period average: —',
    'Fonte atualizada: —': 'Source updated: —',
    'Expandir para 30 países ▾': 'Expand to 30 countries ▾',
    'Aguardando coleta de dados da Cloudflare Radar.': 'Awaiting Cloudflare Radar data collection.',
    'Notificações no celular e no Windows': 'Phone and Windows notifications',
    'Notificações e integrações': 'Notifications and integrations',
    'Receba alertas no navegador deste dispositivo. O som depende das configurações do aparelho.': 'Receive alerts in this device’s browser. Sound depends on device settings.',
    'No iPhone ou iPad, adicione o site à Tela de Início e abra pelo ícone antes de ativar as notificações.': 'On iPhone or iPad, add this site to your Home Screen and open it from the icon before enabling notifications.',
    'Requer iOS/iPadOS 16.4 ou superior.': 'Requires iOS/iPadOS 16.4 or later.',
    'No Safari, toque em Compartilhar → Adicionar à Tela de Início.': 'In Safari, tap Share → Add to Home Screen.',
    'Abra o site pelo novo ícone na Tela de Início.': 'Open the site from the new Home Screen icon.',
    'Abra Notificações e integrações e toque em Ativar neste dispositivo nesta coluna.': 'Open Notifications and integrations, then tap Enable on this device in this column.',
    'Toque em Permitir; depois, em Enviar teste.': 'Tap Allow, then Send test.',
    'Aplicativo local com sons de alerta e repetição.': 'Local application with repeating alert sounds.',
    'Clique em Baixar cliente Windows 10/11.': 'Click Download Windows 10/11 client.',
    'Execute o arquivo baixado.': 'Run the downloaded file.',
    'O aplicativo inicia minimizado na bandeja do sistema e emite os alertas sonoros automaticamente.': 'The app starts minimized in the system tray and plays notification sounds automatically.',
    'Indisponível. Vote para demonstrar interesse nesta função.': 'Unavailable. Vote to show interest in this feature.',
    'Transforme sua visão com design e integrações de IA sob medida.': 'Bring your vision to life with custom AI design & integrations.',
    'Serviços premium para transformar processos e conhecimento em sistemas AI-first, com design, integrações e desenvolvimento sob medida.': 'Premium services that turn business processes and knowledge into AI-first systems, with custom design, integrations and development.',
    'Iniciar projeto': 'Start a project',
    'Design de sistemas AI-first': 'AI-first system design',
    'Software sob medida': 'Custom software development',
    'RAG e GraphRAG': 'RAG & GraphRAG',
    'Integrações de APIs e sistemas': 'API & system integrations',
    'Arquitetura de conhecimento': 'Knowledge architecture',
    'Automações de processos com IA': 'AI workflow automation',
    'Interfaces e experiências digitais': 'Digital interfaces & experiences',
    'Agentes de IA personalizados': 'Custom AI agents',
    'Consultoria e implementação de IA': 'AI consulting & implementation',
    'Carregando votos…': 'Loading votes…', 'Vote no cliente macOS': 'Vote for the macOS client',
    'Deixe seu e-mail para registrar seu voto.': 'Enter your email to register your vote.',
    'Seu e-mail será usado para registrar seu interesse no cliente macOS.': 'Your email will be used to register your interest in the macOS client.',
    'Confirmar voto': 'Confirm vote',
    'Receba novos alertas neste dispositivo. O som do Web Push depende das configurações do aparelho. Para os três sons com repetição a cada minuto, use o cliente Windows.': 'Receive new alerts on this device. Web Push sound depends on device settings. For all three sounds repeated every minute, use the Windows client.',
    'Ativar neste dispositivo': 'Enable on this device', 'Enviar teste': 'Send test',
    'Desativar neste dispositivo': 'Disable on this device',
    'No iPhone/iPad (iOS 16.4 ou superior): Compartilhar → Adicionar à Tela de Início. Abra pelo ícone e ative as notificações aqui.': 'On iPhone/iPad (iOS 16.4 or later): Share → Add to Home Screen. Open the icon and enable notifications here.',
    'Ativo neste dispositivo, inclusive com o site fechado.': 'Enabled on this device, including when the site is closed.',
    'Ativo neste dispositivo. Use “Enviar teste” para verificar a entrega com o site fechado.': 'Enabled on this device. Use “Send test” to check delivery with the site closed.',
    'Notificações desativadas neste dispositivo.': 'Notifications disabled on this device.',
    'Teste colocado na fila. A entrega depende da conexão e das permissões do aparelho.': 'Test queued. Delivery depends on the device connection and permissions.',
    'Web Push indisponível neste navegador. No Windows, você também pode usar o cliente portátil.': 'Web Push is unavailable in this browser. On Windows, you can also use the portable client.',
    'Web Push temporariamente indisponível no servidor.': 'Web Push is temporarily unavailable on the server.',
    'Não foi possível verificar as notificações. Recarregue a página para tentar novamente.': 'Could not check notifications. Reload the page to try again.',
    'Baixar cliente Windows 10/11': 'Download Windows 10/11 client', 'Arquivo de verificação do binário | SHA-256': 'Safe binary verification file | SHA-256',
    'Monitoramento por sistema operacional': 'Monitoring by operating system',
    'Requisições Globais por Sistema Operacional: HTTP/HTTPS': 'Global HTTP/HTTPS requests by operating system',
    'Ajuda sobre requisições por sistema operacional': 'Help with requests by operating system',
    'Atividade relativa à mediana: aguardando dados': 'Activity relative to median: awaiting data',
    'OS total': 'Total OS', 'Episódios desde a ativação': 'Episodes since activation',
    'OS não verificados': 'Unverified OS alerts', 'Ver alertas': 'View alerts',
    'Alertas por sistema operacional': 'Operating system alerts', 'Fechar detalhes de OS': 'Close OS details',
    'Fechar': 'Close', 'Atualizar': 'Refresh', 'Carregar mais': 'Load more', 'Verifiquei': 'Mark as reviewed',
    'Referência e critérios dos alertas': 'Alert reference and criteria',
    'Atividade relativa à mediana: escala de 0 a 100 pontos, não porcentagem de usuários ou de requisições. 50 = tráfego igual à mediana; abaixo de 50 = menos requisições; acima de 50 = mais requisições. Pontos = 100 × atual ÷ (atual + mediana). Zero exige tráfego realmente zerado; 100 é o limite teórico da escala. Dados indisponíveis aparecem como “—”.': 'Activity relative to the median uses a 0–100 point scale, not a percentage of users or requests. 50 means traffic equals the median; below 50 means fewer requests; above 50 means more. Points = 100 × current ÷ (current + median). Zero requires genuinely zero traffic; 100 is the theoretical limit. Unavailable data is shown as “—”.',
    'Cores do arco: primeiro segmento (0–10) vermelho; segundo e terceiro (10–30) laranja; quarto e quinto, até o limite fracionado do verde, amarelo. O início do verde mantém a referência do pico histórico de queda de cada sistema. As faixas do arco são visuais; os estados e avisos sonoros mantêm os limites dos alertas abaixo.': 'Arc colors: first segment (0–10) red; second and third (10–30) orange; fourth and fifth, up to the fractional green boundary, yellow. Green begins at each system’s historical peak drop. Arc bands are visual; alert states and sounds retain the thresholds below.',
    'Os dados são requisições web globais classificadas como humanas pela Cloudflare, normalizadas na mesma consulta. Não são contagens de usuários ou dispositivos. Os valores atuais e as medianas estão discriminados nos critérios abaixo.': 'The data represents global web requests classified as human by Cloudflare, normalized within the same query. These are not user or device counts. Current values and medians are shown in the criteria below.',
    'Queda = (mediana − atual) ÷ mediana × 100. A mediana usa a mesma hora UTC e dia da semana das quatro semanas anteriores. Abaixo de 11%: Normal; de 11% a menos de 22%: Atenção; a partir de 22%: Crítico. O pico histórico é mostrado como referência visual do medidor e não dispara o estado Atenção. A última hora avaliada para calibrar os limites começa em 26/11/2026 às 16h UTC. Cada episódio pode ter dois avisos sonoros, mas conta uma vez no total.': 'Drop = (median − current) ÷ median × 100. The median uses the same UTC hour and weekday in the preceding four weeks. Below 11%: Normal; from 11% to under 22%: Caution; at 22% or higher: Critical. The historical peak is shown as a visual gauge reference and does not trigger Caution. The last hour used to calibrate thresholds starts on November 26, 2026 at 16:00 UTC. Each episode may produce two sounds but counts once in the total.',
    'Incidentes globais': 'Global incidents', 'Ajuda sobre OUTAGES Monitor': 'Help with OUTAGES Monitor',
    'Resumo de outages': 'Outage summary', 'Início registrado pela fonte': 'Start recorded by the source',
    'OUTAGES Ativos': 'Active outages', 'Na última consulta à Cloudflare': 'In the latest Cloudflare query',
    'Outages · total': 'Outages · total', 'Desde a ativação': 'Since activation', 'Não verificados': 'Unverified',
    'Outages e anomalias identificados': 'Identified outages and anomalies', 'Fechar detalhes dos eventos': 'Close event details',
    'Histórico de outages e anomalias coletados.': 'History of collected outages and anomalies.',
    'Reconhecer e silenciar os alertas pendentes': 'Acknowledge and silence pending alerts',
    'Incidências ao longo do tempo': 'Incidents over time', 'Ajuda sobre incidências ao longo do tempo': 'Help with incidents over time',
    'Eixo X: tempo · Eixo Y: quantidade de eventos iniciados': 'X axis: time · Y axis: number of events started',
    'Anomalias': 'Anomalies', 'Interrupções': 'Outages', 'Período do gráfico': 'Chart period',
    '7 dias': '7 days', '30 dias': '30 days', '90 dias': '90 days', '6 meses': '6 months', '1 ano': '1 year',
    'Gráfico temporal de anomalias e interrupções; arraste o gráfico para navegar no tempo, o eixo X para ajustar o tempo e o eixo Y para ajustar de 9 a 50 incidências; expansão automática acima de 50; duplo clique restaura; teclado: setas, mais, menos e Home': 'Time chart of anomalies and outages; drag the chart to navigate, the X axis to zoom time and the Y axis to adjust from 9 to 50 incidents; automatic expansion above 50; double-click to reset; keyboard: arrows, plus, minus and Home',
    'Arraste Y: 9 a 50; acima, escala automática. Zero não comprova ausência de problemas.': 'Drag Y: 9 to 50; above that, the scale expands automatically. Zero does not prove absence of problems.',
    'Atividade por continente': 'Activity by continent', 'Atividade por país': 'Activity by country',
    'Período dos gráficos por continente': 'Continent chart period', '1 hora': '1 hour', '4 horas': '4 hours', '8 horas': '8 hours', '12 horas': '12 hours', '1 dia': '1 day', '1 semana': '1 week', '1 mês': '1 month', '3 meses': '3 months',
    'Tráfego total observado na rede Cloudflare': 'Total traffic observed on the Cloudflare network', '(volume relativo de dados)': '(relative data volume)', 'Ajuda sobre volume relativo de dados': 'Help with relative data volume',
    'Volume relativo de dados por continente; arraste o gráfico para navegar no tempo e o eixo X para ampliar ou compactar; duplo clique restaura; teclado: setas, mais, menos e Home': 'Relative data volume by continent; drag the chart to navigate and the X axis to zoom; double-click to reset; keyboard: arrows, plus, minus and Home',
    'Requisições HTTP/HTTPS classificadas como provavelmente humanas pela Cloudflare': 'HTTP/HTTPS requests classified by Cloudflare as likely human', '(requisições classificadas)': '(classified requests)', 'Ajuda sobre requisições classificadas': 'Help with classified requests',
    'Requisições por continente; arraste o gráfico para navegar no tempo e o eixo X para ampliar ou compactar; duplo clique restaura; teclado: setas, mais, menos e Home': 'Requests by continent; drag the chart to navigate and the X axis to zoom; double-click to reset; keyboard: arrows, plus, minus and Home',
    'Mostrar ou ocultar continentes': 'Show or hide continents',
    'Cada ponto usa a mediana da mesma hora UTC nos 30 dias anteriores. Dados horários; ausências geram lacunas. Selecione a legenda para mostrar ou ocultar continentes. Arraste o gráfico para navegar no histórico disponível de até um ano; arraste o eixo X para ampliar ou compactar o tempo. Duplo clique restaura o período selecionado.': 'Each point uses the median for the same UTC hour over the previous 30 days. Hourly data; missing values produce gaps. Select the legend to show or hide continents. Drag the chart to navigate up to one year of available history; drag the X axis to zoom. Double-click to reset the selected period.',
    '50 = mediana (30d) · arraste: gráfico ↔ tempo · eixo X ↔ zoom': '50 = median (30d) · drag: chart ↔ time · X axis ↔ zoom',
    'Variação de tráfego por país em requisições HTTP': 'HTTP request traffic variation by country', 'Ajuda sobre variação de tráfego por país': 'Help with traffic variation by country',
    'Radar regional · Ásia-Pacífico': 'Asia-Pacific regional radar',
    'Ilhas Remotas Pacífico': 'Remote Pacific Islands',
    'Reconhecer alertas das ilhas': 'Acknowledge island alerts',
    'Alerta coletivo quando três ou mais ilhas estiverem em desvio no mesmo intervalo.': 'A collective alert is raised when three or more islands deviate in the same interval.',
    'China · Índia · Austrália · Nova Zelândia · Japão': 'China · India · Australia · New Zealand · Japan',
    'Guam · Fiji · Nova Caledônia · Ilhas Salomão · Samoa · Kiribati': 'Guam · Fiji · New Caledonia · Solomon Islands · Samoa · Kiribati',
    'A coleta e os alertas regionais são compartilhados com o card Ásia-Pacífico.': 'Regional data collection and alerts are shared with the Asia-Pacific card.',
    'China · Índia · Austrália · Nova Zelândia · Japão · Guam · Fiji · Nova Caledônia · Ilhas Salomão · Samoa · Kiribati': 'China · India · Australia · New Zealand · Japan · Guam · Fiji · New Caledonia · Solomon Islands · Samoa · Kiribati',
    'Aguardando a primeira coleta regional': 'Awaiting the first regional collection',
    'Localidade': 'Location', 'HTTP/HTTPS · índice / variação': 'HTTP/HTTPS · index / variation',
    'NetFlows · índice / variação': 'NetFlows · index / variation',
    'RIPEstat · prefixos BGP / variação': 'RIPEstat · BGP prefixes / variation', 'Sinal': 'Signal',
    'Aguardando coleta regional': 'Awaiting regional data', 'Aguardando dados das fontes regionais.': 'Waiting for regional source data.',
    'Reconhecer alertas regionais': 'Acknowledge regional alerts',
    'Índice HTTP/NetFlows: 50 = mediana. RIPEstat mostra o total de prefixos IPv4+IPv6 vistos no RIPE RIS; os dados de 5 min são consolidados em janelas de 15 min e consultados a cada 30 min. Alertas usam queda acima do P99 histórico (piso de 5%) e persistência em 2 de 3 intervalos; proxies territoriais estão identificados.': 'HTTP/NetFlows index: 50 = median. RIPEstat shows total IPv4+IPv6 prefixes visible in RIPE RIS; 5-minute data is rolled into 15-minute windows and polled every 30 minutes. Alerts use drops above historical P99 (5% floor) persisting in 2 of 3 intervals; territory-level proxies are identified.',
    'Média de referência': 'Reference average', 'Ajuda sobre média de referência': 'Help with reference average',
    'Participação atual': 'Current share', 'Ajuda sobre participação atual': 'Help with current share',
    'Variação': 'Variation', 'Ajuda sobre variação': 'Help with variation', 'Ajuda sobre status': 'Help with status',
    'Legenda da variação e do status': 'Variation and status legend', 'Relevante': 'Relevant', 'Atenção': 'Caution', 'Crítico': 'Critical', 'Sem dados': 'No data',
    'Histórico das verificações': 'Collection history', 'Ajuda sobre histórico das verificações': 'Help with collection history',
    'Últimos 20 ciclos gravados no SQLite': 'Last 20 cycles stored in SQLite', 'Coleta': 'Collection', 'Estado': 'State', 'Consultas API': 'API requests', 'Regiões': 'Regions', 'Erros': 'Errors',
    'Cloudflare Radar · estimativas de cobertura: Cloudflare está em 46,6% dos 1.000 sites mais acessados (W3Techs, set/2026); sua rede transporta cerca de 20% do tráfego HTTP/HTTPS global.': 'Cloudflare Radar · coverage estimates: Cloudflare is used by 46.6% of the top 1,000 sites (W3Techs, Sep 2026); its network carries about 20% of global HTTP/HTTPS web traffic.',
    'Data e hora do último ciclo de coleta registrado no sistema': 'Date and time of the last recorded collection cycle',
    'ID': 'ID', 'Início': 'Start', 'Encerramento na fonte': 'End reported by source', 'Estado na fonte': 'Source status',
    'Descrição': 'Description', 'Causa / tipo': 'Cause / type', 'Redes (ASN)': 'Networks (ASN)',
    'Fontes de tráfego': 'Traffic sources', 'Outage vinculado': 'Linked outage', 'Verificação local': 'Local review',
    'Alerta emitido': 'Alert issued', 'Última observação': 'Last observation', 'Episódio': 'Episode',
    'Início / detecção': 'Start / detection', 'Encerramento': 'End', 'Maior nível registrado': 'Highest recorded level',
    'Emitido / verificado': 'Issued / reviewed', 'Hora medida': 'Measured hour', 'Queda vs. mediana': 'Drop vs. median',
    'Índice atual / mediana': 'Current index / median', 'Controle': 'Reference', 'Amostras de controle': 'Reference samples',
    'Atualização da fonte': 'Source updated', 'Medição do disparo': 'Trigger measurement',
    'Todos os dados registrados': 'All recorded data', 'Abrir referência fornecida pela fonte': 'Open reference provided by source',
    'Dados completos da fonte não foram armazenados para este registro.': 'Complete source data was not stored for this record.'
  };
  const helpEnglish = {
    'country-reference': ['Reference average', 'The country’s percentage share of global HTTP/HTTPS requests observed by Cloudflare over approximately 90 days. It is the share of the cumulative total, not an arithmetic average of hourly percentages. It determines the top 30 countries and is not the individual median used to calculate variation.'],
    'country-current': ['Current share', 'The country’s percentage share of global HTTP/HTTPS requests observed by Cloudflare in the latest available complete hour. A lower share may result from traffic increasing elsewhere even if traffic in the country remains stable.'],
    'country-variation': ['Individual traffic variation', 'Compares the country’s current request volume with the median of equivalent hours and weekdays over the previous 90 days. Formula: (current traffic − historical median) ÷ historical median × 100. It does not use the difference between global shares. ▲ means increase, ▼ decrease and ▸ stable. Color indicates severity, not direction.'],
    'country-status': ['Status and severity levels', 'Normal (gray variation): traffic is within the historical drop threshold, including increases. Relevant (yellow): drop above the 99th percentile of individual historical drops, with a minimum threshold of 5%. Critical (red): drop at or above the relevant threshold multiplied by 1.20, capped at 100%. No data: no valid, current measurement.'],
    countries: ['Traffic variation by country (HTTP/HTTPS)', 'HTTP/HTTPS requests observed by Cloudflare, not bytes or the entire internet. Reference average is the share of global requests over the previous 90 days and determines the top 30 ranking. Current share is the global share in the latest published complete hour. Variation compares individual traffic in that hour with the median of the same weekday and hour over the preceding 90 days, on a common scale; it is not the difference between shares. Normal: below the historical drop threshold. Relevant: drop above the 99th percentile of historical drops, minimum 5%. Critical: drop 20% above the relevant threshold, capped at 100%. Triangles show direction; colors indicate severity. Increases do not trigger drop alerts. Collection runs every 15 minutes with hourly data in batches of up to 15 countries. Dashes and gray dots indicate missing or unavailable data.'],
    netflows: ['NetFlows: relative data volume', 'Measures bytes transferred over Cloudflare’s network across its services. Each line represents a continent. The 0–100 scale compares the measured hour with the median for the same UTC hour during the preceding 30 days: 50 is typical, below 50 indicates a drop and above 50 an increase. It is not a percentage of global traffic. Gaps indicate unavailable data.'],
    http: ['HTTP/HTTPS: classified requests', 'Measures web requests classified by Cloudflare as likely human, excluding automated requests. Each continent is compared with the median for the same UTC hour during the preceding 30 days. 50 means typical activity; lower values indicate a decrease and higher values an increase. This relative index is not a count of people or all requests.'],
    os: ['Monitoring by operating system', 'Windows, macOS, Linux, iOS and Android: global web requests classified as human. Each indicator compares the latest complete hour with the median for the same hour and weekday over the previous four weeks. 50 is the normal reference; below and above indicate a decrease or increase. The current drop sets the state using the limits shown on each card: below 11% is Normal, from 11% to under 22% is Caution, and 22% or more is Critical. The historical peak is a visual reference only and does not trigger alerts. The counter shows recorded episodes.'],
    outages: ['OUTAGES Monitor', 'Combines traffic anomalies and outages observed by Cloudflare. OUTAGES · 24h counts new anomalies in the 24-hour data reference window. Active outages sums active outages and anomalies without duplicating anomalies linked to active outages. Outages · total counts outage alerts since activation. View alerts opens the details and history. This does not represent all internet outages.'],
    incidents: ['Incidents over time', 'Distinct events recorded by Cloudflare, grouped by start date, with up to 365 days of history. Green: anomalies; orange: outages. Drag the chart to navigate and the X axis to adjust time. Drag the Y axis to adjust from 9 to 50 incidents, with one line per incident; peaks above 50 automatically expand the scale. Up/down arrows also adjust Y; double-click or Home resets. The average summarizes the selected period. Zero indicates no records, not proven absence of problems.'],
    history: ['Collection history', 'Shows the last 20 collection cycles stored in SQLite. Collection: date and time. State: OK, partial or unavailable. API requests: number of requests made. Regions: continents with data available for both sources. Errors: number of failures recorded in the cycle.']
  };
  function t(text) { return english ? (dictionary[text] || text) : text; }
  function help(key, fallback) { return english ? (helpEnglish[key] || fallback) : fallback; }
  function apply() {
    document.documentElement.lang = english ? 'en-US' : 'pt-BR';
    if (!english) return;
    const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
    const nodes = [];
    while (walker.nextNode()) nodes.push(walker.currentNode);
    for (const node of nodes) {
      if (node.parentElement?.closest('script,style')) continue;
      const raw = node.nodeValue, trimmed = raw.trim(), translated = t(trimmed);
      if (translated !== trimmed) node.nodeValue = raw.replace(trimmed, translated);
    }
    for (const element of document.querySelectorAll('[aria-label],[title]')) {
      for (const attr of ['aria-label', 'title']) {
        const value = element.getAttribute(attr);
        if (value) element.setAttribute(attr, t(value));
      }
    }
    document.title = t(document.title);
  }
  const cardsStateKey = 'blackout-radar-language-cards';
  const expandableCards = () => Array.from(document.querySelectorAll('details')).filter(card => !card.closest('dialog'));
  function restoreExpandedCards() {
    try {
      const value = root.sessionStorage?.getItem(cardsStateKey);
      root.sessionStorage?.removeItem(cardsStateKey);
      if (!value) return;
      const state = JSON.parse(value);
      if (state.path !== new URL(root.location.href).pathname || !Array.isArray(state.open)) return;
      expandableCards().forEach((card, index) => {
        if (card.id !== 'notification-settings' && typeof state.open[index] === 'boolean') card.open = state.open[index];
      });
    } catch (_) { /* Language switching still works if session storage is unavailable. */ }
  }
  function switchLanguage(language) {
    const url = new URL(root.location.href);
    try {
      root.sessionStorage?.setItem(cardsStateKey, JSON.stringify({path: url.pathname, open: expandableCards().map(card => card.open)}));
    } catch (_) { /* Storage restrictions must not prevent navigation. */ }
    if (language === 'en') url.searchParams.set('lang', 'en');
    else url.searchParams.delete('lang');
    root.location.assign(url.href);
  }
  root.RadarI18n = {english, t, help, apply, switchLanguage, restoreExpandedCards};
})(window);
