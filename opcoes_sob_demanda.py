"""Consultas públicas de opções em memória, sem persistência de mercado."""
import asyncio
import json
import math
import re
import time
from datetime import datetime, time as hora, timedelta, timezone
from urllib.parse import urlencode
from urllib.request import urlopen
from zoneinfo import ZoneInfo
from threading import Lock

import websockets
from fastapi import WebSocketDisconnect

from coleta_opcoes import consultar_catalogo, consultar_resumos
from livros_opcoes import Livro, LivroInvalido
from motor import cenario_put_inversa, preco_call_inversa

_NOME = re.compile(r'BTC(?:_USDC)?-\d{1,2}[A-Z]{3}\d{2}-\d+(?:[d.]\d+)?-[PC]')
_cache_catalogo = (0.0, None, None)
_cache_ticker = (0.0, None)
_ticker_lock = Lock()
# Acquisition policy: two requests can each take up to 15 seconds. Reject
# references older than that budget or separated by more than one request.
PROJECAO_IDADE_MAX_MS = 30_000
PROJECAO_DESVIO_MAX_MS = 15_000
PROJECAO_RELOGIO_MAX_MS = 5_000


def nome_valido(nome):
    if not isinstance(nome, str) or not _NOME.fullmatch(nome):
        raise ValueError('Instrumento de opção BTC inválido')
    return nome


def publico(metodo, parametros, *, historico=False):
    permitidos = {'get_instrument', 'get_last_trades_by_instrument', 'get_tradingview_chart_data', 'ticker'}
    if metodo not in permitidos:
        raise ValueError('Método não permitido')
    host = 'history.deribit.com' if historico else 'www.deribit.com'
    url = f'https://{host}/api/v2/public/{metodo}?' + urlencode(parametros)
    with urlopen(url, timeout=15) as resposta:
        payload = json.load(resposta)
    if not isinstance(payload, dict) or payload.get('error') is not None or 'result' not in payload:
        raise RuntimeError('Resposta indisponível da Deribit')
    return payload['result']


_RESOLUCOES_CHART = {'15M': ('15', 900), '30M': ('30', 1800), '1H': ('60', 3600),
                     '2H': ('120', 7200), '4H': ('60', 14400), '8H': ('60', 28800),
                     '12H': ('720', 43200), '1D': ('60', 86400), '1W': ('60', 604800)}


def candle_opcao(instrumento, inicio, resolucao):
    """Retorna high/low oficiais da opção no intervalo do candle BTC selecionado."""
    nome_valido(instrumento)
    if resolucao not in _RESOLUCOES_CHART or type(inicio) is not int or inicio < 0:
        raise ValueError('Intervalo do candle inválido')
    origem, duracao = _RESOLUCOES_CHART[resolucao]
    fim = inicio + duracao
    return _agregar_candle_opcao(instrumento, inicio, fim, origem)


def candle_diario_opcao(instrumento, instante, fuso):
    """Retorna a máxima/mínima do dia civil do ponto no fuso selecionado."""
    nome_valido(instrumento)
    if type(instante) is not int or instante < 0 or fuso not in ('UTC', 'America/Sao_Paulo'):
        raise ValueError('Dia ou fuso inválido')
    zona = ZoneInfo(fuso)
    dia = datetime.fromtimestamp(instante, timezone.utc).astimezone(zona).date()
    inicio = int(datetime.combine(dia, hora.min, tzinfo=zona).timestamp())
    fim = int(datetime.combine(dia + timedelta(days=1), hora.min, tzinfo=zona).timestamp())
    return _agregar_candle_opcao(instrumento, inicio, fim, '60')


