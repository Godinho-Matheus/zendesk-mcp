from __future__ import annotations

import re
import unicodedata
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
from hmac import digest
from typing import Mapping, Sequence

TIMESTAMP = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])")
SENSITIVE = re.compile(r"\b(?:https?://|www\.)\S+|\S+@\S+")
WORD = re.compile(r"[a-z]+")
EVIDENCE_LIMIT = 5


def timestamp(value: object) -> datetime:
    if not isinstance(value, str) or not TIMESTAMP.fullmatch(value):
        raise ValueError("Data inválida.")
    return datetime.fromisoformat(value).astimezone(timezone.utc)


def iso(value: float) -> str:
    return datetime.fromtimestamp(value, timezone.utc).isoformat().replace("+00:00", "Z")


@dataclass(frozen=True, slots=True)
class Rule:
    name: str
    required: tuple[frozenset[str], ...]
    routine: bool = False
    excluded: frozenset[str] = frozenset()


@dataclass(frozen=True, slots=True)
class Profile:
    version: str
    aliases: Mapping[str, str]
    components: tuple[str, ...]
    symptoms: tuple[str, ...]
    rules: tuple[Rule, ...]
    min_incident_tickets: int = 5
    min_incident_orgs: int = 2
    burst_seconds: int = 1800
    min_baseline_tickets: int = 3
    min_growth_tickets: int = 5
    min_growth_ratio: int = 2


@dataclass(frozen=True, slots=True)
class Fact:
    ticket_id: int
    created_at: float
    updated_at: float
    organization: str | None
    signature: str


def signature(subject: object, profile: Profile) -> str:
    if not isinstance(subject, str):
        return ""
    normalized = unicodedata.normalize("NFKD", subject[:600].casefold())
    normalized = "".join(char for char in normalized if not unicodedata.combining(char))
    # Only maintainer-defined tokens can leave normalization.
    words = {profile.aliases.get(word, "") for word in WORD.findall(SENSITIVE.sub(" ", normalized))}
    for rule in profile.rules:
        if not words & rule.excluded and all(words & group for group in rule.required):
            return ("routine:" if rule.routine else "known:") + rule.name
    components = [word for word in profile.components if word in words]
    symptoms = [word for word in profile.symptoms if word in words]
    if not components or not symptoms:
        return ""
    return "unknown:" + ".".join((*components, *symptoms))


def _positive_id(value: object) -> bool:
    return type(value) is int and 0 < value <= 2**63 - 1


def normalize(row: dict, profile: Profile, key: bytes) -> Fact:
    ticket_id = row.get("id")
    if not _positive_id(ticket_id):
        raise ValueError("Identificador inválido.")
    created = timestamp(row.get("created_at")).timestamp()
    updated = created
    if row.get("updated_at") is not None:
        updated = timestamp(row["updated_at"]).timestamp()
    org = row.get("organization_id")
    organization = digest(key, str(org).encode(), "sha256").hex() if _positive_id(org) else None
    return Fact(ticket_id, created, updated, organization, signature(row.get("subject"), profile))


def _burst(rows: Sequence[Fact], profile: Profile) -> tuple[int, int]:
    left = 0
    organizations: Counter[str] = Counter()
    best: tuple[int, int] = (0, 0)
    for right, fact in enumerate(rows):
        if fact.organization:
            organizations[fact.organization] += 1
        while fact.created_at - rows[left].created_at >= profile.burst_seconds:
            org = rows[left].organization
            if org:
                organizations[org] -= 1
                if not organizations[org]:
                    del organizations[org]
            left += 1
        if len(organizations) >= profile.min_incident_orgs:
            best = max(best, (right - left + 1, len(organizations)))
    return best


def _evidence(rows: Sequence[Fact]) -> list[dict]:
    selected = []
    represented = set()
    for fact in reversed(rows):
        if fact.organization and fact.organization not in represented:
            represented.add(fact.organization)
            selected.append(fact)
            if len(selected) == EVIDENCE_LIMIT:
                break
    if len(selected) < EVIDENCE_LIMIT:
        ids = {fact.ticket_id for fact in selected}
        for fact in reversed(rows):
            if fact.ticket_id not in ids:
                selected.append(fact)
                if len(selected) == EVIDENCE_LIMIT:
                    break
    return [{"ticket_id": fact.ticket_id, "created_at": iso(fact.created_at)} for fact in selected]


def detect(
    facts: Sequence[Fact], profile: Profile, baseline: Sequence[Fact] | None = None,
) -> list[dict]:
    groups: dict[str, list[Fact]] = defaultdict(list)
    reference = Counter(fact.signature for fact in baseline) if baseline is not None else None
    for fact in facts:
        if fact.signature:
            groups[fact.signature].append(fact)

    candidates = []
    for name, rows in groups.items():
        if len(rows) < 2:
            continue
        rows.sort(key=lambda fact: (fact.created_at, fact.ticket_id))
        routine = name.startswith("routine:")
        peak, peak_orgs = _burst(rows, profile) if not routine else (0, 0)
        prior = reference[name] if reference is not None else None
        growth = (prior is not None and prior >= profile.min_baseline_tickets
                  and len(rows) - prior >= profile.min_growth_tickets
                  and len(rows) >= prior * profile.min_growth_ratio and not routine)
        incident = peak >= profile.min_incident_tickets
        kind = "incident_candidate" if incident else "operational_anomaly" if growth else "thematic_group"
        evidence = _evidence(rows)
        candidates.append({
            "pattern_id": name, "classification": kind, "known_pattern": not name.startswith("unknown:"),
            "routine": routine, "ticket_count": len(rows), "baseline_ticket_count": prior,
            "growth_signal": growth, "burst_ticket_count": peak, "burst_organization_count": peak_orgs,
            "organization_count": len({fact.organization for fact in rows if fact.organization}),
            "unidentified_organization_ticket_count": sum(fact.organization is None for fact in rows),
            "first_seen_at": iso(rows[0].created_at), "last_seen_at": iso(rows[-1].created_at),
            "evidence": evidence, "evidence_omitted": len(rows) - len(evidence),
        })
    rank = {"incident_candidate": 0, "operational_anomaly": 1, "thematic_group": 2}
    return sorted(candidates, key=lambda row: (
        rank[row["classification"]], row["routine"], -row["burst_ticket_count"],
        -row["ticket_count"], row["pattern_id"],
    ))
