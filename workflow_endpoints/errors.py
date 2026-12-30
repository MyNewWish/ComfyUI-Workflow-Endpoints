"""Errors that are reported to the caller."""


class Refused(Exception):
    """A request that can't be carried out, with a reason the caller can act on."""

    def __init__(self, status, code, message, param=None):
        super().__init__(message)
        self.status = status
        self.body = {"code": code, "message": message}
        if param:
            self.body["param"] = param
