"""Errors the interface can show to a person as they are."""


class ArthanetraError(Exception):
    """Base class. `code` is stable for programs, `str(error)` is for people."""

    code = "error"
    http_status = 400


class UnknownCompany(ArthanetraError):
    code = "unknown_company"
    http_status = 404


class NotFound(ArthanetraError):
    code = "not_found"
    http_status = 404


class InvalidDocument(ArthanetraError):
    code = "invalid_document"
    http_status = 422


class TooLarge(InvalidDocument):
    """Trying again does not help."""


class DuplicateReport(ArthanetraError):
    code = "duplicate_report"
    http_status = 409


class BlockedSource(ArthanetraError):
    code = "blocked_source"
    http_status = 403


class NotThere(BlockedSource):
    """The site works, but it has no file at this address."""


class NotAuthorised(ArthanetraError):
    code = "not_authorised"
    http_status = 401


class NotAvailable(ArthanetraError):
    """An optional component (OCR, embeddings, language model) is missing."""

    code = "not_available"
    http_status = 503
