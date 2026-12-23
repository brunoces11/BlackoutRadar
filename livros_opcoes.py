"""Reconstrução de livros completos de ofertas publicados pela Deribit."""

from decimal import Decimal, InvalidOperation


class LivroInvalido(ValueError):
    pass


def _numero(valor, campo, *, zero=False):
    if isinstance(valor, bool) or not isinstance(valor, (int, float, Decimal, str)):
        raise LivroInvalido(f'{campo} inválido')
    try:
        numero = Decimal(str(valor))
    except InvalidOperation as exc:
        raise LivroInvalido(f'{campo} inválido') from exc
    if not numero.is_finite() or numero < 0 or (not zero and numero == 0):
        raise LivroInvalido(f'{campo} fora do domínio')
    return numero


class Livro:
    def __init__(self, instrumento):
        self.instrumento = instrumento
        self.change_id = None
        self.timestamp = None
        self.bids = {}
        self.asks = {}
        self.valido = False

    def aplicar(self, evento):
        try:
            self._aplicar(evento)
        except (ValueError, TypeError, KeyError) as exc:
            self.valido = False
            raise LivroInvalido(str(exc)) from exc

    def _aplicar(self, evento):
        if not isinstance(evento, dict) or evento.get('instrument_name') != self.instrumento:
            raise LivroInvalido('Instrumento do livro incompatível')
        tipo = evento.get('type')
        novo_id = evento.get('change_id')
        timestamp = evento.get('timestamp')
        if tipo not in ('snapshot', 'change') or type(novo_id) is not int or type(timestamp) is not int or timestamp <= 0:
            raise LivroInvalido('Identificação ou horário inválido')
        if tipo == 'change' and (not self.valido or evento.get('prev_change_id') != self.change_id):
            raise LivroInvalido('Lacuna na sequência do livro')
        if tipo == 'change' and (novo_id <= self.change_id or timestamp < self.timestamp):
            raise LivroInvalido('Sequência ou horário do livro regrediu')
        alteracoes = {}
        for lado in ('bids', 'asks'):
            niveis = evento.get(lado)
            if not isinstance(niveis, list):
                raise LivroInvalido('Níveis do livro ausentes')
            alteracoes[lado] = []
            for nivel in niveis:
                if not isinstance(nivel, list) or len(nivel) != 3 or nivel[0] not in ('new', 'change', 'delete'):
                    raise LivroInvalido('Nível de livro inválido')
                acao, preco, quantidade = nivel
                preco = _numero(preco, 'preço')
                quantidade = _numero(quantidade, 'quantidade', zero=acao == 'delete')
                if tipo == 'snapshot' and acao != 'new':
                    raise LivroInvalido('Ação inválida em snapshot')
                alteracoes[lado].append((acao, preco, quantidade))
        novos = {'bids': {} if tipo == 'snapshot' else self.bids.copy(),
                 'asks': {} if tipo == 'snapshot' else self.asks.copy()}
        for lado, niveis in alteracoes.items():
            destino = novos[lado]
            for acao, preco, quantidade in niveis:
                if acao == 'new' and preco in destino:
                    raise LivroInvalido('Criação de nível já existente')
                if acao in ('change', 'delete') and preco not in destino:
                    raise LivroInvalido('Alteração de nível inexistente')
                if acao == 'delete':
                    if quantidade != 0:
                        raise LivroInvalido('Exclusão de nível com quantidade diferente de zero')
                    del destino[preco]
                else:
                    destino[preco] = quantidade
        if novos['bids'] and novos['asks'] and max(novos['bids']) > min(novos['asks']):
            raise LivroInvalido('Livro cruzado: bid superior ao ask')
        self.bids, self.asks = novos['bids'], novos['asks']
        self.change_id = novo_id
        self.timestamp = timestamp
        self.valido = True

    def retrato(self):
        if not self.valido:
            raise LivroInvalido('Livro indisponível ou com lacuna')
        return {'instrumento': self.instrumento, 'change_id': self.change_id,
                'origem_ms': self.timestamp,
                'bids': [[str(p), str(self.bids[p])] for p in sorted(self.bids, reverse=True)],
                'asks': [[str(p), str(self.asks[p])] for p in sorted(self.asks)]}
