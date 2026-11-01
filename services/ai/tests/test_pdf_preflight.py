"""CPU preflight tests use generated parser fixtures, never Advanced Trees evidence."""
import copy
import importlib.util
from pathlib import Path
import subprocess
import sys
from uuid import uuid4

import pytest

from test_colab_evidence import reports, synthetic_report
from test_engine import pdf_bytes

ROOT = Path(__file__).resolve().parents[3]
SPEC = importlib.util.spec_from_file_location("pdf_evidence_preflight", ROOT / "scripts/verify-evaluation-pdf.py")
probe = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(probe)


def test_external_private_pdf_is_selected_before_legacy_copy(tmp_path):
    root = tmp_path / "PixelRAG-AI"
    external = tmp_path / "PixelRAG-AI.local/evaluation/colab/advanced-trees.pdf"
    legacy = root / ".local/evaluation/colab/advanced-trees.pdf"
    for path in (external, legacy):
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"path-selection fixture, not PDF evidence")
    assert probe.default_pdf_path(root) == external


def test_legacy_private_pdf_remains_supported(tmp_path):
    root = tmp_path / "PixelRAG-AI"
    legacy = root / ".local/evaluation/colab/advanced-trees.pdf"
    legacy.parent.mkdir(parents=True)
    legacy.write_bytes(b"legacy path-selection fixture")
    assert probe.default_pdf_path(root) == legacy


def test_missing_pdf_default_reports_the_requested_external_location(tmp_path):
    root = tmp_path / "PixelRAG-AI"
    assert probe.default_pdf_path(root) == tmp_path / "PixelRAG-AI.local/evaluation/colab/advanced-trees.pdf"


def test_invalid_existing_external_source_cannot_be_masked_by_legacy_copy(tmp_path):
    root = tmp_path / "PixelRAG-AI"
    external = tmp_path / "PixelRAG-AI.local/evaluation/colab/advanced-trees.pdf"
    external.mkdir(parents=True)  # Invalid directory: caller must fail, never silently switch sources.
    legacy = root / ".local/evaluation/colab/advanced-trees.pdf"
    legacy.parent.mkdir(parents=True)
    legacy.write_bytes(b"legacy source")
    assert probe.default_pdf_path(root) == external


def prepared(tmp_path, monkeypatch):
    monkeypatch.setattr(probe, "ROOT", tmp_path)
    pdf = tmp_path / "parser-fixture.pdf"
    pdf.write_bytes(pdf_bytes(pages=20))
    original = tmp_path / "reference-render"
    original.mkdir()
    pages, identity = probe.render_pages(pdf, original)
    raw = synthetic_report()
    raw["pages"], raw["pdf"] = pages, identity
    for q in raw["queries"]:
        for h in q["hits"]:
            h["image"] = copy.deepcopy(pages[h["row"]]["image"])
    raw_bytes, eval_bytes = reports(raw)
    retrieval, evaluation = tmp_path / "retrieval.json", tmp_path / "evaluation.json"
    retrieval.write_bytes(raw_bytes)
    evaluation.write_bytes(eval_bytes)
    return pdf, retrieval, evaluation, tmp_path / ".local/evaluation/preflight"


def test_all_20_parser_pages_match_reference_without_model_or_network(tmp_path, monkeypatch):
    args = prepared(tmp_path, monkeypatch)
    result = probe.preflight(*args)
    assert result["source_pdf_verified"] and result["rendered_pages_verified"]
    assert result["pages"] == 20
    assert not result["inference_executed"] and not result["upload_executed"] and not result["application_ready"]
    assert (args[-1] / "preflight.json").is_file()
    assert len(list((args[-1] / "pages").glob("page-*.png"))) == 20
    with pytest.raises(probe.evidence.EvidenceError, match="output_already_exists"):
        probe.preflight(*args)


def test_wrong_pdf_is_rejected_before_renderer_or_private_output(tmp_path, monkeypatch):
    args = prepared(tmp_path, monkeypatch)
    args[0].write_bytes(b"%PDF-different private input")
    monkeypatch.setattr(probe, "render_pages", lambda *a, **k: pytest.fail("Must verify hash before rendering"))
    with pytest.raises(probe.evidence.EvidenceError, match="source_pdf_checksum_mismatch"):
        probe.preflight(*args)
    assert not args[-1].exists()


def test_rendered_page_tampering_cannot_pass_using_pdf_hash_alone(tmp_path, monkeypatch):
    args = prepared(tmp_path, monkeypatch)
    actual_render = probe.render_pages
    def changed(*a, **k):
        pages, identity = actual_render(*a, **k)
        pages[19]["image"]["sha256"] = "0" * 64
        return pages, identity
    monkeypatch.setattr(probe, "render_pages", changed)
    with pytest.raises(probe.evidence.EvidenceError, match="rendered_page_metadata_or_checksum_mismatch"):
        probe.preflight(*args)
    assert not (args[-1] / "preflight.json").exists()


def test_public_output_rejected_before_reading_inputs(tmp_path, monkeypatch):
    monkeypatch.setattr(probe, "ROOT", tmp_path)
    missing = tmp_path / "missing.pdf"
    with pytest.raises(probe.evidence.EvidenceError, match="output_must_be_private"):
        probe.preflight(missing, missing, missing, tmp_path / "public")


def test_missing_permitted_pdf_cli_is_safe_and_fails(tmp_path):
    raw, evaluated = reports()
    retrieval, evaluation = tmp_path / "retrieval.json", tmp_path / "evaluation.json"
    retrieval.write_bytes(raw)
    evaluation.write_bytes(evaluated)
    output = ROOT / ".local/evaluation/preflight-test-missing" / str(uuid4())
    result = subprocess.run([sys.executable, str(ROOT / "scripts/verify-evaluation-pdf.py"),
        "--pdf", str(tmp_path / "PRIVATE-MISSING.pdf"), "--retrieval", str(retrieval),
        "--evaluation", str(evaluation), "--output", str(output)], capture_output=True, text=True, timeout=30)
    assert result.returncode == 1 and '"code": "original_pdf_missing"' in result.stdout
    assert "PRIVATE-MISSING" not in result.stdout + result.stderr
    assert "Traceback" not in result.stderr
    assert not output.exists()
