"""Leitura local e conservadora do cadastro de instrumentos da Deribit.

O CSV legado não contém data de coleta e o coletor pode atribuir ativo=True
por padrão. O chamador deve fornecer evidência externa para esses dois fatos;
nem a data de modificação do arquivo nem dias_restantes são evidência.
"""

import csv
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path


@dataclass(frozen=True)
class Instrumento:
    nome: str
    vencimento_utc: datetime
    strike_usd: Decimal
    ativo_registrado: bool
    dias_restantes: float


@dataclass(frozen=True)
class Cadastro:
    estado: str  # atual, desatualizado, desconhecido, ausente ou invalido
    instrumentos: tuple[Instrumento, ...] = ()
    elegiveis: tuple[Instrumento, ...] = ()
    erros: tuple[str, ...] = ()
    completo_verificado: bool = False
    coletado_em: datetime | None = None

    def consultar(self, nome: str) -> str:
        """Classifica uma PUT sem afirmar ausência em cadastro não confiável."""
        item = next((i for i in self.instrumentos if i.nome == nome), None)
        if item is None:
            return "ausente" if self.estado == "atual" and self.completo_verificado else "indeterminado"
        if item.dias_restantes <= 0:
            return "expirado"
        if self.estado != "atual":
            return "indeterminado"
        return "ativo" if item in self.elegiveis else "inativo"


def _utc(valor: datetime, nome: str) -> datetime:
    if not isinstance(valor, datetime) or valor.tzinfo is None or valor.utcoffset() is None:
        raise ValueError(f"{nome} deve conter fuso horário")
    return valor.astimezone(timezone.utc)


def ler_cadastro(caminho, *, agora=None, coletado_em=None,
                 validade=timedelta(hours=24), estado_ativo_verificado=False,
                 cadastro_completo_verificado=False):
    """Lê sem modificar o CSV. Validade e evidências são fornecidas pelo chamador.

    `estado_ativo_verificado` só deve ser True se a origem comprovar que todos
    os valores de ativo são reais, não valores padrão do coletor legado.
    A ausência só é conclusiva se a completude também estiver comprovada.
    Um lote inválido não disponibiliza seleção parcial.
    """
    agora = _utc(agora if agora is not None else datetime.now(timezone.utc), "agora")
    if not isinstance(validade, timedelta) or validade <= timedelta(0):
        raise ValueError("validade deve ser um timedelta positivo")
    if not isinstance(estado_ativo_verificado, bool):
        raise ValueError("estado_ativo_verificado deve ser booleano")
    if not isinstance(cadastro_completo_verificado, bool):
        raise ValueError("cadastro_completo_verificado deve ser booleano")
    if coletado_em is None:
        estado = "desconhecido"
    else:
        coletado_em = _utc(coletado_em, "coletado_em")
        if coletado_em > agora:
            raise ValueError("coletado_em não pode estar no futuro")
        estado = "atual" if agora - coletado_em <= validade else "desatualizado"
    if estado == "atual" and not estado_ativo_verificado:
        estado = "desconhecido"

    obrigatorios = {"instrument_name", "kind", "data_vencimento_utc", "strike", "option_type", "ativo"}
    itens = []
    vistos = set()
    try:
        with Path(caminho).open(encoding="utf-8-sig", newline="") as arquivo:
            leitor = csv.DictReader(arquivo, strict=True)
            campos = leitor.fieldnames
            if not campos or len(campos) != len(set(campos)) or not obrigatorios.issubset(campos):
                return Cadastro("invalido", erros=("Cabeçalho ausente, duplicado ou incompleto",))
            for linha, row in enumerate(leitor, 2):
                if None in row or any(v is None for v in row.values()):
                    raise ValueError(f"Linha {linha}: número de campos inválido")
                nome = row["instrument_name"].strip()
                if not nome or nome in vistos:
                    raise ValueError(f"Linha {linha}: nome vazio ou duplicado: {nome}")
                vistos.add(nome)
                kind = row["kind"].strip().lower()
                if kind not in ("option", "future"):
                    raise ValueError(f"Linha {linha}: tipo de instrumento inválido")
                if kind == "future":
                    continue
                tipo = row["option_type"].strip().lower()
                if tipo not in ("put", "call"):
                    raise ValueError(f"Linha {linha}: tipo de opção inválido")
                ativo = row["ativo"].strip().lower()
                if ativo not in ("true", "false"):
                    raise ValueError(f"Linha {linha}: estado ativo desconhecido")
                try:
                    strike = Decimal(row["strike"].strip())
                    vencimento = datetime.strptime(row["data_vencimento_utc"].strip(), "%Y-%m-%d %H:%M:%S UTC").replace(tzinfo=timezone.utc)
                except (InvalidOperation, ValueError) as exc:
                    raise ValueError(f"Linha {linha}: strike ou vencimento inválido") from exc
                if not strike.is_finite() or strike <= 0:
                    raise ValueError(f"Linha {linha}: strike deve ser positivo e finito")
                partes = re.fullmatch(r"BTC-(\d{1,2}[A-Z]{3}\d{2})-(\d+(?:\.\d+)?)-([PC])", nome)
                try:
                    token = partes[1] if partes else ""
                    meses = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")
                    data_nome = date(2000 + int(token[-2:]), meses.index(token[-5:-2]) + 1, int(token[:-5]))
                except (ValueError, IndexError):
                    data_nome = None
                if (not partes or data_nome != vencimento.date() or Decimal(partes[2]) != strike
                        or partes[3] != ("P" if tipo == "put" else "C")):
                    raise ValueError(f"Linha {linha}: nome e dados da opção são inconsistentes")
                if tipo == "put":
                    itens.append(Instrumento(nome, vencimento, strike, ativo == "true", (vencimento - agora).total_seconds() / 86400))
            if not vistos:
                return Cadastro("invalido", erros=("Cadastro vazio",))
    except FileNotFoundError:
        return Cadastro("ausente", erros=("Arquivo de cadastro ausente",))
    except (OSError, UnicodeError, csv.Error, ValueError) as exc:
        return Cadastro("invalido", erros=(str(exc),))
    elegiveis = tuple(i for i in itens if estado == "atual" and i.ativo_registrado and i.dias_restantes > 0)
    return Cadastro(estado, tuple(itens), elegiveis, completo_verificado=cadastro_completo_verificado, coletado_em=coletado_em)
