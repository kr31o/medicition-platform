import logging
from typing import Any

from medplat.internal import InternalClient
from medplat.web import DependencyUnavailable

logger = logging.getLogger(__name__)


def medication_info(refs: list[str], *, strict: bool = False) -> dict[str, dict[str, Any]]:
    if not refs:
        return {}
    try:
        response = InternalClient("medication").post(
            "/internal/v1/medications/lookup", json={"ids": sorted(set(refs))[:100]}
        )
    except DependencyUnavailable:
        if strict:
            raise
        logger.warning("Medication catalog unavailable; returning inventory without names.")
        return {}
    if not response.ok:
        if strict:
            raise DependencyUnavailable("The medication catalog could not be checked right now.")
        return {}
    return {item["id"]: item for item in response.data.get("items", [])}


def medication_info_all(refs: list[str]) -> dict[str, dict[str, Any]]:
    unique = sorted(set(refs))
    found: dict[str, dict[str, Any]] = {}
    for start in range(0, len(unique), 100):
        found.update(medication_info(unique[start : start + 100], strict=True))
    return found


def search_ids(query: str | None, category: str | None, *, active_only: bool) -> list[str]:
    criteria = {"active_only": True, "limit": 300} if active_only else {}
    if query:
        criteria["q"] = query
    if category:
        criteria["category"] = category.upper()
    response = InternalClient("medication").post("/internal/v1/medications/search-ids", json=criteria)
    if not response.ok:
        if active_only:
            raise DependencyUnavailable("The medication catalog could not be searched right now.")
        return []
    return response.data.get("ids", [])


def query_alternatives(criteria: dict) -> tuple[list[dict], list[str]]:
    response = InternalClient("medication").post("/internal/v1/medications/alternatives", json=criteria)
    groups = response.data.get("items", []) if response.ok else []
    ids = list(dict.fromkeys(a["id"] for group in groups for a in group["alternatives"]))
    return groups, ids


def group_alternatives(groups: list[dict], by_ref: dict, exclude: set[str], key: str) -> list[dict]:
    seen = set(exclude)
    result = []
    for group in groups:
        matches = [a["id"] for a in group["alternatives"] if a["id"] in by_ref and a["id"] not in seen]
        if matches:
            result.append({"medication": group["medication"], key: [by_ref[ref] for ref in matches]})
            seen.update(matches)
    return result
