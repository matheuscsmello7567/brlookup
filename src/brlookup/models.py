"""Public response models: the contract this API promises, independent of BrasilAPI.

Only a curated set of fields is exposed. Partner names (QSA), e-mail and phone
numbers are left out on purpose: they are personal data and nobody asked for them.
"""

from __future__ import annotations

from datetime import date

from pydantic import BaseModel, ConfigDict, Field


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class Activity(_Model):
    code: str = Field(examples=["6201501"], description="CNAE code.")
    description: str | None = Field(default=None, examples=["Desenvolvimento de programas"])


class CompanyAddress(_Model):
    street: str | None = Field(default=None, examples=["RUA DAS FLORES"])
    number: str | None = Field(default=None, examples=["100"])
    complement: str | None = None
    district: str | None = Field(default=None, examples=["CENTRO"])
    city: str | None = Field(default=None, examples=["SAO PAULO"])
    state: str | None = Field(default=None, examples=["SP"])
    cep: str | None = Field(default=None, examples=["01001000"])


class Company(_Model):
    cnpj: str = Field(examples=["11222333000181"], description="Unmasked CNPJ.")
    legal_name: str = Field(examples=["EMPRESA EXEMPLO LTDA"], description="Razão social.")
    trade_name: str | None = Field(default=None, description="Nome fantasia.")
    status: str | None = Field(default=None, examples=["ATIVA"], description="Situação.")
    opened_on: date | None = Field(default=None, description="Início de atividade.")
    legal_nature: str | None = Field(default=None, description="Natureza jurídica.")
    size: str | None = Field(default=None, examples=["MICRO EMPRESA"], description="Porte.")
    main_activity: Activity | None = Field(default=None, description="CNAE principal.")
    headquarters: bool | None = Field(default=None, description="Matriz (true) ou filial.")
    address: CompanyAddress


class Address(_Model):
    cep: str = Field(examples=["01001000"])
    state: str = Field(examples=["SP"])
    city: str = Field(examples=["São Paulo"])
    district: str | None = Field(default=None, examples=["Sé"])
    street: str | None = Field(default=None, examples=["Praça da Sé"])
    ibge_city_code: str | None = Field(default=None, examples=["3550308"])
    latitude: float | None = None
    longitude: float | None = None


class ErrorBody(_Model):
    code: str = Field(examples=["not_found"], description="Stable, machine-readable.")
    message: str = Field(examples=["Registro não encontrado na BrasilAPI."])


class Health(_Model):
    status: str = Field(examples=["ok"])
