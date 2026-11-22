"""Write the parsed sample graph to frontend/lib/sample-graph.json.

The frontend paints this snapshot instantly (no network) while the backend wakes up; the
snapshot is the real parser's output, and tests/test_frontend_snapshot.py fails if it drifts.

    cd backend && python -m app.export_sample
"""

import json
from pathlib import Path

from .sample_data import get_sample_graph

TARGET = Path(__file__).resolve().parents[2] / "frontend" / "lib" / "sample-graph.json"


def render() -> str:
    return json.dumps(get_sample_graph().model_dump(mode="json"), indent=1, ensure_ascii=False) + "\n"


def main() -> None:
    TARGET.write_text(render(), encoding="utf-8", newline="\n")
    print(f"wrote {TARGET} ({TARGET.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
