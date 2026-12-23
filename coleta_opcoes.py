"""Persistência de dados públicos de opções BTC recebidos da Deribit."""

import json
import math
import sqlite3
import time
from pathlib import Path
from urllib.parse import urlencode
from urllib.request import urlopen


ROOT = Path(__file__).resolve().parent
DATABASE = ROOT / 'dados_opcoes' / 'deribit.sqlite3'


def abrir_banco(path=DATABASE):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=30)
    db.execute('PRAGMA busy_timeout=30000')
    db.executescript('''
        CREATE TABLE IF NOT EXISTS instrumentos (
            nome TEXT PRIMARY KEY, dados_json TEXT NOT NULL,
            primeira_observacao_ms INTEGER NOT NULL, observacao_ms INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS cotacoes (
            id INTEGER PRIMARY KEY, instrumento TEXT NOT NULL,
            origem_ms INTEGER, coletado_ms INTEGER NOT NULL, dados_json TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS cotacoes_instrumento_tempo
            ON cotacoes(instrumento, coletado_ms);
        CREATE TABLE IF NOT EXISTS negocios (
            instrumento TEXT NOT NULL, trade_id TEXT NOT NULL,
            trade_seq INTEGER, timestamp_ms INTEGER NOT NULL,
            recebido_ms INTEGER NOT NULL, dados_json TEXT NOT NULL,
            PRIMARY KEY(instrumento, trade_id)
        );
        CREATE INDEX IF NOT EXISTS negocios_instrumento_tempo
            ON negocios(instrumento, timestamp_ms);
        CREATE TABLE IF NOT EXISTS ciclos_livros (
            id INTEGER PRIMARY KEY, coletado_ms INTEGER NOT NULL,
            esperados INTEGER NOT NULL, validos INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS livros (
            ciclo_id INTEGER NOT NULL REFERENCES ciclos_livros(id), instrumento TEXT NOT NULL,
            origem_ms INTEGER NOT NULL, change_id INTEGER NOT NULL, dados_json TEXT NOT NULL,
            PRIMARY KEY(ciclo_id, instrumento)
        );
        CREATE INDEX IF NOT EXISTS livros_instrumento_ciclo ON livros(instrumento, ciclo_id);
        CREATE TABLE IF NOT EXISTS eventos (
            id INTEGER PRIMARY KEY, timestamp_ms INTEGER NOT NULL,
            tipo TEXT NOT NULL, detalhe TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS lacunas (
            id INTEGER PRIMARY KEY, inicio_ms INTEGER NOT NULL, fim_ms INTEGER NOT NULL,
            recuperada INTEGER NOT NULL DEFAULT 0, erro TEXT
        );
        CREATE TABLE IF NOT EXISTS monitor_lease (
            id INTEGER PRIMARY KEY CHECK(id=1), dono TEXT NOT NULL, expira_ms INTEGER NOT NULL
        );
    ''')
    return db


def agora_ms():
    return time.time_ns() // 1_000_000


def json_dados(valor):
    return json.dumps(valor, ensure_ascii=False, allow_nan=False, separators=(',', ':'))


def salvar_instrumentos(db, instrumentos, instante):
    """Atualiza instrumentos observados sem excluir os que desapareceram."""
    with db:
        for item in instrumentos:
            if (not isinstance(item, dict) or item.get('base_currency') != 'BTC'
                    or item.get('kind') != 'option' or not isinstance(item.get('instrument_name'), str)
                    or not item['instrument_name']
                    or item.get('option_type') not in ('put', 'call')
                    or type(item.get('expiration_timestamp')) is not int or item['expiration_timestamp'] <= 0
                    or type(item.get('creation_timestamp')) is not int or item['creation_timestamp'] <= 0
                    or type(item.get('is_active')) is not bool
                    or not isinstance(item.get('settlement_currency'), str) or not item['settlement_currency']
                    or isinstance(item.get('strike'), bool)
                    or not isinstance(item.get('strike'), (int, float)) or not math.isfinite(item['strike']) or item['strike'] <= 0):
                raise ValueError('Instrumento BTC inválido')
            db.execute('''INSERT INTO instrumentos VALUES (?, ?, ?, ?)
                ON CONFLICT(nome) DO UPDATE SET dados_json=excluded.dados_json,
                observacao_ms=excluded.observacao_ms''',
                (item['instrument_name'], json_dados(item), instante, instante))


