"""Local test process for the private AI HTTP boundary and a shared fixture store."""

from collections.abc import Iterator, MutableMapping
from pathlib import Path
import socket
import sys

FIXTURE_AI_TOKEN = "fixture-ai-boundary-authorization-token"


class FixtureObjects(MutableMapping[tuple[str, str], bytes]):
    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.root.mkdir(exist_ok=True)

    def path(self, identity: tuple[str, str]) -> Path:
        bucket, key = identity
        path = (self.root / bucket / key).resolve()
        if not path.is_relative_to(self.root) or path == self.root:
            raise ValueError("Test artifact outside shared storage")
        return path

    def __getitem__(self, identity: tuple[str, str]) -> bytes:
        try:
            return self.path(identity).read_bytes()
        except FileNotFoundError:
            raise KeyError(identity) from None

    def __setitem__(self, identity: tuple[str, str], value: bytes) -> None:
        path = self.path(identity)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(value)

    def __delitem__(self, identity: tuple[str, str]) -> None:
        try:
            self.path(identity).unlink()
        except FileNotFoundError:
            raise KeyError(identity) from None

    def __iter__(self) -> Iterator[tuple[str, str]]:
        for path in self.root.rglob("*"):
            if path.is_file():
                bucket, *parts = path.relative_to(self.root).parts
                yield bucket, "/".join(parts)

    def __len__(self) -> int:
        return sum(1 for _ in self)


def serve(directory: Path) -> None:
    import base64
    import json

    import httpx
    import numpy as np
    import uvicorn

    from pixelrag_ai.config import Settings
    from pixelrag_ai.engine import VisualEngine
    from pixelrag_ai.errors import EngineError
    from pixelrag_ai.main import create_app
    from pixelrag_ai.vlm import HostedVLM

    # Reuse the AI suite's isolated PDF builder and immutable store behavior.
    sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "services/ai/tests"))
    from test_engine import FakeEmbedder, MemoryStore, pdf_bytes

    class SecondPageFixture(FakeEmbedder):
        def query(self, text):
            vector = np.zeros((1, 2048), dtype=np.float32)
            vector[0, 1] = 1
            return vector

    settings = Settings(
        service_token=FIXTURE_AI_TOKEN, model_revision="a" * 40,
        work_dir=directory / "scratch", vlm_base_url="https://fixture.invalid/v1",
        vlm_key="fixture-provider", vlm_model="fixture-generation-only",
    )
    store = MemoryStore()
    store.data = FixtureObjects(directory / "objects")
    engine = VisualEngine(settings, store, SecondPageFixture())

    def provider(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        _, reference, image = body["messages"][-1]["content"]
        citation, page = reference["text"].removeprefix("Citation ID: ").split("; page ")
        png = base64.b64decode(image["image_url"]["url"].split(",", 1)[1])
        if page != "2." or not png.startswith(bytes.fromhex("89504e470d0a1a0a")):
            raise EngineError("fixture_source_mismatch", "Expected a rendered second page.", 422)
        return httpx.Response(200, json={"choices": [{"message": {"content": json.dumps({
            "content": "Fixture completion using the supplied page image.",
            "answer_status": "grounded", "citation_ids": [citation],
        })}, "finish_reason": "stop"}]})

    app = create_app(settings, engine, HostedVLM(settings, engine, httpx.MockTransport(provider)))
    if not (directory / "input.pdf").exists():
        (directory / "input.pdf").write_bytes(pdf_bytes())
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        (directory / "port").write_text(str(listener.getsockname()[1]), encoding="ascii")
        uvicorn.Server(uvicorn.Config(app, access_log=False, log_level="error")).run(sockets=[listener])


if __name__ == "__main__":
    serve(Path(sys.argv[1]).resolve(strict=True))
