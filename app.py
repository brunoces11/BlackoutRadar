"""Simulador local; consultas de mercado ocorrem apenas por botões explícitos."""
from datetime import datetime, timedelta, timezone
import csv
from decimal import Decimal
import math
from pathlib import Path

import pandas as pd
import streamlit as st

from instrumentos_deribit import ler_cadastro
from mercado_deribit import (atualizar_cadastro, coletar_resumo_agregado, selecionar_resumo,
                             coletar_livro, obter_metadados)
from motor import cenario_put_inversa
from posicao_put import comprar_put, resultado_put
from referencia_btc import calcular_referencia
from referencia_horaria_btc import calcular_referencia_horaria, avaliar_horario
from avaliacao_referencia_btc import avaliar, TREINO
from experimento_contextos_btc import avaliar_experimento
from snapshots_opcoes import salvar_snapshots
from coletar_dados import atualizar_precos_diarios
from coletar_horario_deribit import atualizar_horario

UTC = timezone.utc


def puts_elegiveis(cadastro, agora):
    """Recalcula elegibilidade e validade do cadastro a cada execução da tela."""
    if (cadastro.estado != 'atual' or cadastro.coletado_em is None
            or not timedelta(0) <= agora - cadastro.coletado_em <= timedelta(hours=24)):
        return ()
    return tuple(x for x in cadastro.elegiveis
                 if x in cadastro.instrumentos and x.ativo_registrado and x.vencimento_utc > agora)


def livro_utilizavel(item, coletado, meta, observacao, agora):
    """Livro e metadados devem ser recentes e indicar mercado aberto."""
    return (item.ativo_registrado and item.vencimento_utc > agora
            and timedelta(0) <= agora - coletado <= timedelta(minutes=5)
            and timedelta(0) <= agora - observacao.instante_origem <= timedelta(minutes=5)
            and meta.get('state') == 'open' and observacao.valores.get('state') == 'open')


def aplicar_observacao(nome, indice_contrato):
    """Copia campos disponíveis e converte quantidade apenas para contrato de 1 BTC."""
    item, coletado, meta, observacao = st.session_state.mercado[nome]
    agora = datetime.now(UTC)
    if (nome not in {x.nome for x in puts_elegiveis(st.session_state.cadastro, agora)}
            or not livro_utilizavel(item, coletado, meta, observacao, agora)):
        st.session_state.aviso_observacao = 'Contrato ou livro não está elegível e aberto com dados atuais; atualize antes de aplicar.'
        return
    valores = observacao.valores
    indice = valores.get('indice_usd')
    iv = valores.get('iv_percentual')
    if indice is not None and indice > 0:
        st.session_state.indice_inicial_ui = float(indice)
    else:
        st.session_state.indice_inicial_ui = None
    if iv is not None and 0 <= iv <= 1000:
        st.session_state.iv_inicial_ui = float(iv)
        st.session_state.iv_saida_ui = float(iv)
    else:
        st.session_state.iv_inicial_ui = None
        st.session_state.iv_saida_ui = None
    if meta.get('contract_size') is not None:
        st.session_state[f'tam{indice_contrato}'] = float(meta['contract_size'])
    else:
        st.session_state[f'tam{indice_contrato}'] = None
    if meta.get('contract_size') == 1 and meta.get('min_trade_amount') is not None:
        st.session_state[f'min{indice_contrato}'] = float(meta['min_trade_amount'])
        st.session_state[f'inc{indice_contrato}'] = float(meta['min_trade_amount'])
    else:
        st.session_state[f'min{indice_contrato}'] = None
        st.session_state[f'inc{indice_contrato}'] = None
    st.session_state.aviso_observacao = 'Dados disponíveis aplicados. Informe o forward separadamente; o motor aceita apenas contrato de 1 BTC.'


