class DomainError(Exception):
    """Base class for business rule violations raised by domain models."""


class InvalidInputError(DomainError):
    """Reject a value that violates a domain rule."""


class InvalidStateError(DomainError):
    """Reject an operation that the current state of an entity does not allow."""
