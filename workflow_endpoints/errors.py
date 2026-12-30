"""Errors that are reported to the caller."""


def explain(error):
    """An exception as text for the log. Its repr can hold request headers, and so the user's token."""
    return f"{type(error).__name__}: {error}"


class Refused(Exception):
    """A request that can't be carried out, with a reason the caller can act on."""

    def __init__(self, status, code, message, param=None):
        super().__init__(message)
        self.status = status
        self.body = {"code": code, "message": message}
        if param:
            self.body["param"] = param