def area_projecao():
    """Operações históricas explícitas e isoladas do cálculo do simulador."""
    st.subheader('Projeção complementar do BTC-PERPETUAL')
    st.caption('Referência empírica histórica, sem previsão direcional; não são probabilidades implícitas de opções.')
    resolucao = st.selectbox('Resolução da projeção', ['Diária — 10 dias', 'Horária — 240 horas'])
    diaria = resolucao.startswith('Diária')
    caminho = Path(__file__).with_name('btc_ohlc_deribit_puro.csv' if diaria else 'btc_ohlc_deribit_1h.csv')
    if st.button('Atualizar dados da resolução selecionada'):
        try:
            agora_ms = int(datetime.now(UTC).timestamp() * 1000)
            if diaria:
                quantidade = atualizar_precos_diarios(caminho, agora_ms)
            else:
                inicio_ms = int(datetime(2018, 8, 14, 10, tzinfo=UTC).timestamp() * 1000)
                if caminho.exists():
                    with caminho.open(encoding='utf-8-sig', newline='') as arquivo:
                        primeira = next(csv.DictReader(arquivo), None)
                    if primeira is None:
                        raise ValueError('Série horária existente vazia')
                    inicio_ms = int(primeira['timestamp_ms'])
                quantidade = atualizar_horario(caminho, inicio_ms, agora_ms)
            st.session_state.pop('projecao_btc', None)
            st.session_state.pop('avaliacao_btc', None)
            st.success(f'Dados atualizados: {quantidade} registros em {caminho.name}. Calibre e avalie novamente.')
        except (ValueError, OSError, RuntimeError, KeyError, OverflowError) as exc:
            st.error(f'Atualização indisponível: {exc}. Dados previamente publicados permanecem disponíveis.')
    if st.button('Calibrar projeção com dados locais'):
        # Resultados antigos não devem sobreviver a uma tentativa malsucedida.
        st.session_state.pop('projecao_btc', None)
        try:
            corte = datetime.now(UTC)
            ref = (calcular_referencia(caminho, TREINO, corte, 10) if diaria else
                   calcular_referencia_horaria(caminho, TREINO, corte, 240))
            dados = vars(ref) if diaria else ref
            stat = caminho.stat()
            st.session_state.projecao_btc = (resolucao, dados, (stat.st_mtime_ns, stat.st_size))
        except (ValueError, OSError, OverflowError) as exc:
            st.error(f'Projeção indisponível: {exc}. O simulador continua independente.')
    if st.button('Avaliar desempenho histórico'):
        st.session_state.pop('avaliacao_btc', None)
        try:
            resultado = avaliar(caminho) if diaria else avaliar_horario(caminho)
            experimento = avaliar_experimento(caminho) if diaria else None
            stat = caminho.stat()
            st.session_state.avaliacao_btc = (resolucao, resultado, experimento, (stat.st_mtime_ns, stat.st_size))
        except (ValueError, OSError, OverflowError) as exc:
            st.error(f'Avaliação indisponível: {exc}.')
    try:
        stat = caminho.stat()
        assinatura = (stat.st_mtime_ns, stat.st_size)
    except OSError:
        assinatura = None
    aval = st.session_state.get('avaliacao_btc')
    if aval and aval[0] == resolucao:
        if assinatura != aval[3]:
            st.warning('Dados alterados ou indisponíveis desde a avaliação; execute-a novamente.')
        else:
            _, resultado, experimento, _ = aval
            st.write(f'Avaliação temporal congelada — treino até {resultado["treino_ultimo_fim"]}; amostra de treino: {resultado["n_treino"]}.')
            for nome, chave in [('Seleção', 'selecao'), ('Teste final', 'teste_final')]:
                m = resultado[chave]
                st.write(f'{nome}: n={m["n"]}; {m["primeiro"]} a {m["ultimo_fim"]}; MAE centro USD {m["mae_centro_usd"]:,.2f}; MAE mediana histórica USD {m["mae_mediana_usd"]:,.2f}; acerto direcional {m["direcao_centro"]:.1%}; cobertura {m["cobertura"]:.1%}; largura USD {m["largura_media_usd"]:,.2f}; interval score USD {m["interval_score_usd"]:,.2f}.')
            st.caption(resultado['limitacoes'])
            if experimento:
                st.write(f'Experimento de contextos: {experimento["decisao"]}. Critério: {experimento["criterio"]}.')
                if experimento['decisao'].startswith('manter experimental'):
                    st.warning('O experimento não superou a referência segundo o critério conjunto pré-definido; a referência permanece padrão.')
                for nome, chave in [('Seleção', 'selecao'), ('Teste final', 'teste_final')]:
                    m = experimento[chave]
                    st.write(f'{nome} experimental: n={m["n"]}; MAE USD {m["mae_centro_usd"]:,.2f}; cobertura {m["cobertura"]:.1%}; interval score USD {m["interval_score_usd"]:,.2f}.')
                st.caption(experimento['limitacoes'])
            else:
                st.caption('O experimento de contextos foi avaliado na resolução diária; referência horária mantida como padrão.')
    salvo = st.session_state.get('projecao_btc')
    if not salvo or salvo[0] != resolucao:
        st.info('Calibre explicitamente para consultar faixas com os dados locais.')
        return
    _, ref, fonte_assinatura = salvo
    if assinatura != fonte_assinatura:
        st.warning('Dados alterados ou indisponíveis desde a calibração; calibre novamente.')
        return
    horizonte = timedelta(days=10) if diaria else timedelta(hours=240)
    destino = ref['referencia_utc'] + horizonte
    st.write(f'Fonte: {ref["origem"]}; resolução: {ref["resolucao"]}; horizonte: {"10 dias" if diaria else "240 horas"}.')
    st.write(f'Preço de referência: USD {ref["preco_referencia_usd"]:,.2f} em {ref["referencia_utc"].isoformat()}; horizonte termina em {destino.isoformat()}; amostra: {ref["tamanho_amostra"]} retornos.')
    st.write('Faixas históricas:', {f'quantil {q:.0%}': f'USD {v:,.2f}' for q, v in ref['quantis']})
    avisos = list(ref['avisos'])
    if datetime.now(UTC) - ref['referencia_utc'] >= (timedelta(days=1) if diaria else timedelta(hours=1)) and not any('defasada' in a for a in avisos):
        avisos.append('Referência defasada: falta pelo menos um fechamento na resolução selecionada.')
    for aviso in avisos:
        st.warning(aviso)
    escolha = st.selectbox('Faixa do perpétuo para cenário', list(range(len(ref['quantis']))),
                           format_func=lambda i: f'Quantil {ref["quantis"][i][0]:.0%} — USD {ref["quantis"][i][1]:,.2f}')
    diferenca = st.number_input('Hipótese explícita: índice menos perpétuo (USD)', value=None, format='%.2f',
                                help='Valor assinado em USD para converter o preço projetado do perpétuo em hipótese de índice.')
    if st.button('Enviar cenário e horário ao simulador'):
        if diferenca is None or not math.isfinite(diferenca):
            st.error('Informe explicitamente a diferença índice menos perpétuo, inclusive zero quando for a hipótese.')
        elif any('defasada' in a for a in avisos):
            st.error('Referência defasada; atualize a base e calibre novamente antes de transferir.')
        else:
            indice_cenario = ref['quantis'][escolha][1] + diferenca
            if not math.isfinite(indice_cenario) or indice_cenario <= 0:
                st.error('A hipótese resulta em índice inválido; ajuste a diferença.')
            else:
                st.session_state.indice_saida_ui = float(indice_cenario)
                st.session_state.saida_ui = destino.isoformat()
                st.session_state.ajuste_indice_ui = 100
                st.success(f'Cenário enviado: índice = perpétuo USD {ref["quantis"][escolha][1]:,.2f} + diferença USD {diferenca:,.2f}. Revenda em {destino.isoformat()}.')


