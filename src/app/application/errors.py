class ApplicationError(Exception):
    """Base class for expected use-case failures."""


class NotFoundError(ApplicationError):
    """Report that a requested resource does not exist or is not visible to the caller."""


class ConflictError(ApplicationError):
    """Report that a request conflicts with the stored state."""


class DependencyUnavailableError(ApplicationError):
    """Report that an external dependency needed by the use case cannot be reached."""
