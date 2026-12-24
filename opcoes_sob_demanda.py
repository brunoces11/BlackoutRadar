"""Consultas públicas de opções em memória, sem persistência de mercado."""
import asyncio
import json
import re
import time
from urllib.parse import urlencode
from urllib.request import urlopen

import websockets
from fastapi import WebSocketDisconnect

from coleta_opcoes import consultar_catalogo, consultar_resumos
from livros_opcoes import Livro, LivroInvalido

_NOME = re.compile(r'BTC(?:_USDC)?-\d{1,2}[A-Z]{3}\d{2}-\d+(?:[d.]\d+)?-[PC]')
_cache_catalogo = (0.0, None, None)


def nome_valido(nome):
    if not isinstance(nome, str) or not _NOME.fullmatch(nome):
        raise ValueError('Instrumento de opção BTC inválido')
    return nome


def publico(metodo, parametros, *, historico=False):
    permitidos = {'get_instrument', 'get_last_trades_by_instrument'}
    if metodo not in permitidos:
        raise ValueError('Método não permitido')
    host = 'history.deribit.com' if historico else 'www.deribit.com'
    url = f'https://{host}/api/v2/public/{metodo}?' + urlencode(parametros)
    with urlopen(url, timeout=15) as resposta:
        payload = json.load(resposta)
    if not isinstance(payload, dict) or payload.get('error') is not None or 'result' not in payload:
        raise RuntimeError('Resposta indisponível da Deribit')
    return payload['result']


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
