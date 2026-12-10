"""Input validation. Only values that went through here ever reach a URL.

``Cnpj`` and ``Cep`` are distinct types: mypy refuses a raw ``str`` where one of
them is expected, so the client adapter cannot be called with unchecked input.
"""

from __future__ import annotations

import re
from typing import NewType

from br_docs_validator import InvalidDocumentError, cnpj

from .errors import InvalidInputError

Cnpj = NewType("Cnpj", str)
"""14 characters: 12 of ``[0-9A-Z]`` and 2 check digits, no mask."""

Cep = NewType("Cep", str)
"""Exactly 8 ASCII digits, no mask."""

# [0-9], not \d: \d also matches Arabic-Indic and full-width digits.
_CEP = re.compile(r"[0-9]{5}-?[0-9]{3}")


def parse_cnpj(raw: str) -> Cnpj:
    """Validate a numeric or alphanumeric CNPJ, with or without mask."""
    try:
        return Cnpj(cnpj.normalize(raw))
    except InvalidDocumentError:
        raise InvalidInputError("invalid_cnpj", "CNPJ inválido.") from None


def parse_cep(raw: str) -> Cep:
    """Validate a CEP written as ``01001000`` or ``01001-000``."""
    if not _CEP.fullmatch(raw):
        raise InvalidInputError("invalid_cep", "CEP inválido: use 8 dígitos, como 01001-000.")
    return Cep(raw.replace("-", ""))