def _agregar_candle_opcao(instrumento, inicio, fim, origem):
    dados = publico('get_tradingview_chart_data', {
        'instrument_name': instrumento, 'start_timestamp': inicio * 1000,
        'end_timestamp': fim * 1000, 'resolution': origem,
    })
    if not isinstance(dados, dict):
        raise RuntimeError('Resposta de candle da opção inválida')
    estado = dados.get('status')
    if estado == 'no_data':
        return {'instrument_name': instrumento, 'start': inicio, 'end': fim, 'status': 'no_data', 'high': None, 'low': None}
    ticks, highs, lows = (dados.get(key) for key in ('ticks', 'high', 'low'))
    if estado != 'ok' or not isinstance(ticks, list) or not isinstance(highs, list) or not isinstance(lows, list) or not (len(ticks) == len(highs) == len(lows)):
        raise RuntimeError('Resposta OHLC da opção incompleta')
    pares = []
    for tick, high, low in zip(ticks, highs, lows):
        if type(tick) is not int:
            raise RuntimeError('OHLC da opção contém valores inválidos')
        if high is None and low is None:
            continue
        if not isinstance(high, (int, float)) or isinstance(high, bool) or not isinstance(low, (int, float)) or isinstance(low, bool):
            raise RuntimeError('OHLC da opção contém valores inválidos')
        if not math.isfinite(high) or not math.isfinite(low) or low < 0 or high < low:
            raise RuntimeError('OHLC da opção contém valores fora do intervalo')
        if inicio * 1000 <= tick < fim * 1000:
            pares.append((high, low))
    if not pares:
        return {'instrument_name': instrumento, 'start': inicio, 'end': fim, 'status': 'no_data', 'high': None, 'low': None}
    return {'instrument_name': instrumento, 'start': inicio, 'end': fim, 'status': 'ok',
            'high': max(item[0] for item in pares), 'low': min(item[1] for item in pares)}


def catalogo(*, atualizar=False):
    global _cache_catalogo
    agora = time.monotonic()
    if atualizar or _cache_catalogo[1] is None or agora - _cache_catalogo[0] >= 30:
        itens = consultar_catalogo()
        itens = [x for x in itens if x.get('settlement_currency') in ('BTC', 'USDC')
                 and x.get('option_type') in ('call', 'put') and x.get('is_active') is True
                 and type(x.get('expiration_timestamp')) is int
                 and isinstance(x.get('instrument_name'), str) and _NOME.fullmatch(x['instrument_name'])]
        _cache_catalogo = (agora, itens, int(time.time() * 1000))
    return {'instrumentos': _cache_catalogo[1], 'consultado_ms': _cache_catalogo[2]}


def resumos(moeda):
    itens = [i for i in catalogo()['instrumentos'] if i['settlement_currency'] == moeda]
    if not itens:
        return {'resumos': [], 'consultado_ms': int(time.time() * 1000)}
    nomes = {i['instrument_name'] for i in itens}
    dados = consultar_resumos(itens)
    return {'resumos': [x for x in dados if isinstance(x, dict) and x.get('instrument_name') in nomes],
            'consultado_ms': int(time.time() * 1000)}


def _ticker_projecao():
    """Share a one-second BTC ticker snapshot; respect the public ticker limit."""
    global _cache_ticker
    with _ticker_lock:
        if _cache_ticker[1] is None or time.monotonic() - _cache_ticker[0] >= 1:
            dado = publico('ticker', {'instrument_name': 'BTC-PERPETUAL'})
            _cache_ticker = (time.monotonic(), dado)
        return _cache_ticker[1]


def _numero_projecao(valor, nome, *, zero=False):
    if (isinstance(valor, bool) or not isinstance(valor, (int, float))
            or not math.isfinite(valor) or (valor < 0 if zero else valor <= 0)):
        raise ValueError(f'{nome} ausente ou inválido')
    return float(valor)


