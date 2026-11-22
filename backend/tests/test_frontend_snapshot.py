import pytest

from app import export_sample


def test_frontend_sample_snapshot_matches_parser_output() -> None:
    """The frontend's instant-paint sample must be exactly what the parser produces today."""
    if not export_sample.TARGET.exists():
        pytest.skip("frontend/ not present (backend-only checkout)")
    on_disk = export_sample.TARGET.read_text(encoding="utf-8")
    assert on_disk == export_sample.render(), (
        "frontend/lib/sample-graph.json is stale. Regenerate it: cd backend && python -m app.export_sample"
    )
