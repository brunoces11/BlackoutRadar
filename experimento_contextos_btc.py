"""Experimento reproduzível; a referência permanece o método principal.

Critério fixado antes da avaliação: MAE e interval score pelo menos 5% menores
que os da referência em seleção E teste, com cobertura >= 80% em ambos.
K é escolhido por menor interval score em validação interna de 2022. Nada é
ajustado com seleção ou teste. Não são estimadas probabilidades implícitas.
"""
from datetime import datetime, timedelta, timezone
import math
from pathlib import Path
import statistics

from avaliacao_referencia_btc import _fechamentos, avaliar, TREINO, SELECAO, TESTE, HORIZONTE, ALFA
from referencia_btc import _quantil

INTERNO = datetime(2022, 1, 1, 8, tzinfo=timezone.utc)
KS = (20, 40, 80)
DELTA = timedelta(days=HORIZONTE)


def atributos(precos, t):
    """Fechamentos conhecidos até t; duração é faixa móvel observável de 10%."""
    try:
        p = [precos[t - timedelta(days=i)] for i in range(61)]
    except KeyError as exc:
        raise ValueError('Histórico insuficiente para atributos') from exc
    logs = [math.log(x) for x in p]
    retornos = [logs[i] - logs[i+1] for i in range(20)]
    janela = p[:20]
    minimo, maximo = min(janela), max(janela)
    duracao = 1
    for valor in p[1:]:
        minimo_d = min(p[:duracao+1])
        maximo_d = max(p[:duracao+1])
        if maximo_d / minimo_d > 1.10:
            break
        duracao += 1
    return (logs[0]-logs[1], logs[0]-logs[5], logs[0]-logs[20],
            statistics.pstdev(retornos), math.log(maximo/minimo),
            (p[0]-minimo)/(maximo-minimo) if maximo > minimo else 0.5,
            duracao / 60.0)


def treinar(precos, corte):
    """Rótulos sem sobreposição; fronteira estrita e normalização só no treino."""
    t = TREINO + timedelta(days=60)
    casos = []
    while t + DELTA < corte:
        if t not in precos or t + DELTA not in precos:
            raise ValueError('Fechamento ausente no treino')
        casos.append((t, atributos(precos, t), math.log(precos[t+DELTA]/precos[t])))
        t += DELTA
    if len(casos) < max(KS):
        raise ValueError('Amostra de treino insuficiente para vizinhança')
    colunas = tuple(zip(*(x[1] for x in casos)))
    medias = tuple(statistics.mean(c) for c in colunas)
    escalas = tuple(statistics.pstdev(c) or 1.0 for c in colunas)
    return casos, medias, escalas


def prever(modelo, vetor, preco, k):
    casos, medias, escalas = modelo
    if k not in KS or len(casos) < k:
        raise ValueError('Vizinhança inválida ou insuficiente')
    def distancia(caso):
        return sum(((a-b)/s)**2 for a, b, s in zip(caso[1], vetor, escalas))
    vizinhos = sorted(casos, key=lambda caso: (distancia(caso), caso[0]))[:k]
    retornos = sorted(c[2] for c in vizinhos)
    return tuple(preco * math.exp(_quantil(retornos, q)) for q in (0.05, 0.5, 0.95))


def periodo(precos, modelo, instantes, k):
    resultados = []
    for inicio, fim in instantes:
        t, destino = datetime.fromisoformat(inicio), datetime.fromisoformat(fim)
        if destino != t + DELTA:
            raise ValueError('Horizonte incompatível')
        atual, real = precos[t], precos[destino]
        baixo, centro, alto = prever(modelo, atributos(precos, t), atual, k)
        score = alto - baixo + (2/ALFA)*(max(baixo-real, 0)+max(real-alto, 0))
        sinal = lambda x: (x > 0) - (x < 0)
        resultados.append((abs(centro-real), sinal(centro-atual) == sinal(real-atual),
                           baixo <= real <= alto, alto-baixo, score))
    if not resultados:
        raise ValueError('Período sem observações')
    medias = [statistics.mean(col) for col in zip(*resultados)]
    return dict(n=len(resultados), mae_centro_usd=medias[0], direcao_centro=medias[1],
                cobertura=medias[2], largura_media_usd=medias[3], interval_score_usd=medias[4],
                instantes=tuple(instantes))


def avaliar_experimento(path):
    precos = _fechamentos(path)
    modelo_interno = treinar(precos, INTERNO)
    instantes_internos = []
    t = INTERNO
    while t + DELTA < SELECAO:
        instantes_internos.append((t.isoformat(), (t+DELTA).isoformat()))
        t += DELTA
    validacao = {k: periodo(precos, modelo_interno, instantes_internos, k) for k in KS}
    escolhido = min(KS, key=lambda k: (validacao[k]['interval_score_usd'], k))
    modelo = treinar(precos, SELECAO)
    referencia = avaliar(path)
    selecao = periodo(precos, modelo, referencia['selecao']['instantes'], escolhido)
    teste = periodo(precos, modelo, referencia['teste_final']['instantes'], escolhido)
    def melhora(exp, ref):
        return (exp['mae_centro_usd'] <= .95*ref['mae_centro_usd'] and
                exp['interval_score_usd'] <= .95*ref['interval_score_usd'] and exp['cobertura'] >= .80)
    aprovado = melhora(selecao, referencia['selecao']) and melhora(teste, referencia['teste_final'])
    return {'k': escolhido, 'validacao_interna': validacao, 'n_treino': len(modelo[0]),
            'ultimo_rotulo_fim': (modelo[0][-1][0]+DELTA).isoformat(),
            'selecao': selecao, 'teste_final': teste, 'referencia': referencia,
            'criterio': 'MAE e interval score >=5% melhores na seleção e teste; cobertura >=80% em ambos',
            'decisao': 'elegível para revisão; referência continua padrão' if aprovado else 'manter experimental; referência continua padrão',
            'limitacoes': 'Retornos de treino e avaliação sem sobreposição de horizontes; atributos e episódios podem ser dependentes. n não é tamanho efetivo independente. RVOL omitido por cobertura não validada. Duração é proxy de faixa de fechamento de 10%, limitada a 61 sessões; não é etiqueta de consolidação retrospectiva.'}


if __name__ == '__main__':
    import json
    print(json.dumps(avaliar_experimento(Path(__file__).with_name('btc_ohlc_deribit_puro.csv')), indent=2, ensure_ascii=False))
