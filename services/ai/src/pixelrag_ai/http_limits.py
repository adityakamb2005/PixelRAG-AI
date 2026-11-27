"""Small shared bounds for trusted-service HTTP bodies; never include remote text."""
import re

import httpx

READ_CHUNK_SIZE = 65_536


class ResponseLimitError(ValueError):
    def __init__(self, code: str):
        self.code = code
        super().__init__(code)


def check_response_headers(headers: httpx.Headers, maximum: int) -> int | None:
    if type(maximum) is not int or maximum < 0:
        raise ValueError("invalid_response_limit")
    encodings = headers.get_list("content-encoding")
    if encodings and (len(encodings) != 1 or encodings[0].strip(" \t").lower() != "identity"):
        # Check BEFORE entering an HTTPX decoded iterator, so compression cannot
        # inflate a tiny wire chunk beyond the allowed memory budget.
        raise ResponseLimitError("unexpected_response_encoding")
    lengths = headers.get_list("content-length")
    if not lengths:
        return None
    if len(lengths) != 1 or re.fullmatch(r"[0-9]{1,20}", lengths[0].strip(" \t")) is None:
        raise ResponseLimitError("invalid_response_headers")
    declared = int(lengths[0].strip(" \t"))
    if declared > maximum:
        raise ResponseLimitError("response_too_large")
    return declared


def append_chunk(buffer: bytearray, chunk: bytes, maximum: int, declared: int | None) -> None:
    # Subtraction keeps the check independent of incoming chunk size. No append
    # occurs on overflow, including when the sender understates Content-Length.
    if len(chunk) > maximum - len(buffer):
        raise ResponseLimitError("response_too_large")
    if declared is not None and len(chunk) > declared - len(buffer):
        raise ResponseLimitError("response_length_mismatch")
    buffer.extend(chunk)


def finish_body(buffer: bytearray, declared: int | None) -> bytes:
    if declared is not None and len(buffer) != declared:
        raise ResponseLimitError("response_length_mismatch")
    return bytes(buffer)
