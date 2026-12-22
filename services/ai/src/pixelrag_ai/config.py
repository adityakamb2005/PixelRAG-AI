from dataclasses import dataclass
import os
from pathlib import Path

from .errors import EngineError

UPSTREAM_REVISION = "cf91bd4fc6891a3530627a5304a3ca566e3160c2"
DOCUMENT_INSTRUCTION = "Represent the user's input."
QUERY_INSTRUCTION = "Retrieve images or text relevant to the user's query."


@dataclass(frozen=True)
class Settings:
    service_token: str = ""
    supabase_url: str = ""
    supabase_key: str = ""
    model_path: str = ""
    model_revision: str = ""
    device: str = "cuda"
    vlm_base_url: str = ""
    vlm_key: str = ""
    vlm_model: str = ""
    vlm_timeout: float = 90
    max_upload_bytes: int = 52_428_800
    max_pages: int = 100
    max_page_pixels: int = 25_000_000
    max_render_bytes: int = 536_870_912
    render_timeout: float = 120
    build_timeout: float = 3600
    dpi: int = 200
    work_dir: Path = Path("/tmp/pixelrag-ai")
    vlm_require_model_match: bool = False
    vlm_verify_claims: bool = False

    def __post_init__(self) -> None:
        if self.service_token and len(self.service_token) < 32:
            raise ValueError("AI_SERVICE_TOKEN must contain at least 32 characters")
        bounds = {
            "VLM_TIMEOUT_SECONDS": (self.vlm_timeout, 1, 90),
            "AI_BUILD_TIMEOUT_SECONDS": (self.build_timeout, 1, 3600),
            "RENDER_TIMEOUT_SECONDS": (self.render_timeout, 1, 300),
            "MAX_UPLOAD_BYTES": (self.max_upload_bytes, 1, 52_428_800),
            "MAX_DOCUMENT_PAGES": (self.max_pages, 1, 100),
            "MAX_PAGE_PIXELS": (self.max_page_pixels, 1, 40_000_000),
            "MAX_RENDER_BYTES": (self.max_render_bytes, 1, 1_073_741_824),
        }
        for name, (value, lower, upper) in bounds.items():
            if not lower <= value <= upper:
                raise ValueError(f"{name} is outside supported bounds")

    @classmethod
    def from_env(cls) -> "Settings":
        require_model_match = os.getenv("VLM_REQUIRE_MODEL_MATCH", "false")
        if require_model_match not in ("true", "false"):
            raise ValueError("VLM_REQUIRE_MODEL_MATCH must be true or false")
        verify_claims = os.getenv("VLM_VERIFY_CLAIMS", "false")
        if verify_claims not in ("true", "false"):
            raise ValueError("VLM_VERIFY_CLAIMS must be true or false")
        return cls(
            service_token=os.getenv("AI_SERVICE_TOKEN", ""),
            supabase_url=os.getenv("SUPABASE_URL", "").rstrip("/"),
            supabase_key=os.getenv("SUPABASE_SECRET_KEY") or os.getenv("SUPABASE_SERVICE_ROLE_KEY", ""),
            model_path=os.getenv("EMBEDDING_MODEL_PATH", ""),
            model_revision=os.getenv("EMBEDDING_MODEL_REVISION", ""),
            device=os.getenv("EMBEDDING_DEVICE", "cuda"),
            vlm_base_url=os.getenv("VLM_BASE_URL", "").rstrip("/"),
            vlm_key=os.getenv("VLM_API_KEY", ""),
            vlm_model=os.getenv("VLM_MODEL", ""),
            vlm_timeout=min(float(os.getenv("VLM_TIMEOUT_SECONDS", "90")), 90),
            max_upload_bytes=min(int(os.getenv("MAX_UPLOAD_BYTES", "52428800")), 52_428_800),
            max_pages=min(int(os.getenv("MAX_DOCUMENT_PAGES", "100")), 100),
            max_page_pixels=int(os.getenv("MAX_PAGE_PIXELS", "25000000")),
            max_render_bytes=int(os.getenv("MAX_RENDER_BYTES", "536870912")),
            render_timeout=float(os.getenv("RENDER_TIMEOUT_SECONDS", "120")),
            build_timeout=float(os.getenv("AI_BUILD_TIMEOUT_SECONDS", "3600")),
            work_dir=Path(os.getenv("AI_WORK_DIR", "/tmp/pixelrag-ai")),
            vlm_require_model_match=require_model_match == "true",
            vlm_verify_claims=verify_claims == "true",
        )

    def require_storage(self) -> None:
        if not self.supabase_url.startswith(("https://", "http://localhost", "http://127.0.0.1", "http://supabase")) or not self.supabase_key or "REPLACE_" in self.supabase_key or self.supabase_key.startswith("sb_publishable_"):
            raise EngineError("configuration_missing", "Private storage is not configured.", 503)
