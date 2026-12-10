"""Domain errors. They carry a stable machine code and a fixed pt-BR message.

Messages never include the value the client sent nor anything the upstream said:
both could end up in logs or be echoed to other clients.
"""

from __future__ import annotations


class BrLookupError(Exception):
    """Base of every error this app turns into an HTTP answer."""

    code = "lookup_error"
    message = "Falha na consulta."

    def __init__(self) -> None:
        super().__init__(self.message)


class InvalidInputError(BrLookupError):
    def __init__(self, code: str, message: str) -> None:
        self.code = code
        self.message = message
        super().__init__()


class NotFoundError(BrLookupError):
    code = "not_found"
    message = "Registro não encontrado na BrasilAPI."


class UpstreamRejectedError(BrLookupError):
    code = "upstream_rejected"
    message = "A BrasilAPI recusou o valor informado."


class UpstreamRateLimitedError(BrLookupError):
    code = "upstream_rate_limited"
    message = "A BrasilAPI limitou as consultas. Tente novamente mais tarde."

    def __init__(self, retry_after: int) -> None:
        self.retry_after = retry_after
        super().__init__()


class UpstreamUnavailableError(BrLookupError):
    code = "upstream_unavailable"
    message = "A BrasilAPI está indisponível no momento."


class UpstreamTimeoutError(BrLookupError):
    code = "upstream_timeout"
    message = "A BrasilAPI demorou demais para responder."


class UpstreamBadPayloadError(BrLookupError):
    code = "upstream_bad_payload"
    message = "A BrasilAPI respondeu em um formato inesperado."
