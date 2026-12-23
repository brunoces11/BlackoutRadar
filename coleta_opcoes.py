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


def abrir_banco(path=DATABASE, *, inicializar=True):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(path, timeout=30)
    db.execute('PRAGMA busy_timeout=30000')
    db.execute('PRAGMA synchronous=FULL')
    if not inicializar:
        return db
    db.execute('PRAGMA journal_mode=WAL')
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
        CREATE TABLE IF NOT EXISTS sequencias_negocios (
            instrumento TEXT PRIMARY KEY, primeira INTEGER NOT NULL, ultima INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS lacunas_sequencia (
            instrumento TEXT NOT NULL, inicio INTEGER NOT NULL, fim INTEGER NOT NULL,
            PRIMARY KEY(instrumento, inicio), CHECK(inicio <= fim)
        );
        CREATE INDEX IF NOT EXISTS negocios_sequencia ON negocios(instrumento, trade_seq);
        CREATE INDEX IF NOT EXISTS negocios_sem_sequencia ON negocios(trade_seq)
            WHERE trade_seq IS NULL OR trade_seq<1;
        CREATE TABLE IF NOT EXISTS mensagens_mercado (
            id INTEGER PRIMARY KEY, sessao TEXT NOT NULL, instrumento TEXT,
            canal TEXT NOT NULL, recebido_ms INTEGER NOT NULL, mensagem TEXT NOT NULL,
            erro TEXT
        );
        CREATE INDEX IF NOT EXISTS mensagens_instrumento ON mensagens_mercado(instrumento, id);
        CREATE TABLE IF NOT EXISTS lacunas_livros (
            id INTEGER PRIMARY KEY, sessao TEXT NOT NULL, instrumento TEXT,
            detectada_ms INTEGER NOT NULL, detalhe TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS sessoes_livros (
            sessao TEXT PRIMARY KEY, inicio_ms INTEGER NOT NULL, fim_ms INTEGER, motivo TEXT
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
            if not instante - 45000 <= item['creation_timestamp'] <= instante + 5000:
                raise ValueError('Resumo desatualizado ou com horário futuro')
            if item['bid_price'] is not None and item['ask_price'] is not None and item['bid_price'] > item['ask_price']:
                raise ValueError('Resumo com bid superior ao ask')
            db.execute('INSERT INTO cotacoes(instrumento, origem_ms, coletado_ms, dados_json) VALUES (?, ?, ?, ?)',
                       (item['instrument_name'], item.get('creation_timestamp'), instante, json_dados(item)))
    return vistos


def salvar_negocios(db, negocios, instante, *, mensagem=None, sessao=''):
    """Preserva dados publicados, inclusive negócios divulgados com atraso."""
    with db:
        db.execute('BEGIN IMMEDIATE')
        for item in negocios:
            if not isinstance(item, dict):
                raise ValueError('Negócio inválido')
            nome = item.get('instrument_name')
            if not isinstance(nome, str) or not (nome.startswith('BTC-') or nome.startswith('BTC_')):
                continue
            if (not isinstance(item.get('trade_id'), str) or not item['trade_id']
                    or type(item.get('timestamp')) is not int or item['timestamp'] <= 0
                    or type(item.get('trade_seq')) is not int or item['trade_seq'] < 1
                    or item.get('direction') not in ('buy', 'sell')
                    or isinstance(item.get('price'), bool) or not isinstance(item.get('price'), (int, float))
                    or not math.isfinite(item['price']) or item['price'] < 0 or isinstance(item.get('amount'), bool)
                    or not isinstance(item.get('amount'), (int, float)) or not math.isfinite(item['amount']) or item['amount'] <= 0):
                raise ValueError('Negócio BTC inválido')
            anterior = db.execute('SELECT dados_json FROM negocios WHERE instrumento=? AND trade_id=?',
                                  (nome, item['trade_id'])).fetchone()
            if anterior is not None:
                anterior = json.loads(anterior[0])
                if any(anterior.get(c) != item.get(c) for c in
                       ('trade_seq', 'timestamp', 'direction', 'price', 'amount')):
                    raise ValueError('Negócio duplicado com dados conflitantes')
                continue
            if db.execute('SELECT 1 FROM negocios WHERE instrumento=? AND trade_seq=?',
                          (nome, item['trade_seq'])).fetchone():
                raise ValueError('Sequência de negócio repetida com outro trade_id')
            db.execute('''INSERT INTO negocios
                (instrumento, trade_id, trade_seq, timestamp_ms, recebido_ms, dados_json)
                VALUES (?, ?, ?, ?, ?, ?)''',
                (nome, item['trade_id'], item.get('trade_seq'), item['timestamp'], instante, json_dados(item)))
            _registrar_sequencia(db, nome, item['trade_seq'])
        if mensagem is not None:
            db.execute('''INSERT INTO mensagens_mercado(sessao,canal,recebido_ms,mensagem)
                          VALUES (?, 'trades', ?, ?)''', (sessao, instante, mensagem))


def _registrar_sequencia(db, nome, seq):
    anterior = db.execute('SELECT primeira,ultima FROM sequencias_negocios WHERE instrumento=?', (nome,)).fetchone()
    if anterior is None:
        db.execute('INSERT INTO sequencias_negocios VALUES (?,?,?)', (nome, seq, seq))
        return  # O histórico anterior à primeira observação continua desconhecido.
    primeira, ultima = anterior
    if seq > ultima + 1:
        db.execute('INSERT INTO lacunas_sequencia VALUES (?,?,?)', (nome, ultima + 1, seq - 1))
    elif seq < primeira - 1:
        db.execute('INSERT INTO lacunas_sequencia VALUES (?,?,?)', (nome, seq + 1, primeira - 1))
    lacuna = db.execute('SELECT inicio,fim FROM lacunas_sequencia WHERE instrumento=? AND inicio<=? AND fim>=?',
                        (nome, seq, seq)).fetchone()
    if lacuna:
        inicio, fim = lacuna
        db.execute('DELETE FROM lacunas_sequencia WHERE instrumento=? AND inicio=?', (nome, inicio))
        if inicio < seq:
            db.execute('INSERT INTO lacunas_sequencia VALUES (?,?,?)', (nome, inicio, seq - 1))
        if seq < fim:
            db.execute('INSERT INTO lacunas_sequencia VALUES (?,?,?)', (nome, seq + 1, fim))
    db.execute('UPDATE sequencias_negocios SET primeira=?,ultima=? WHERE instrumento=?',
               (min(primeira, seq), max(ultima, seq), nome))


def auditar_sequencias(db):
    """Inclui negócios do esquema anterior sem apagar dados nem presumir cobertura."""
    with db:
        for nome, seq in db.execute('''SELECT instrumento,trade_seq FROM negocios
                                       WHERE trade_seq>0 ORDER BY instrumento,trade_seq''').fetchall():
            _registrar_sequencia(db, nome, seq)


def salvar_evento_livro(db, sessao, nome, canal, mensagem, instante, erro=None):
    """Confirma o evento integral antes de disponibilizar seu estado reconstruído."""
    salvar_eventos_livros(db, [(sessao, nome, canal, mensagem, instante, erro)])


def salvar_eventos_livros(db, eventos):
    """Um COMMIT para o lote, mantendo cada mensagem original e sua ordem."""
    with db:
        for sessao, nome, canal, mensagem, instante, erro in eventos:
            db.execute('''INSERT INTO mensagens_mercado(sessao,instrumento,canal,recebido_ms,mensagem,erro)
                          VALUES (?,?,?,?,?,?)''', (sessao, nome, canal, instante, mensagem, erro))
            if erro:
                db.execute('INSERT INTO lacunas_livros(sessao,instrumento,detectada_ms,detalhe) VALUES (?,?,?,?)',
                           (sessao, nome, instante, erro))


def registrar_sessao_livros(db, sessao, motivo=None):
    with db:
        if motivo is None:
            anteriores = db.execute('SELECT sessao FROM sessoes_livros WHERE fim_ms IS NULL').fetchall()
            for (anterior,) in anteriores:
                db.execute('UPDATE sessoes_livros SET fim_ms=?,motivo=? WHERE sessao=?',
                           (agora_ms(), 'Encerramento sem confirmação', anterior))
                db.execute('INSERT INTO lacunas_livros(sessao,detectada_ms,detalhe) VALUES (?,?,?)',
                           (anterior, agora_ms(), 'Sessão anterior interrompida; continuidade não comprovada'))
            db.execute('INSERT INTO sessoes_livros(sessao,inicio_ms) VALUES (?,?)', (sessao, agora_ms()))
        else:
            db.execute('UPDATE sessoes_livros SET fim_ms=?,motivo=? WHERE sessao=?', (agora_ms(), motivo, sessao))
            db.execute('INSERT INTO lacunas_livros(sessao,detectada_ms,detalhe) VALUES (?,?,?)',
                       (sessao, agora_ms(), motivo))


def consultar_integridade(db):
    return {'lacunas_sequencia': db.execute('SELECT COUNT(*) FROM lacunas_sequencia').fetchone()[0],
            'negocios_faltantes': db.execute('SELECT COALESCE(SUM(fim-inicio+1),0) FROM lacunas_sequencia').fetchone()[0],
            'lacunas_livros': db.execute('SELECT COUNT(*) FROM lacunas_livros').fetchone()[0],
            'negocios_sem_sequencia': db.execute('SELECT COUNT(*) FROM negocios WHERE trade_seq IS NULL OR trade_seq<1').fetchone()[0]}


def recuperar_sequencia(db, nome, inicio, fim, *, fetch=None, interromper=None, verificar_espaco=None):
    """Nunca considera has_more=false como prova de uma sequência completa."""
    if fetch is None:
        def fetch(parametros):
            url = 'https://history.deribit.com/api/v2/public/get_last_trades_by_instrument?' + urlencode(parametros)
            with urlopen(url, timeout=15) as resposta:
                payload = json.load(resposta)
            if not isinstance(payload, dict) or payload.get('error') is not None:
                raise RuntimeError('Erro da API de recuperação por sequência')
            return payload.get('result')
    for primeiro in range(inicio, fim + 1, 1000):
        if interromper is not None and interromper.is_set():
            raise RuntimeError('Recuperação interrompida')
        ultimo = min(fim, primeiro + 999)
        resultado = fetch({'instrument_name': nome, 'start_seq': primeiro, 'end_seq': ultimo,
                           'count': 1000, 'sorting': 'asc'})
        if not isinstance(resultado, dict) or not isinstance(resultado.get('trades'), list):
            raise ValueError('Resposta de recuperação por sequência inválida')
        itens = resultado['trades']
        if any(not isinstance(i, dict) or i.get('instrument_name') != nome
               or type(i.get('trade_seq')) is not int or not primeiro <= i['trade_seq'] <= ultimo for i in itens):
            raise ValueError('Negócio fora da sequência solicitada')
        if verificar_espaco is not None:
            verificar_espaco()
        salvar_negocios(db, itens, agora_ms())
        if db.execute('''SELECT 1 FROM lacunas_sequencia WHERE instrumento=?
                         AND inicio<=? AND fim>=?''', (nome, ultimo, primeiro)).fetchone():
            raise RuntimeError('Sequências ainda ausentes; recuperação permanece pendente')
        time.sleep(0.1)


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