def projetar_opcoes(instrumentos, instante, preco_btc):
    """Frozen pre-expiry Black scenario, returning BTC per option contract."""
    if not isinstance(instrumentos, list) or not 1 <= len(instrumentos) <= 100:
        raise ValueError('Selecione de 1 a 100 contratos')
    nomes = list(dict.fromkeys(nome_valido(nome) for nome in instrumentos))
    instante = _numero_projecao(instante, 'Instante futuro')
    preco = _numero_projecao(preco_btc, 'Preço hipotético BTC')
    agora = time.time()
    if not agora < instante <= 253402300799:
        raise ValueError('O instante deve estar no futuro e dentro do calendário suportado')
    catalogados = {item['instrument_name']: item for item in catalogo()['instrumentos']}
    resultado = []
    elegiveis = []
    for nome in nomes:
        item = catalogados.get(nome)
        linha = {'instrument_name': nome, 'state': 'unavailable', 'estimate_btc': None,
                 'reason': None, 'reference': None}
        resultado.append(linha)
        if item is None:
            linha['reason'] = 'Contrato ausente do catálogo ativo'
            continue
        linha.update({key: item.get(key) for key in ('option_type', 'strike', 'expiration_timestamp')})
        linha['quote_currency'] = item.get('settlement_currency')
        if item.get('settlement_currency') != 'BTC' or item.get('quote_currency') != 'BTC':
            linha.update(state='unsupported', reason='Projeção disponível para opções cotadas em BTC')
        elif instante * 1000 >= item['expiration_timestamp']:
            linha.update(state='out_of_range', reason='A data do cenário deve ser anterior ao vencimento')
        else:
            elegiveis.append((item, linha))
    resposta = {'time': instante, 'price': preco, 'model_version': 1, 'contracts': resultado}
    if not elegiveis:
        return resposta
    try:
        dados = consultar_resumos([item for item, _ in elegiveis])
        por_nome = {item['instrument_name']: item for item in dados
                    if isinstance(item, dict) and isinstance(item.get('instrument_name'), str)}
        ticker = _ticker_projecao()
        if not isinstance(ticker, dict) or ticker.get('instrument_name') != 'BTC-PERPETUAL':
            raise ValueError('Referência BTC perpetual inválida')
        indice = _numero_projecao(ticker.get('index_price'), 'Índice BTC')
        perpetual = _numero_projecao(ticker.get('last_price'), 'Preço BTC perpetual')
        ticker_ms = ticker.get('timestamp')
        if type(ticker_ms) is not int:
            raise ValueError('Horário da referência BTC inválido')
    except (OSError, RuntimeError, ValueError) as exc:
        for _, linha in elegiveis:
            linha['reason'] = str(exc)
        return resposta
    agora_ms = int(time.time() * 1000)
    for item, linha in elegiveis:
        try:
            resumo = por_nome.get(item['instrument_name'], {})
            resumo_ms = resumo.get('creation_timestamp')
            if type(resumo_ms) is not int:
                raise ValueError('Horário da referência da opção ausente')
            for origem in (resumo_ms, ticker_ms):
                if not -PROJECAO_RELOGIO_MAX_MS <= agora_ms - origem <= PROJECAO_IDADE_MAX_MS:
                    raise ValueError('Referência de mercado desatualizada ou com relógio incompatível')
            if abs(resumo_ms - ticker_ms) > PROJECAO_DESVIO_MAX_MS:
                raise ValueError('Referências de mercado com horários incompatíveis')
            forward = _numero_projecao(resumo.get('underlying_price'), 'Forward')
            iv = _numero_projecao(resumo.get('mark_iv'), 'IV', zero=True) / 100
            strike = _numero_projecao(item.get('strike'), 'Strike')
            tamanho = _numero_projecao(item.get('contract_size'), 'Tamanho do contrato')
            if tamanho != 1:
                raise ValueError('Tamanho de contrato diferente de 1 BTC não suportado')
            referencia = max(resumo_ms, ticker_ms) / 1000
            if instante <= max(referencia, agora_ms / 1000):
                linha.update(state='out_of_range')
                raise ValueError('O instante do cenário já foi alcançado')
            inicio = datetime.fromtimestamp(referencia, timezone.utc)
            momento = datetime.fromtimestamp(instante, timezone.utc)
            fim = datetime.fromtimestamp(item['expiration_timestamp'] / 1000, timezone.utc)
            indice_cenario = preco * indice / perpetual
            cenario = cenario_put_inversa(
                indice_inicial_usd=indice, forward_inicial_usd=forward,
                indice_cenario_usd=indice_cenario, strike_usd=strike,
                iv_inicial_decimal=iv, instante_inicial=inicio,
                instante_cenario=momento, vencimento=fim)
            valor = cenario.valor if item['option_type'] == 'put' else preco_call_inversa(
                indice_usd=indice_cenario, forward_usd=cenario.forward_cenario_usd,
                strike_usd=strike, iv_decimal=iv, instante=momento, vencimento=fim)
            linha.update(state='ok', estimate_btc=valor.btc, reference={
                'time': referencia, 'index': indice, 'perpetual': perpetual, 'forward': forward,
                'iv_decimal': iv, 'basis': cenario.base_continua_anual,
                'scenario_index': indice_cenario, 'scenario_forward': cenario.forward_cenario_usd,
                'summary_timestamp': resumo_ms, 'ticker_timestamp': ticker_ms,
                'underlying_index': resumo.get('underlying_index'), 'contract_size': tamanho,
                'current_mark_btc': resumo.get('mark_price') if isinstance(resumo.get('mark_price'), (int, float))
                    and not isinstance(resumo.get('mark_price'), bool) and math.isfinite(resumo['mark_price'])
                    and resumo['mark_price'] >= 0 else None,
            })
        except (ValueError, OverflowError, OSError) as exc:
            linha['reason'] = str(exc)
    return resposta


