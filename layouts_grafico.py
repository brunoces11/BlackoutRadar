"""Persistência local do layout padrão, com revisão e substituição atômica."""
import json
import os
import tempfile
import uuid
from pathlib import Path
from threading import Lock
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, model_validator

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
    id: str = Field(default_factory=lambda: str(uuid.uuid4()), min_length=1, max_length=80)
    color: str = Field(default='#7db5ff', pattern=r'^#[0-9a-fA-F]{6}$')
    opacity: int = Field(default=100, ge=0, le=100)
    line_width: Literal[0.5, 1, 2, 3, 4, 5, 6] = 1
    line_style: Literal['solid', 'dashed', 'dotted', 'long-dashed'] = 'solid'


class OptionState(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    selectedStrikes: dict[str, list[str]] = Field(default_factory=dict)
    compactDates: list[str] = Field(default_factory=list)
    markingOptions: bool = False
    optionPoints: list[dict[str, JsonValue]] = Field(default_factory=list, max_length=10000)
    openExpiry: str | None = None


class Layout(BaseModel):
    model_config = ConfigDict(extra='forbid')
    schema_version: Literal[1, 2] = 2
    id: Literal['default'] = 'default'
    revision: int = Field(default=0, ge=0)
    resolution: Literal['15M', '30M', '1H', '2H', '4H', '8H', '12H', '1D', '1W'] = '1D'
    time_zone: Literal['UTC', 'America/Sao_Paulo'] = 'UTC'
    drawings: list[Drawing] = Field(default_factory=list, max_length=10000)
    options: OptionState | None = None

    @model_validator(mode='before')
    @classmethod
    def migrate_drawings(cls, value):
        if not isinstance(value, dict) or value.get('schema_version', 1) != 1:
            return value
        value = dict(value)
        value['drawings'] = [dict(item, id=str(uuid.uuid5(uuid.NAMESPACE_URL, f'btc-graph:legacy:{index}'))) if isinstance(item, dict) and 'id' not in item else item for index, item in enumerate(value.get('drawings', []))]
        return value

    @model_validator(mode='after')
    def unique_drawing_ids(self):
        if len({drawing.id for drawing in self.drawings}) != len(self.drawings):
            raise ValueError('IDs de desenhos duplicados')
        return self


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
        options = layout.options if 'options' in layout.model_fields_set else current.options
        updated = layout.model_copy(update={'revision': current.revision + 1, 'schema_version': 2, 'options': options})
        _write(path, updated)
        return updated
