class EngineError(Exception):
    """A safe error to serialize; exception causes must never be returned to callers."""

    def __init__(self, code: str, message: str, status: int = 502, retryable: bool = False):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = status
        self.retryable = retryable