def negocios(instrumento, antes=None, limite=100):
    nome_valido(instrumento)
    params = {'instrument_name': instrumento, 'count': limite, 'sorting': 'desc'}
    if antes is not None:
        params['end_seq'] = antes - 1
    encontrados, fontes = {}, []
    for historico in (False, True):
        resultado = publico('get_last_trades_by_instrument', params, historico=historico)
        if not isinstance(resultado, dict) or not isinstance(resultado.get('trades'), list) or not isinstance(resultado.get('has_more'), bool):
            raise RuntimeError('Resposta de negócios inválida')
        fontes.append(resultado['has_more'])
        for item in resultado['trades']:
            if (not isinstance(item, dict) or item.get('instrument_name') != instrumento
                    or not isinstance(item.get('trade_id'), str) or type(item.get('trade_seq')) is not int
                    or item['trade_seq'] < 1 or (antes is not None and item['trade_seq'] >= antes)):
                raise RuntimeError('Negócio inválido na resposta')
            encontrados[item['trade_id']] = item
    ordenados = sorted(encontrados.values(), key=lambda item: item['trade_seq'], reverse=True)
    pagina = ordenados[:limite]
    return {'negocios': pagina, 'proximo_antes': pagina[-1]['trade_seq'] if pagina and (len(ordenados) > limite or any(fontes)) else None,
            'aviso': 'Negócios podem ser publicados com atraso; cobertura histórica depende da Deribit.'}


async def transmitir(cliente, instrumento):
    origem = cliente.headers.get('origin')
    if origem and origem not in ('http://127.0.0.1:5173', 'http://localhost:5173'):
        await cliente.close(code=1008)
        return
    try:
        nome_valido(instrumento)
    except ValueError:
        await cliente.close(code=1008)
        return
    await cliente.accept()
    livro = Livro(instrumento)
    canais = [f'book.{instrumento}.100ms', f'trades.{instrumento}.100ms', f'ticker.{instrumento}.100ms',
              'instrument.creation.option.any', 'instrument.state.option.any']
    try:
        async with websockets.connect('wss://www.deribit.com/ws/api/v2', open_timeout=15, ping_interval=20,
                                      ping_timeout=20, max_size=4 * 1024 * 1024, max_queue=128) as ws:
            await ws.send(json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'public/subscribe', 'params': {'channels': canais}}))
            async def receber_cliente():
                while True:
                    await cliente.receive_text()
            async def receber_deribit():
                confirmado = False
                while True:
                    raw = await asyncio.wait_for(ws.recv(), timeout=15) if not confirmado else await ws.recv()
                    msg = json.loads(raw)
                    if msg.get('id') == 1:
                        if msg.get('error') or set(msg.get('result', [])) != set(canais):
                            raise RuntimeError('Assinatura de opções incompleta')
                        confirmado = True
                        await cliente.send_json({'tipo': 'conectado'})
                    elif msg.get('method') == 'subscription' and confirmado:
                        canal = msg.get('params', {}).get('channel', '')
                        dado = msg.get('params', {}).get('data')
                        if canal == canais[0]:
                            livro.aplicar(dado)
                            await asyncio.wait_for(cliente.send_json({'tipo': 'livro', 'dados': livro.retrato()}), 10)
                        elif canal == canais[1] and isinstance(dado, list):
                            await asyncio.wait_for(cliente.send_json({'tipo': 'negocios', 'dados': dado}), 10)
                        elif canal == canais[2] and isinstance(dado, dict):
                            await asyncio.wait_for(cliente.send_json({'tipo': 'ticker', 'dados': dado}), 10)
                        elif canal in canais[3:] and isinstance(dado, dict) and (dado.get('base_currency') == 'BTC' or str(dado.get('instrument_name', '')).startswith(('BTC-', 'BTC_USDC-'))):
                            global _cache_catalogo
                            _cache_catalogo = (0.0, None, None)
                            await asyncio.wait_for(cliente.send_json({'tipo': 'catalogo_alterado'}), 10)
            tarefas = [asyncio.create_task(receber_cliente()), asyncio.create_task(receber_deribit())]
            try:
                concluidas, _ = await asyncio.wait(tarefas, return_when=asyncio.FIRST_COMPLETED)
                for tarefa in concluidas:
                    tarefa.result()
            finally:
                for tarefa in tarefas:
                    tarefa.cancel()
                await asyncio.gather(*tarefas, return_exceptions=True)
    except WebSocketDisconnect:
        return
    except (OSError, TimeoutError, ValueError, RuntimeError, LivroInvalido, websockets.exceptions.WebSocketException):
        try:
            await cliente.close(code=1011, reason='Fluxo interrompido; reconecte para atualizar o livro')
        except RuntimeError:
            pass


