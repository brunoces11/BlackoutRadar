import csv
from datetime import datetime, timedelta, timezone
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import referencia_horaria_btc as r
from coletar_horario_deribit import FIELDS
from volume_deribit import HOUR_MS, DERIBIT_SOURCE, atomic_csv, iso

UTC=timezone.utc
START=1534240800000

def row(ts, price=100, closed='true'):
    return {'timestamp_ms':ts,'candle_start_utc':iso(ts),'candle_end_utc':iso(ts+HOUR_MS),
            'candle_closed':closed,'source':DERIBIT_SOURCE,'instrument_name':'BTC-PERPETUAL',
            'open':price,'high':price,'low':price,'close':price,'volume_btc':1,'volume_usd':price}

class TestReferenciaHoraria(unittest.TestCase):
    def setUp(self):
        self.t=tempfile.TemporaryDirectory(); self.addCleanup(self.t.cleanup); self.path=Path(self.t.name)/'h.csv'
    def test_retorno_conhecido_corte_e_candle_aberto(self):
        rows=[row(START+i*HOUR_MS, 100*2**i) for i in range(8)]
        rows[-1]['candle_closed']='false'; atomic_csv(self.path,FIELDS,rows)
        start=datetime.fromtimestamp((START+HOUR_MS)/1000,UTC)
        cutoff=datetime.fromtimestamp((START+8*HOUR_MS)/1000,UTC)
        result=r.calcular_referencia_horaria(self.path,start,cutoff,2,minimo_amostra=2)
        self.assertEqual(result['tamanho_amostra'],5)
        self.assertEqual(result['referencia_utc'],cutoff-timedelta(hours=1))
        self.assertAlmostEqual(result['quantis'][1][1],6400)
        self.assertAlmostEqual(result['mediana_log'],2*__import__('math').log(2))
        self.assertEqual(result['resolucao'],'horária (1 hora UTC)')
    def test_lacuna_recusada_e_futuro_nao_interfere(self):
        rows=[row(START+i*HOUR_MS,100+i) for i in range(8)]
        start=datetime.fromtimestamp((START+HOUR_MS)/1000,UTC)
        cutoff=datetime.fromtimestamp((START+6*HOUR_MS)/1000,UTC)
        atomic_csv(self.path,FIELDS,rows)
        before=r.calcular_referencia_horaria(self.path,start,cutoff,2,minimo_amostra=2)
        rows[7]['close']='invalido'; atomic_csv(self.path,FIELDS,rows)
        self.assertEqual(before,r.calcular_referencia_horaria(self.path,start,cutoff,2,minimo_amostra=2))
        del rows[2]; atomic_csv(self.path,FIELDS,rows)
        with self.assertRaises(ValueError): r.calcular_referencia_horaria(self.path,start,cutoff,2,minimo_amostra=2)
    def test_avaliacao_cortes_e_horizonte(self):
        begin=datetime(2018,12,31,8,tzinfo=UTC); count=24*365*8
        ts=int(begin.timestamp()*1000)
        points=[(ts+i*HOUR_MS,100+i/100000) for i in range(count)]
        with patch.object(r,'_fechamentos',side_effect=lambda path,cutoff: [(t,v) for t,v in points if t+HOUR_MS<=int(cutoff.timestamp()*1000)]):
            result=r.avaliar_horario(self.path)
        self.assertLess(result['treino_ultimo_fim'],r.SELECAO.isoformat())
        self.assertEqual(result['horizonte_horas'],240)
        for name in ('selecao','teste_final'):
            for a,b in result[name]['instantes']:
                self.assertEqual(datetime.fromisoformat(b)-datetime.fromisoformat(a),timedelta(hours=240))
        self.assertLess(result['selecao']['ultimo_fim'],r.TESTE.isoformat())

if __name__=='__main__': unittest.main()
