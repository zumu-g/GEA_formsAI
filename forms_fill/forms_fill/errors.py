"""Typed errors. Shells (CLI/API) convert these to stderr / HTTP status."""

from __future__ import annotations


class FormsFillError(Exception):
    """Base for all expected, user-facing failures."""


class UnknownFormError(FormsFillError):
    """Requested form key is not in the registry."""


class ProviderConfigError(FormsFillError):
    """Data provider is misconfigured (e.g. missing API key)."""


class MissingIdentifiersError(FormsFillError):
    """Caller sent no lot_id/tenancy_id for a form that needs a tenancy fetch."""


class TenancyNotFoundError(FormsFillError):
    """No tenancy/property matched the supplied identifiers."""


class RenderError(FormsFillError):
    """Document or PDF rendering failed."""


class UpstreamError(FormsFillError):
    """A data provider's upstream service failed (e.g. 5xx after retries)."""


class ProviderContractError(FormsFillError):
    """A provider response was missing a key the contract guarantees."""


class SearchUnsupportedError(FormsFillError):
    """The selected data provider cannot search lots by address."""


class FetchUnsupportedError(FormsFillError):
    """The selected data provider can find a property but not its contact/
    tenancy details — the caller should fall back to manual field entry
    rather than treat this as an upstream failure."""


class ApplicationAiError(FormsFillError):
    """applicationAI lookup failed. ``code`` is the only thing callers expose."""

    def __init__(self, code: str) -> None:
        super().__init__(code)
        self.code = code


class UnconfirmedItemsError(FormsFillError):
    """The PM has not confirmed every review item for a lease (R11, KTD7)."""

    def __init__(self, items: list[str]) -> None:
        super().__init__(f"PM has not confirmed: {', '.join(items)}")
        self.items = items


class MissingParticularsError(FormsFillError):
    """Contract of sale particulars are missing or invalid."""

    def __init__(self, items: list[str]) -> None:
        super().__init__(f"Missing contract particulars: {', '.join(items)}")
        self.items = items


class ContractLayoutError(FormsFillError):
    """A Particulars of Sale label could not be placed safely on the contract PDF.

    ``reason`` is one of "missing", "ambiguous" or "no_text_layer"; the
    locator refuses rather than guess a position (U2, KTD3).
    """

    def __init__(self, item: str, reason: str) -> None:
        super().__init__(f"{item}: {reason}")
        self.item = item
        self.reason = reason


class VerifyError(FormsFillError):
    """A written contract value did not re-extract from the saved PDF (R7)."""

    def __init__(self, item: str) -> None:
        super().__init__(f"{item}: verify failed")
        self.item = item


class ContractTooLargeError(FormsFillError):
    """The filled contract is too big to email; nothing was sent."""

    def __init__(self, size: int) -> None:
        super().__init__(f"contract is {size} bytes, too large to email")
        self.size = size


class DeliveryError(FormsFillError):
    """The email provider did not confirm acceptance of the contract email."""
