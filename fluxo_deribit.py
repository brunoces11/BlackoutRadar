"""Autenticação opcional dos canais raw, sem registrar credenciais ou tokens."""

import asyncio
import json
import os
import time


class Autenticacao:
    def __init__(self):
        self._id = os.environ.get('DERIBIT_CLIENT_ID', '')
        self._segredo = os.environ.get('DERIBIT_CLIENT_SECRET', '')
        if bool(self._id) != bool(self._segredo):
            raise ValueError('Configure DERIBIT_CLIENT_ID e DERIBIT_CLIENT_SECRET juntos')
        self.intervalo = 'raw' if self._id else '100ms'
        self.renovar_em = None
        self.prazo = None

    async def enviar(self, ws):
        await ws.send(json.dumps({'jsonrpc': '2.0', 'id': -1, 'method': 'public/auth',
                                 'params': {'grant_type': 'client_credentials',
                                            'client_id': self._id, 'client_secret': self._segredo,
                                            'scope': 'connection trade:none wallet:none account:none'}}))
        self.prazo = time.monotonic() + 15

    def resposta(self, mensagem):
        if mensagem.get('id') != -1:
            return False
        resultado = mensagem.get('result', {})
        validade = resultado.get('expires_in') if isinstance(resultado, dict) else None
        if mensagem.get('error') or type(validade) is not int or validade <= 30:
            raise RuntimeError('Autenticação Deribit recusada ou inválida')
        self.renovar_em = time.monotonic() + validade * 0.75
        self.prazo = None
        return True

    async def iniciar(self, ws):
        if self.intervalo == 'raw':
            await self.enviar(ws)
            mensagem = json.loads(await asyncio.wait_for(ws.recv(), 15))
            if not self.resposta(mensagem):
                raise RuntimeError('Confirmação da autenticação ausente')

    async def verificar(self, ws):
        agora = time.monotonic()
        if self.prazo is not None and agora >= self.prazo:
            raise TimeoutError('Autenticação Deribit sem confirmação')
        if self.prazo is None and self.renovar_em is not None and agora >= self.renovar_em:
            await self.enviar(ws)