def instante(texto):
    """Aceita apenas horários expressamente identificados como UTC."""
    try:
        valor = datetime.fromisoformat(texto.strip().replace('Z', '+00:00'))
        if valor.tzinfo is None or valor.utcoffset().total_seconds() != 0:
            raise ValueError
        return valor.astimezone(UTC)
    except (ValueError, AttributeError):
        raise ValueError('Informe data e hora com fuso UTC, por exemplo 2027-01-01T08:00:00+00:00.') from None


def simular(dados, contrato):
    """Adapta entradas da tela aos contratos dos motores, sem acessar rede."""
    inicio, saida, fim = dados['inicio'], dados['saida'], contrato['vencimento']
    indice, forward, indice_saida = (float(dados[k]) for k in ('indice', 'forward', 'indice_saida'))
    strike = float(contrato['strike'])
    c = cenario_put_inversa(indice_inicial_usd=indice, forward_inicial_usd=forward,
        indice_cenario_usd=indice_saida, strike_usd=strike,
        iv_inicial_decimal=float(dados['iv_inicial']) / 100,
        iv_cenario_decimal=float(dados['iv_saida']) / 100,
        instante_inicial=inicio, instante_cenario=saida, vencimento=fim)
    preco_manual = contrato['preco']
    if preco_manual is not None and contrato.get('moeda_preco', 'BTC') == 'USD':
        preco_manual = Decimal(str(preco_manual)) / Decimal(str(indice))
    pos = comprar_put(orcamento=dados['orcamento'], moeda_orcamento=dados['moeda'],
        referencia_entrada_usd=str(indice), quantidade_minima=contrato['minimo'],
        incremento=contrato['incremento'], tamanho_contrato_btc=contrato['tamanho'],
        strike_usd=str(strike), instante_entrada=inicio, vencimento=fim,
        quantidade=contrato['quantidade'], preco_manual_btc=preco_manual,
        asks=contrato['asks'], taxa_entrada_btc_por_contrato=dados['taxa_entrada'])
    if saida == fim:
        resultado = resultado_put(pos, instante=saida, vencimento=fim, strike_usd=str(strike),
            preco_liquidacao_usd=str(indice_saida), taxa_saida_btc_por_contrato=dados['taxa_saida'])
    else:
        resultado = resultado_put(pos, cenario=c, taxa_saida_btc_por_contrato=dados['taxa_saida'])
    return c, pos, resultado


