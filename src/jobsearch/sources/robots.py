"""Robots path policy with RFC 9309 wildcard and most-specific-match semantics.

urllib.robotparser uses first-match rules and does not implement wildcard patterns.
This parser supports group merging, UTF-8/percent normalization, '*' and terminal
'$', plus the non-standard crawl-delay extension. Access failures remain the HTTP
client's responsibility and are handled conservatively there.
"""

import math
import re
from dataclasses import dataclass, field
from urllib.parse import quote, urlsplit

UNRESERVED = frozenset("ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789-._~")
AGENT = re.compile(r"[-_A-Za-z]+\Z")
PERCENT = re.compile(r"%([0-9a-fA-F]{2})")


def _normalize(value: str) -> str:
    value = quote(value, safe="/!$&'()+,;=:@?*%~-._")

    def normalize_octet(match: re.Match[str]) -> str:
        char = chr(int(match[1], 16))
        return char if char in UNRESERVED else "%" + match[1].upper()

    return PERCENT.sub(normalize_octet, value)


def _octet_length(value: str) -> int:
    # Percent triplets describe one URI octet, not three literal path characters.
    return len(PERCENT.sub("x", value))


@dataclass(frozen=True)
class Rule:
    allow: bool
    parts: tuple[str, ...]
    anchored: bool
    specificity: int

    @classmethod
    def parse(cls, pattern: str, *, allow: bool):
        anchored = pattern.endswith("$")
        if anchored:
            pattern = pattern[:-1]
        parts = tuple(_normalize(pattern).split("*"))
        return cls(allow, parts, anchored, sum(_octet_length(part) for part in parts))

    def matches(self, path: str) -> bool:
        if len(self.parts) == 1:
            return path == self.parts[0] if self.anchored else path.startswith(self.parts[0])
        if not path.startswith(self.parts[0]):
            return False
        position = len(self.parts[0])
        for part in self.parts[1:-1]:
            found = path.find(part, position)
            if found < 0:
                return False
            position = found + len(part)
        suffix = self.parts[-1]
        if self.anchored:
            return path.endswith(suffix) and len(path) - len(suffix) >= position
        return path.find(suffix, position) >= 0


@dataclass
class Group:
    agents: list[str] = field(default_factory=list)
    rules: list[Rule] = field(default_factory=list)
    delay: float | None = None


class RobotsPolicy:
    def __init__(self, content: str):
        self.groups: list[Group] = []
        # Sitemap records are global (RFC 9309 §2.3.5), independent of any group.
        self.sitemaps: list[str] = []
        group = Group()
        has_records = False
        for line in content.lstrip("\ufeff").splitlines():
            line = line.partition("#")[0].strip()
            if ":" not in line:
                continue
            key, value = (part.strip() for part in line.split(":", 1))
            key = key.lower()
            if key == "sitemap":
                self.sitemaps.append(value)
            elif key == "user-agent":
                if has_records:
                    self.groups.append(group)
                    group, has_records = Group(), False
                value = value.casefold()
                if value == "*" or AGENT.fullmatch(value):
                    group.agents.append(value)
            elif group.agents and key in {"allow", "disallow"}:
                has_records = True
                # Empty disallow has no effect; malformed path rules are ignored.
                if value.startswith("/"):
                    group.rules.append(Rule.parse(value, allow=key == "allow"))
            elif group.agents and key == "crawl-delay":
                has_records = True
                try:
                    delay = float(value)
                except ValueError:
                    continue
                if math.isfinite(delay) and delay >= 0:
                    group.delay = max(group.delay or 0, delay)
        if group.agents:
            self.groups.append(group)

    def _matching_groups(self, user_agent: str) -> list[Group]:
        value = user_agent.casefold()
        matches: list[tuple[int, Group]] = []
        for group in self.groups:
            lengths = [len(agent) for agent in group.agents if agent != "*" and agent in value]
            if lengths:
                matches.append((max(lengths), group))
            elif "*" in group.agents:
                matches.append((0, group))
        most_specific = max((length for length, _ in matches), default=-1)
        return [group for length, group in matches if length == most_specific]

    def can_fetch(self, user_agent: str, url: str) -> bool:
        parsed = urlsplit(url)
        path = parsed.path or "/"
        if path == "/robots.txt":
            return True
        if parsed.query:
            path += "?" + parsed.query
        path = _normalize(path)
        matches = [
            rule
            for group in self._matching_groups(user_agent)
            for rule in group.rules
            if rule.matches(path)
        ]
        if not matches:
            return True
        rule = max(matches, key=lambda rule: (rule.specificity, rule.allow))
        return rule.allow

    def crawl_delay(self, user_agent: str) -> float | None:
        delays = [
            group.delay for group in self._matching_groups(user_agent) if group.delay is not None
        ]
        return max(delays) if delays else None
