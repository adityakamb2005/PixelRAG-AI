from uuid import uuid4


class APIError(Exception):
    def __init__(self, status: int, code: str, message: str, retryable: bool = False):
        self.status, self.code, self.message, self.retryable = (
            status,
            code,
            message,
            retryable,
        )
        super().__init__(code)

    def body(self) -> dict:
        return {
            "error": {
                "code": self.code,
                "message": self.message,
                "request_id": str(uuid4()),
                "retryable": self.retryable,
            }
        }


def missing() -> APIError:
    return APIError(404, "not_found", "Resource not found.")


def conflict(message: str = "Resource is not ready.") -> APIError:
    return APIError(409, "conflict", message)
