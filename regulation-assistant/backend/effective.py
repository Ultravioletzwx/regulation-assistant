"""Read the current engineer-selected interpretation without losing its AI original."""
from copy import deepcopy


def effective_conclusion(item):
    current = deepcopy(item)
    current.update(deepcopy(item.get("reviewed_fields", {})))
    current["summary"] = item.get("reviewed_summary", current["summary"])
    return current


def effective_findings(result, item):
    if "reviewed_findings" in item:
        return deepcopy(item["reviewed_findings"])
    members = set(item.get("member_ids", []))
    return [deepcopy(row) for row in result.get("findings", []) if row["id"] in members]
