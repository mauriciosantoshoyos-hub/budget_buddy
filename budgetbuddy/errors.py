"""User-facing and internal errors."""


class BudgetError(Exception):
    """Shown to the user as a short message."""


class ValidationError(BudgetError):
    """A save was refused; nothing was written."""


class SchemaTooNewError(BudgetError):
    """This app is older than the database."""


class BookError(BudgetError):
    """GnuCash book could not be used."""


class DatabaseDamagedError(BudgetError):
    """The database file failed its integrity check or isn't an app database."""