async def transmitir_cadeia(cliente, vencimento):
    """Transmite bid/ask ao vivo apenas para os contratos do vencimento aberto."""
    origem = cliente.headers.get('origin')
    if origem and origem not in ('http://127.0.0.1:5173', 'http://localhost:5173'):
        await cliente.close(code=1008)
        return
    if not isinstance(vencimento, int) or isinstance(vencimento, bool) or vencimento < 0:
        await cliente.close(code=1008)
        return
    instrumentos = [item for item in catalogo()['instrumentos'] if item['expiration_timestamp'] == vencimento]
    nomes = [item['instrument_name'] for item in instrumentos]
    if not nomes or len(nomes) > 499:
        await cliente.close(code=1008)
        return
    canais = [f'quote.{nome}' for nome in nomes] + ['deribit_price_index.btc_usd']
    await cliente.accept()
    try:
        async with websockets.connect('wss://www.deribit.com/ws/api/v2', open_timeout=15, ping_interval=20,
                                      ping_timeout=20, max_size=1024 * 1024, max_queue=2048) as ws:
            await ws.send(json.dumps({'jsonrpc': '2.0', 'id': 1, 'method': 'public/subscribe', 'params': {'channels': canais}}))

            async def receber_cliente():
                while True:
                    await cliente.receive_text()

            async def receber_deribit():
                confirmado = False
                while True:
                    raw = await asyncio.wait_for(ws.recv(), timeout=15) if not confirmado else await ws.recv()
                    msg = json.loads(raw)
                    if msg.get('id') == 1:
                        if msg.get('error') or set(msg.get('result', [])) != set(canais):
                            raise RuntimeError('Assinatura de cotações incompleta')
                        confirmado = True
                        await cliente.send_json({'tipo': 'conectado'})
                    elif msg.get('method') == 'subscription' and confirmado:
                        params = msg.get('params', {})
                        canal, dado = params.get('channel', ''), params.get('data')
                        if canal == 'deribit_price_index.btc_usd' and isinstance(dado, dict):
                            preco = dado.get('price')
                            if isinstance(preco, (int, float)) and not isinstance(preco, bool) and math.isfinite(preco) and preco > 0:
                                await asyncio.wait_for(cliente.send_json({'tipo': 'indice', 'preco': preco}), 10)
                        elif canal.startswith('quote.') and isinstance(dado, dict):
                            nome = canal.removeprefix('quote.')
                            if nome in nomes:
                                bid = dado.get('best_bid_price', dado.get('bid_price'))
                                ask = dado.get('best_ask_price', dado.get('ask_price'))
                                await asyncio.wait_for(cliente.send_json({'tipo': 'cotacao', 'instrument_name': nome,
                                    'bid_price': bid if isinstance(bid, (int, float)) and not isinstance(bid, bool) and math.isfinite(bid) else None,
                                    'ask_price': ask if isinstance(ask, (int, float)) and not isinstance(ask, bool) and math.isfinite(ask) else None}), 10)

            tarefas = [asyncio.create_task(receber_cliente()), asyncio.create_task(receber_deribit())]
            try:
                concluidas, _ = await asyncio.wait(tarefas, return_when=asyncio.FIRST_COMPLETED)
                for tarefa in concluidas:
                    tarefa.result()
            finally:
                for tarefa in tarefas:
                    tarefa.cancel()
                await asyncio.gather(*tarefas, return_exceptions=True)
    except WebSocketDisconnect:
        return
    except (OSError, RuntimeError, asyncio.TimeoutError, json.JSONDecodeError, websockets.exceptions.WebSocketException):
        try:
            await cliente.close(code=1011)
        except Exception:
            pass