def main():
    st.set_page_config(page_title='Simulador de PUTs BTC', layout='wide')
    st.title('Simulador de PUTs inversas BTC')
    st.caption('Cenários hipotéticos, sem ordens. Valor teórico futuro não é bid nem execução garantida.')
    if 'cadastro' not in st.session_state:
        st.session_state.cadastro = ler_cadastro(Path(__file__).with_name('deribit_todos_contratos.csv'))
    if 'mercado' not in st.session_state:
        st.session_state.mercado = {}
    if 'resumo_agregado' not in st.session_state:
        st.session_state.resumo_agregado = None
    cadastro = st.session_state.cadastro
    st.write(f'Cadastro: {cadastro.estado}; coleta: {cadastro.coletado_em or "desconhecida"}.')
    if cadastro.coletado_em is None:
        st.caption('Cadastro local sem comprovação de atualidade ou estado ativo.')
    if cadastro.coletado_em is not None and datetime.now(UTC) - cadastro.coletado_em > timedelta(hours=24):
        st.warning('Cadastro em memória tem mais de 24 horas; atualize para verificar a elegibilidade.')
    if cadastro.erros:
        st.warning('; '.join(cadastro.erros))
    if st.button('Atualizar cadastro na Deribit'):
        try:
            st.session_state.cadastro = atualizar_cadastro()
            st.session_state.mercado = {}
            st.session_state.resumo_agregado = None
            cadastro = st.session_state.cadastro
            st.success(f'Cadastro obtido em {cadastro.coletado_em}; cotações anteriores descartadas.')
        except (ValueError, OSError) as exc:
            st.error(f'Atualização indisponível: {exc}. Entrada manual continua disponível.')
    if st.button('Atualizar resumo agregado de opções'):
        try:
            st.session_state.resumo_agregado = coletar_resumo_agregado()
            st.success('Resumo agregado em memória; selecione contratos para consultar os respectivos dados.')
        except (ValueError, OSError) as exc:
            st.session_state.resumo_agregado = None
            st.error(f'Resumo indisponível: {exc}. Entrada manual continua disponível.')
    area_projecao()
    st.subheader('Hipóteses comuns')
    st.caption('Índice BTC/USD, não perpétuo. Forward implícito mantém base contínua constante; ano de 365 dias. IV anual em percentual.')
    cols = st.columns(3)
    if 'instante_inicial' not in st.session_state:
        st.session_state.instante_inicial = datetime.now(UTC).replace(microsecond=0).isoformat()
    agora = st.session_state.instante_inicial
    inicio_texto = cols[0].text_input('Instante de entrada (UTC)', value=agora)
    saida_texto = cols[1].text_input('Instante de revenda (UTC)', value='', key='saida_ui')
    if st.session_state.get('aviso_observacao'):
        st.info(st.session_state.pop('aviso_observacao'))
    indice = cols[0].number_input('Índice inicial USD', min_value=0.0, value=None, key='indice_inicial_ui')
    forward = cols[1].number_input('Forward inicial USD', min_value=0.0, value=None)
    indice_saida = cols[2].number_input('Índice BTC no cenário USD', min_value=0.0, value=None, key='indice_saida_ui')
    if indice_saida is not None and indice_saida > 0:
        fator = st.slider('Ajuste do índice de cenário (%)', 10, 200, 100, key='ajuste_indice_ui')
        indice_saida *= fator / 100
        st.caption(f'Índice efetivo: USD {indice_saida:,.2f}')
    iv_inicial = cols[0].number_input('IV inicial (%)', min_value=0.0, max_value=1000.0, value=None, key='iv_inicial_ui')
    iv_saida = cols[1].number_input('IV no cenário (%)', min_value=0.0, max_value=1000.0, value=None, key='iv_saida_ui')
    moeda = cols[0].selectbox('Moeda do orçamento', ['USD', 'BTC'])
    orcamento = cols[1].number_input('Orçamento por contrato comparado', min_value=0.0, value=None, format='%.8f')
    taxa_entrada = cols[0].number_input('Taxa de entrada BTC por contrato (vazio = desconhecida)', min_value=0.0, value=None, format='%.8f')
    taxa_saida = cols[1].number_input('Taxa de saída BTC por contrato (vazio = desconhecida)', min_value=0.0, value=None, format='%.8f')
    st.caption('P&L BTC: valor de saída menos prêmio em BTC. P&L USD: cada fluxo convertido no índice do respectivo instante. Líquido só é calculado com ambas as taxas informadas; impostos, câmbio e spread futuro não são modelados.')
    total = st.number_input('Número de contratos a comparar', min_value=1, max_value=5, value=1)
    contratos = []
    for i in range(total):
        st.subheader(f'Contrato {i + 1}')
        modo = st.radio('Origem', ['Manual', 'Cadastro Deribit'], horizontal=True, key=f'modo{i}')
        item = None
        observacao = None
        metadados = None
        if modo == 'Cadastro Deribit':
            elegiveis = puts_elegiveis(cadastro, datetime.now(UTC))
            nomes = [x.nome for x in elegiveis]
            if not nomes:
                st.warning('Nenhuma PUT elegível em cadastro atual e verificado. Atualize ou use modo manual.')
            else:
                nome = st.selectbox('PUT', nomes, key=f'nome{i}')
                item = next(x for x in elegiveis if x.nome == nome)
                st.caption(f'Estado no cadastro: {cadastro.consultar(nome)}; ativo registrado: {item.ativo_registrado}. Dados antigos não garantem negociação.')
                resumo = None
                if st.session_state.resumo_agregado is not None:
                    try:
                        resumo = selecionar_resumo(nome, st.session_state.resumo_agregado)
                    except ValueError as exc:
                        st.warning(f'Resumo do contrato indisponível: {exc}.')
                if resumo:
                    idade_resumo = (datetime.now(UTC) - resumo.instante_origem).total_seconds()
                    st.write(f'Resumo: origem {resumo.instante_origem}; coletado {resumo.coletado_em}; idade {idade_resumo:.0f} s.')
                    st.write('Resumo observado:', {k: str(v) if v is not None else 'indisponível' for k, v in resumo.valores.items()})
                    if idade_resumo < 0 or idade_resumo > 300:
                        st.warning('Resumo obsoleto ou com horário futuro; consulte novamente.')
                if st.button('Consultar metadados e livro', key=f'consulta{i}'):
                    try:
                        instrumento, coletado, meta = obter_metadados(nome)
                        livro = coletar_livro(nome)
                        st.session_state.mercado[nome] = (instrumento, coletado, meta, livro)
                    except (ValueError, OSError) as exc:
                        st.session_state.mercado.pop(nome, None)
                        st.error(f'Consulta indisponível: {exc}. Use o modo manual.')
                dados_mercado = st.session_state.mercado.get(nome)
                if dados_mercado:
                    item, coletado, metadados, observacao = dados_mercado
                    idade = (datetime.now(UTC) - observacao.instante_origem).total_seconds()
                    st.write(f'Livro: origem {observacao.instante_origem}; coletado {observacao.coletado_em}; idade {idade:.0f} s. Metadados coletados {coletado}; estado {metadados["state"]}.')
                    st.write('Metadados observados:', {k: str(v) if v is not None else 'indisponível' for k, v in metadados.items()})
                    st.write('Índice, underlying, IV, bid, ask, volume e OI observados:', {k: str(v) if v is not None else 'indisponível' for k, v in observacao.valores.items() if k not in ('asks', 'bids')})
                    st.caption('Underlying só pode ser usado como forward após confirmação da convenção; consultas não são simultâneas. Livro observado não garante execução.')
                    if not livro_utilizavel(item, coletado, metadados, observacao, datetime.now(UTC)):
                        st.warning('Contrato ou livro não está aberto e atual; profundidade indisponível para simulação.')
                        observacao = None
                        if not item.ativo_registrado or item.vencimento_utc <= datetime.now(UTC):
                            item = None
                    if observacao is not None:
                        st.button('Aplicar dados observados', key=f'aplicar{i}',
                                  on_click=aplicar_observacao, args=(nome, i))
                        if st.button('Salvar snapshot observado', key=f'snapshot{i}'):
                            try:
                                quantidade_salva = salvar_snapshots([observacao], Path(__file__).with_name('opcoes_btc_snapshots.csv'))
                                st.success(f'Snapshot salvo; {quantidade_salva} observações no arquivo.')
                            except (ValueError, OSError) as exc:
                                st.error(f'Snapshot não salvo: {exc}')
        if modo == 'Cadastro Deribit':
            strike = float(item.strike_usd) if item else None
            fim_texto = item.vencimento_utc.isoformat() if item else ''
            st.write(f'Strike: {strike}; vencimento UTC: {fim_texto or "indisponível"}')
        else:
            strike = st.number_input('Strike USD', min_value=0.0, value=None, key=f'strike{i}')
            fim_texto = st.text_input('Vencimento UTC', value='', key=f'fim{i}')
        st.caption('Informe mínimo, incremento e tamanho verificados; os metadados observados aparecem acima quando disponíveis.')
        minimo = st.number_input('Quantidade mínima de contratos', min_value=0.0, value=None, format='%.8f', key=f'min{i}')
        incremento = st.number_input('Incremento de contratos', min_value=0.0, value=None, format='%.8f', key=f'inc{i}')
        tamanho = st.number_input('Tamanho do contrato em BTC', min_value=0.0, value=None, format='%.8f', key=f'tam{i}')
        quantidade = st.number_input('Quantidade desejada (vazio = máxima pelo orçamento)', min_value=0.0, value=None, format='%.8f', key=f'quant{i}')
        usar_livro = st.checkbox('Usar profundidade de asks observada', disabled=observacao is None, key=f'livro{i}')
        asks = observacao.valores['asks'] if usar_livro and observacao is not None else None
        moeda_preco = 'BTC'
        if asks is None:
            moeda_preco = st.selectbox('Moeda do prêmio manual', ['BTC', 'USD'], key=f'moeda_preco{i}')
            preco = st.number_input(f'Prêmio manual de compra {moeda_preco} por contrato', min_value=0.0, value=None, format='%.8f', key=f'preco{i}')
            if moeda_preco == 'USD':
                st.caption('O prêmio USD é convertido em BTC pelo índice inicial informado.')
        else:
            preco = None
        if asks is not None:
            st.write('Asks observados (BTC, contratos):', asks)
        contratos.append(dict(nome=item.nome if item else f'Manual {i+1}', strike=strike, fim_texto=fim_texto,
                              minimo=minimo, incremento=incremento, tamanho=tamanho, quantidade=quantidade, preco=preco, moeda_preco=moeda_preco, asks=asks))
    st.subheader('Resultados e comparação')
    try:
        obrigatorios = [indice, forward, indice_saida, iv_inicial, iv_saida, orcamento]
        if any(x is None for x in obrigatorios):
            st.info('Preencha as hipóteses comuns para simular.')
            return
        dados = dict(inicio=instante(inicio_texto), saida=instante(saida_texto), indice=indice,
                     forward=forward, indice_saida=indice_saida, iv_inicial=iv_inicial, iv_saida=iv_saida,
                     orcamento=orcamento, moeda=moeda, taxa_entrada=taxa_entrada, taxa_saida=taxa_saida)
        comparacao = []
        for contrato in contratos:
            if any(contrato[k] is None for k in ('strike', 'minimo', 'incremento', 'tamanho')) or (contrato['preco'] is None and contrato['asks'] is None):
                st.info(f'{contrato["nome"]}: preencha strike, vencimento, mínimo, incremento, tamanho e preço ou livro.')
                continue
            try:
                contrato['vencimento'] = instante(contrato['fim_texto'])
                c, p, r = simular(dados, contrato)
                comparacao.append({'Contrato': contrato['nome'], 'Quantidade': str(p.quantidade),
                    'Saldo': f'{p.saldo_orcamento} {p.moeda_orcamento}',
                    'Prêmio BTC': str(p.custo_premio_btc), 'Prêmio USD': str(r.custo_premio_usd),
                    'Valor bruto BTC': str(r.valor_bruto_btc), 'Valor bruto USD': str(r.valor_bruto_usd),
                    'P&L bruto BTC': str(r.pnl_bruto_btc), 'P&L bruto USD': str(r.pnl_fluxos_usd),
                    'P&L líquido BTC': str(r.pnl_liquido_btc) if r.pnl_liquido_btc is not None else 'indisponível',
                    'P&L líquido USD': str(r.pnl_liquido_usd) if r.pnl_liquido_usd is not None else 'indisponível',
                    'Retorno bruto BTC': str(r.retorno_bruto_btc), 'Retorno bruto USD': str(r.retorno_bruto_usd),
                    'Retorno líquido BTC': str(r.retorno_liquido_btc) if r.retorno_liquido_btc is not None else 'indisponível',
                    'Retorno líquido USD': str(r.retorno_liquido_usd) if r.retorno_liquido_usd is not None else 'indisponível',
                    'Liquidez insuficiente': p.liquidez_insuficiente})
                st.markdown(f'**{contrato["nome"]}** — {r.tipo}')
                st.write({'quantidade': str(p.quantidade), 'saldo': f'{p.saldo_orcamento} {p.moeda_orcamento}',
                          'prêmio BTC': str(p.custo_premio_btc), 'prêmio USD': str(r.custo_premio_usd),
                          'taxa entrada BTC': str(p.taxa_entrada_btc), 'taxa saída BTC': str(r.taxa_saida_btc),
                          'valor bruto BTC': str(r.valor_bruto_btc), 'valor bruto USD': str(r.valor_bruto_usd),
                          'P&L bruto BTC': str(r.pnl_bruto_btc), 'P&L bruto USD': str(r.pnl_fluxos_usd),
                          'P&L líquido BTC': str(r.pnl_liquido_btc), 'P&L líquido USD': str(r.pnl_liquido_usd),
                          'retorno bruto BTC': str(r.retorno_bruto_btc), 'retorno bruto USD': str(r.retorno_bruto_usd),
                          'retorno líquido BTC': str(r.retorno_liquido_btc), 'retorno líquido USD': str(r.retorno_liquido_usd),
                          'origem': p.origem_entrada, 'limite orçamento': p.limitada_por_orcamento,
                          'liquidez insuficiente': p.liquidez_insuficiente, 'níveis': str(p.niveis_executados)})
                st.caption(f'Forward cenário: {c.forward_cenario_usd:.2f} USD; base contínua anual: {c.base_continua_anual:.6f}; desconto: {c.desconto_cenario:.6f}. ' + ' '.join(r.observacoes))
                pontos = []
                for j in range(41):
                    preco_btc = indice_saida * (0.5 + j / 40)
                    linha = {'Índice BTC USD': preco_btc}
                    for deslocamento in (-10, 0, 10):
                        iv = min(1000.0, max(0.0, iv_saida + deslocamento))
                        ponto = cenario_put_inversa(indice_inicial_usd=float(indice),
                            forward_inicial_usd=float(forward), indice_cenario_usd=float(preco_btc),
                            strike_usd=float(contrato['strike']), iv_inicial_decimal=float(iv_inicial) / 100,
                            iv_cenario_decimal=iv / 100, instante_inicial=dados['inicio'],
                            instante_cenario=dados['saida'], vencimento=contrato['vencimento'])
                        linha[f'IV {iv:g}%'] = ponto.valor.btc
                    pontos.append(linha)
                st.line_chart(pd.DataFrame(pontos).set_index('Índice BTC USD'), y_label='PUT teórica BTC por contrato')
            except (ValueError, OverflowError) as exc:
                st.error(f'{contrato["nome"]}: {exc}')
        if comparacao:
            st.markdown('**Tabela comparativa**')
            st.dataframe(pd.DataFrame(comparacao), hide_index=True)
    except (ValueError, OverflowError) as exc:
        st.error(str(exc))


if __name__ == '__main__':
    main()
