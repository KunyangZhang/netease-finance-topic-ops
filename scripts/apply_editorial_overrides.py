#!/usr/bin/env python3
"""Apply editorial rewrites to already-audited final topics without changing evidence."""

from __future__ import annotations

import argparse
import copy
import json
from datetime import datetime
from pathlib import Path
from typing import Any


FINAL_STATUSES = {"submitted", "approved"}
EDITABLE_FIELDS = {
    "suggested_title",
    "core_question",
    "thesis",
    "main_number",
    "contradictions",
    "news_trigger",
    "sections",
    "outline",
    "increment",
    "interview_direction",
}


def referenced_source_ids(topic: dict[str, Any]) -> set[str]:
    result: set[str] = set()
    for trigger in topic.get("news_trigger") or []:
        if isinstance(trigger, dict):
            result.update(map(str, trigger.get("source_ids") or []))
    for section in topic.get("sections") or []:
        for point in section.get("points") or []:
            result.update(map(str, point.get("source_ids") or []))
    return result


def apply_overrides(
    base: dict[str, Any], overrides: dict[str, Any], *, allow_full_topic_payload: bool = False
) -> dict[str, Any]:
    result = copy.deepcopy(base)
    by_id = {str(topic.get("topic_id")): topic for topic in result.get("topics") or []}
    rewritten: list[str] = []
    for override in overrides.get("topics") or []:
        topic_id = str(override.get("topic_id") or "").strip()
        if topic_id not in by_id:
            raise ValueError(f"unknown audited topic_id: {topic_id}")
        topic = by_id[topic_id]
        if topic.get("status") not in FINAL_STATUSES:
            if allow_full_topic_payload:
                continue
            raise ValueError(f"topic is not an audited final topic: {topic_id}")
        unexpected = set(override) - EDITABLE_FIELDS - {"topic_id"}
        if unexpected and not allow_full_topic_payload:
            raise ValueError(f"non-editorial fields cannot be overridden for {topic_id}: {sorted(unexpected)}")
        for key in EDITABLE_FIELDS:
            if key in override:
                topic[key] = copy.deepcopy(override[key])
        available = {str(source.get("source_id")) for source in topic.get("sources") or []}
        unknown_sources = referenced_source_ids(topic) - available
        if unknown_sources:
            raise ValueError(f"unknown source_ids in {topic_id}: {sorted(unknown_sources)}")
        rewritten.append(topic_id)
    result["editorial_revision"] = {
        "prompt": "references/editorial-working-prompt.md",
        "rewritten_topic_ids": rewritten,
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
    }
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base", required=True)
    parser.add_argument("--overrides", required=True)
    parser.add_argument("--output", required=True)
    parser.add_argument(
        "--allow-full-topic-payload",
        action="store_true",
        help="extract only approved editorial fields from a full quality-output topic payload",
    )
    args = parser.parse_args()
    base = json.loads(Path(args.base).read_text(encoding="utf-8"))
    overrides = json.loads(Path(args.overrides).read_text(encoding="utf-8"))
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    result = apply_overrides(
        base, overrides, allow_full_topic_payload=args.allow_full_topic_payload
    )
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({"rewritten": len(result["editorial_revision"]["rewritten_topic_ids"]), "output": str(output.resolve())}, ensure_ascii=False))


if __name__ == "__main__":
    main()
