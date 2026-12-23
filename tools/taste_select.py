"""Style-bucket grouping for diagnostic reports (no ranking, no selection yet).

The taste plan requires candidates to be compared only inside a compatible
style bucket.  This module implements that grouping boundary and deliberately
stops there: without calibrated preferences there is no defensible order for
choosing a top-k candidate.  The future rejection-sampling loop can consume
these buckets once a calibration artifact exists.
"""
from __future__ import annotations

from collections import OrderedDict
from collections.abc import Iterable, Mapping
from typing import Any

from taste_score import style_bucket_key


def report_bucket(report: Any) -> str:
    """Derive the bucket from a TasteReport or a serialized report dict."""
    if isinstance(report, Mapping):
        descriptors = report.get("style_descriptors")
    else:
        descriptors = getattr(report, "style_descriptors", None)
    if not isinstance(descriptors, Mapping):
        raise ValueError("taste report has no style_descriptors mapping")
    return style_bucket_key(dict(descriptors))


def group_by_style_bucket(candidates: Iterable[tuple[str, Any]]) -> dict[str, list[str]]:
    """Group ``(candidate_id, report)`` pairs by descriptive style bucket.

    Order of first appearance is preserved for buckets and for ids inside each
    bucket.  No candidate is scored, ranked, dropped, or selected here.
    """
    grouped: "OrderedDict[str, list[str]]" = OrderedDict()
    seen: set[str] = set()
    for candidate_id, report in candidates:
        if candidate_id in seen:
            raise ValueError(f"duplicate candidate id: {candidate_id!r}")
        seen.add(candidate_id)
        bucket = report_bucket(report)
        grouped.setdefault(bucket, []).append(candidate_id)
    return dict(grouped)
