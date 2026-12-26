"""API local de leitura para a interface gráfica."""
from typing import Annotated, Literal
from fastapi import FastAPI, HTTPException, Query, Request, WebSocket
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from dados_grafico import CandleStore, DadosAlterados
from layouts_grafico import Layout, LayoutConflict, load_layout, save_layout
from tempo_real import pagina_atual
from opcoes_sob_demanda import catalogo, resumos, negocios, candle_opcao, candle_diario_opcao, transmitir, transmitir_cadeia, projetar_opcoes

app = FastAPI(title='BTC Graph')
store = CandleStore()


class PedidoProjecao(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True, allow_inf_nan=False)
    instrumentos: list[Annotated[str, Field(min_length=1, max_length=100)]] = Field(min_length=1, max_length=100)
    instante: float = Field(gt=0, le=253402300799)
    preco_btc: float = Field(gt=0)


@app.post('/api/opcoes/projecao')
def projecao_opcoes(pedido: PedidoProjecao):
    try:
        return projetar_opcoes(pedido.instrumentos, pedido.instante, pedido.preco_btc)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (OSError, RuntimeError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.get('/api/layout')
def get_layout():
    try:
        return load_layout()
    except (OSError, ValueError, ValidationError) as exc:
        raise HTTPException(status_code=503, detail='Não foi possível ler o layout salvo.') from exc


@app.put('/api/layout')
def put_layout(layout: Layout, request: Request):
    origin = request.headers.get('origin')
    if origin and origin not in ('http://127.0.0.1:5173', 'http://localhost:5173'):
        raise HTTPException(status_code=403, detail='Origem não autorizada.')
    try:
        return save_layout(layout)
    except LayoutConflict as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (OSError, ValueError, ValidationError) as exc:
        raise HTTPException(status_code=503, detail='Não foi possível salvar o layout.') from exc


@app.get('/api/health')
def health():
    return {'status': 'ok'}


@app.get('/api/opcoes/catalogo')
def catalogo_opcoes(atualizar: bool = False):
    try:
        return catalogo(atualizar=atualizar)
    except (OSError, ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.get('/api/opcoes/resumos')
def resumos_opcoes(moeda: Literal['BTC', 'USDC']):
    try:
        return resumos(moeda)
    except (OSError, ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.get('/api/opcoes/negocios')
def negocios_opcoes(instrumento: str = Query(max_length=100), antes: int | None = Query(None, ge=1), limite: int = Query(100, ge=1, le=500)):
    try:
        return negocios(instrumento, antes, limite)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (OSError, RuntimeError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.get('/api/opcoes/candle')
def candle_opcoes(instrumento: str = Query(max_length=100), inicio: int = Query(ge=0),
                  resolucao: Literal['15M', '30M', '1H', '2H', '4H', '8H', '12H', '1D', '1W'] = '1D'):
    try:
        return candle_opcao(instrumento, inicio, resolucao)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (OSError, RuntimeError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.get('/api/opcoes/diario')
def diario_opcoes(instrumento: str = Query(max_length=100), instante: int = Query(ge=0),
                  fuso: Literal['UTC', 'America/Sao_Paulo'] = 'UTC'):
    try:
        return candle_diario_opcao(instrumento, instante, fuso)
    except (ValueError, OverflowError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except (OSError, RuntimeError) as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@app.websocket('/api/opcoes/ao-vivo')
async def opcoes_ao_vivo(websocket: WebSocket, instrumento: str):
    await transmitir(websocket, instrumento)


@app.websocket('/api/opcoes/cadeia-ao-vivo')
async def cadeia_opcoes_ao_vivo(websocket: WebSocket, vencimento: int):
    await transmitir_cadeia(websocket, vencimento)


@app.get('/api/live-candles')
def live_candles(resolution: Literal['15M', '30M', '1H', '2H', '4H', '8H', '12H', '1D', '1W'] = '1D',
                 limit: int = Query(2000, ge=1, le=2000), before: int | None = Query(None, ge=0),
                 version: str | None = None):
    try:
        return pagina_atual(resolution, limit, before, version)
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=503, detail=f'Dados atuais indisponíveis: {exc}') from exc


@app.get('/api/candles')
def candles(resolution: Literal['15M', '30M', '1H', '2H', '4H', '8H', '12H', '1D', '1W'] = '1D', limit: int = Query(2000, ge=1, le=2000),
            before: int | None = Query(None, ge=0), version: str | None = None):
    try:
        return store.pagina(resolution, limit, before, version)
    except DadosAlterados as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except (OSError, ValueError) as exc:
        raise HTTPException(status_code=503, detail=f'Dados indisponíveis: {exc}') from exc
