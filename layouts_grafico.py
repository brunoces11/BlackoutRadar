"""Persistência local do layout padrão, com revisão e substituição atômica."""
import json
import os
import tempfile
from pathlib import Path
from threading import Lock
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

LAYOUT_DIR = Path(__file__).resolve().parent / 'dados_layouts'
_lock = Lock()


class Anchor(BaseModel):
    model_config = ConfigDict(extra='forbid')
    time: int
    price: float = Field(gt=0, allow_inf_nan=False)


class Drawing(BaseModel):
    model_config = ConfigDict(extra='forbid')
    tool: Literal['trend', 'horizontal', 'rectangle', 'fibonacci']
    first: Anchor
    second: Anchor


class Layout(BaseModel):
    model_config = ConfigDict(extra='forbid')
    schema_version: Literal[1] = 1
    id: Literal['default'] = 'default'
    revision: int = Field(default=0, ge=0)
    resolution: Literal['15M', '30M', '1H', '2H', '4H', '12H', '1D', '1W'] = '1D'
    time_zone: Literal['UTC', 'America/Sao_Paulo'] = 'UTC'
    drawings: list[Drawing] = Field(default_factory=list, max_length=10000)


class LayoutConflict(Exception):
    pass


def _read(path: Path) -> Layout:
    with path.open('r', encoding='utf-8') as source:
        return Layout.model_validate(json.load(source))


def _write(path: Path, layout: Layout) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode='w', encoding='utf-8', dir=path.parent, prefix='.layout-', suffix='.tmp', delete=False) as target:
            temporary = target.name
            json.dump(layout.model_dump(), target, ensure_ascii=False, indent=2, allow_nan=False)
            target.flush()
            os.fsync(target.fileno())
        os.replace(temporary, path)
        temporary = None
    finally:
        if temporary is not None:
            try:
                os.unlink(temporary)
            except FileNotFoundError:
                pass


def load_layout() -> Layout:
    path = LAYOUT_DIR / 'default.json'
    with _lock:
        if not path.exists():
            layout = Layout()
            _write(path, layout)
            return layout
        return _read(path)


def save_layout(layout: Layout) -> Layout:
    path = LAYOUT_DIR / 'default.json'
    with _lock:
        current = _read(path)
        if current.revision != layout.revision:
            raise LayoutConflict('O layout foi alterado em outra sessão.')
        updated = layout.model_copy(update={'revision': current.revision + 1})
        _write(path, updated)
        return updated