def salvar_cotacoes(db, cotacoes, nomes, instante):
    """Grava observações distintas; valores ausentes permanecem nulos."""
    vistos = set()
    with db:
        for item in cotacoes:
            if not isinstance(item, dict) or not isinstance(item.get('instrument_name'), str):
                raise ValueError('Resumo inválido')
            if item['instrument_name'] not in nomes:
                continue
            if item['instrument_name'] in vistos:
                raise ValueError('Resumo duplicado para instrumento')
            vistos.add(item['instrument_name'])
            if type(item.get('creation_timestamp')) is not int or item['creation_timestamp'] <= 0:
                raise ValueError('Horário do resumo ausente ou inválido')
            for campo in ('bid_price', 'ask_price', 'last'):
                if campo not in item:
                    raise ValueError(f'{campo} ausente no resumo')
                valor = item.get(campo)
                if valor is not None and (isinstance(valor, bool) or not isinstance(valor, (int, float)) or not math.isfinite(valor) or valor < 0):
                    raise ValueError(f'{campo} inválido')
            db.execute('INSERT INTO cotacoes(instrumento, origem_ms, coletado_ms, dados_json) VALUES (?, ?, ?, ?)',
                       (item['instrument_name'], item.get('creation_timestamp'), instante, json_dados(item)))
    return vistos


def salvar_negocios(db, negocios, instante):
    """Preserva dados publicados, inclusive negócios divulgados com atraso."""
    with db:
        for item in negocios:
            if not isinstance(item, dict):
                raise ValueError('Negócio inválido')
            nome = item.get('instrument_name')
            if not isinstance(nome, str) or not (nome.startswith('BTC-') or nome.startswith('BTC_')):
                continue
            if (not isinstance(item.get('trade_id'), str) or not isinstance(item.get('timestamp'), int)
                    or item.get('direction') not in ('buy', 'sell')
                    or isinstance(item.get('price'), bool) or not isinstance(item.get('price'), (int, float))
                    or not math.isfinite(item['price']) or item['price'] < 0 or isinstance(item.get('amount'), bool)
                    or not isinstance(item.get('amount'), (int, float)) or not math.isfinite(item['amount']) or item['amount'] <= 0):
                raise ValueError('Negócio BTC inválido')
            db.execute('''INSERT OR IGNORE INTO negocios
                (instrumento, trade_id, trade_seq, timestamp_ms, recebido_ms, dados_json)
                VALUES (?, ?, ?, ?, ?, ?)''',
                (nome, item['trade_id'], item.get('trade_seq'), item['timestamp'], instante, json_dados(item)))


def salvar_livros(db, retratos, esperados, instante):
    """Grava os livros válidos e a cobertura real do ciclo em uma transação."""
    if type(esperados) is not int or esperados < 0 or len(retratos) > esperados:
        raise ValueError('Cobertura de livros inválida')
    nomes = set()
    with db:
        cursor = db.execute('INSERT INTO ciclos_livros(coletado_ms, esperados, validos) VALUES (?, ?, ?)',
                            (instante, esperados, len(retratos)))
        ciclo = cursor.lastrowid
        for item in retratos:
            nome = item.get('instrumento')
            if (not isinstance(nome, str) or not nome or nome in nomes
                    or type(item.get('origem_ms')) is not int or type(item.get('change_id')) is not int
                    or not isinstance(item.get('bids'), list) or not isinstance(item.get('asks'), list)):
                raise ValueError('Retrato de livro inválido')
            nomes.add(nome)
            db.execute('INSERT INTO livros VALUES (?, ?, ?, ?, ?)',
                       (ciclo, nome, item['origem_ms'], item['change_id'], json_dados(item)))


