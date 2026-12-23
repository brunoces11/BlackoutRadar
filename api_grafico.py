"""API local de leitura para a interface gráfica."""
from contextlib import asynccontextmanager
import logging
from typing import Literal
from fastapi import FastAPI, HTTPException, Query, Request
from pydantic import ValidationError
from dados_grafico import CandleStore, DadosAlterados
from layouts_grafico import Layout, LayoutConflict, load_layout, save_layout
from tempo_real import pagina_atual

@asynccontextmanager
async def ciclo_vida(app):
    app.state.monitor_opcoes = None
    app.state.erro_monitor_opcoes = None
    try:
        from monitor_opcoes import MonitorOpcoes
        monitor = MonitorOpcoes()
        await monitor.iniciar()
        app.state.monitor_opcoes = monitor
    except Exception as exc:
        logging.exception('Não foi possível iniciar o monitor de opções')
        app.state.erro_monitor_opcoes = f'{type(exc).__name__}: {exc}'
    try:
        yield
    finally:
        if app.state.monitor_opcoes is not None:
            await app.state.monitor_opcoes.parar()


app = FastAPI(title='BTC Graph', lifespan=ciclo_vida)
store = CandleStore()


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


@app.get('/api/monitor-opcoes/status')
def status_monitor_opcoes(request: Request):
    monitor = getattr(request.app.state, 'monitor_opcoes', None)
    if monitor is None:
        raise HTTPException(status_code=503, detail=getattr(request.app.state, 'erro_monitor_opcoes', None)
                            or 'Monitor de opções indisponível')
    return {'monitor': dict(monitor.situacao), 'livros': dict(monitor.livros.status)}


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
