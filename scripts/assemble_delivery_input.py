#!/usr/bin/env python3
"""Join formal raw materials, semantic reviews, and editorial candidates."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

# 选入限制：资讯-中深度/深度资讯与深度稿件合计最多 10 篇；资讯-小稿件只进前端，不生成 Word。
WORD_ARTICLE_CLASSES = {"information_feature", "deep_feature"}
WORD_MAX_TOPICS = 10


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--raw", required=True)
    parser.add_argument("--reviews", required=True)
    parser.add_argument("--dispositions")
    parser.add_argument("--topics", required=True)
    parser.add_argument("--output", required=True)
    args = parser.parse_args()

    raw = json.loads(Path(args.raw).read_text(encoding="utf-8"))
    reviews = json.loads(Path(args.reviews).read_text(encoding="utf-8"))
    topics = json.loads(Path(args.topics).read_text(encoding="utf-8"))
    dispositions_payload = (
        json.loads(Path(args.dispositions).read_text(encoding="utf-8"))
        if args.dispositions else {}
    )
    dispositions = dispositions_payload.get("editorial_material_dispositions", [])
    final_topics = [
        topic for topic in topics.get("topics", [])
        if str(topic.get("status") or "").strip() in {"submitted", "approved"}
    ]
    word_topic_count = sum(
        1 for topic in final_topics
        if str(topic.get("article_class") or "").strip() in WORD_ARTICLE_CLASSES
    )
    if word_topic_count > WORD_MAX_TOPICS:
        raise ValueError(
            "submitted information_feature/deep_feature topics exceed the "
            f"{WORD_MAX_TOPICS}-topic cap: {word_topic_count}"
        )
    group_to_topic: dict[str, str] = {}
    for topic in final_topics:
        topic_id = str(topic.get("topic_id") or "").strip()
        group_ids = topic.get("candidate_group_ids")
        if not isinstance(group_ids, list):
            single = str(topic.get("candidate_group_id") or "").strip()
            group_ids = [single] if single else []
        for raw_group_id in group_ids:
            group_id = str(raw_group_id or "").strip()
            if not group_id:
                continue
            previous = group_to_topic.get(group_id)
            if previous and previous != topic_id:
                raise ValueError(
                    f"candidate group is linked to multiple topics: {group_id}"
                )
            group_to_topic[group_id] = topic_id

    linked_dispositions = []
    for disposition in dispositions:
        row = dict(disposition)
        group_id = str(row.get("candidate_group_id") or "").strip()
        topic_id = group_to_topic.get(group_id)
        if row.get("decision") != "promote" or not topic_id:
            continue
        topic = next(
            item for item in final_topics
            if str(item.get("topic_id") or "").strip() == topic_id
        )
        row["topic_id"] = topic_id
        row["evaluated_by"] = "Agent editorial confirmation"
        row["evaluated_at"] = (
            topic.get("updated_at") or topic.get("created_at")
            or row.get("evaluated_at")
        )
        row["reason"] = (
            topic.get("selection_reason") or topic.get("topic_value")
            or row.get("reason")
        )
        linked_dispositions.append(row)
    payload = {
        "run": raw.get("run", {}),
        "searches": raw.get("searches", []),
        "raw_materials": raw.get("raw_materials", []),
        "material_reviews": reviews.get("reviews", []),
        "editorial_material_dispositions": linked_dispositions,
        "topics": final_topics,
        "candidate_audit": {"agent_confirmed_topics": len(final_topics)},
    }
    output = Path(args.output)
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({
        "raw_materials": len(payload["raw_materials"]),
        "material_reviews": len(payload["material_reviews"]),
        "editorial_material_dispositions": len(payload["editorial_material_dispositions"]),
        "topics": len(payload["topics"]),
        "output": str(output.resolve()),
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()