def registrar_evento(db, tipo, detalhe):
    with db:
        db.execute('INSERT INTO eventos(timestamp_ms, tipo, detalhe) VALUES (?, ?, ?)',
                   (agora_ms(), tipo, str(detalhe)))


def consultar_publico(metodo, parametros):
    if metodo not in ('get_instruments', 'get_book_summary_by_currency'):
        raise ValueError('Método não autorizado')
    url = 'https://www.deribit.com/api/v2/public/' + metodo + '?' + urlencode(parametros)
    with urlopen(url, timeout=15) as response:
        payload = json.load(response)
    if not isinstance(payload, dict) or payload.get('error') is not None or not isinstance(payload.get('result'), list):
        raise RuntimeError('Resposta inválida da Deribit')
    return payload['result']


def consultar_catalogo(consultar=consultar_publico):
    """Retorna opções BTC não vencidas listadas pela API, sem inventar estados."""
    resposta = consultar('get_instruments', {'currency': 'any', 'kind': 'option', 'expired': 'false'})
    if not isinstance(resposta, list) or any(not isinstance(item, dict) for item in resposta):
        raise ValueError('Catálogo inválido')
    opcoes = [item for item in resposta if item.get('base_currency') == 'BTC']
    if not opcoes or len({item.get('instrument_name') for item in opcoes}) != len(opcoes):
        raise ValueError('Catálogo BTC vazio ou duplicado')
    return opcoes


def consultar_resumos(instrumentos, consultar=consultar_publico):
    """Obtém resumos por moeda de liquidação, sem presumir simultaneidade."""
    moedas = {item.get('settlement_currency') for item in instrumentos}
    if not moedas or any(not isinstance(moeda, str) or not moeda for moeda in moedas):
        raise ValueError('Moeda de liquidação ausente')
    resultado = []
    for moeda in sorted(moedas):
        resposta = consultar('get_book_summary_by_currency', {'currency': moeda, 'kind': 'option'})
        if not isinstance(resposta, list):
            raise ValueError(f'Resumo inválido: {moeda}')
        resultado.extend(resposta)
    return resultado


def recuperar_intervalo(db, moeda, inicio_ms, fim_ms, *, fetch=None, interromper=None, verificar_espaco=None):
    """Recupera negócios públicos em [início, fim), recusando janelas truncadas."""
    if inicio_ms >= fim_ms:
        return 0
    if fetch is None:
        def fetch(parametros):
            url = ('https://history.deribit.com/api/v2/public/'
                   'get_last_trades_by_currency_and_time?' + urlencode(parametros))
            with urlopen(url, timeout=15) as response:
                payload = json.load(response)
            if not isinstance(payload, dict) or payload.get('error') is not None:
                raise RuntimeError('Erro da API de histórico')
            return payload.get('result')
    pendentes = [(inicio_ms, fim_ms)]
    total = 0
    while pendentes:
        if interromper is not None and interromper.is_set():
            raise RuntimeError('Recuperação interrompida')
        inicio, fim = pendentes.pop()
        result = fetch({'currency': moeda, 'kind': 'option', 'start_timestamp': inicio,
                        'end_timestamp': fim - 1, 'count': 1000, 'sorting': 'asc'})
        if not isinstance(result, dict) or not isinstance(result.get('trades'), list) or type(result.get('has_more')) is not bool:
            raise ValueError('Resposta histórica inválida')
        if result['has_more']:
            if fim - inicio <= 1:
                raise RuntimeError('Mais de 1000 negócios em um milissegundo: recuperação incompleta')
            meio = (inicio + fim) // 2
            pendentes.extend([(meio, fim), (inicio, meio)])
        else:
            for item in result['trades']:
                if not isinstance(item, dict) or type(item.get('timestamp')) is not int or not inicio <= item['timestamp'] < fim:
                    raise ValueError('Negócio histórico fora do intervalo')
            if verificar_espaco is not None:
                verificar_espaco()
            salvar_negocios(db, result['trades'], agora_ms())
            total += len(result['trades'])
        time.sleep(0.1)
    return total
