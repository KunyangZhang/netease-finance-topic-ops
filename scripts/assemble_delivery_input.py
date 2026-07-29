#!/usr/bin/env python3
"""Join formal raw materials, semantic reviews, and editorial candidates."""

from __future__ import annotations

import argparse
import json
from pathlib import Path


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", required=True)
    parser.add_argument("--reviews", required=True)
    parser.add_argument("--topics", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()

    raw = json.loads(Path(args.raw).read_text(encoding="utf-8"))
    reviews = json.loads(Path(args.reviews).read_text(encoding="utf-8"))
    topics = json.loads(Path(args.topics).read_text(encoding="utf-8"))
    payload = {
        "run": raw.get("run", {}),
        "searches": raw.get("searches", []),
        "raw_materials": raw.get("raw_materials", []),
        "material_reviews": reviews.get("reviews", []),
        "topics": topics.get("topics", []),
        "candidate_audit": topics.get("candidate_audit", {}),
    }
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "raw_materials": len(payload["raw_materials"]),
        "material_reviews": len(payload["material_reviews"]),
        "topics": len(payload["topics"]),
        "output": str(output.resolve()),
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
