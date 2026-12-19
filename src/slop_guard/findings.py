"""Normalized diagnostic findings and re-exported rule catalog."""

from __future__ import annotations

from dataclasses import dataclass

from slop_guard.catalog import RULE_CATALOG, RuleDoc

__all__ = ["RULE_CATALOG", "Finding", "RuleDoc"]


@dataclass(frozen=True, slots=True)
class Finding:
    """Single deterministic guardrail finding with stable ratchet identity."""

    rule: str
    path: str
    line: int
    message: str
    symbol: str = ""
    fingerprint: str = ""
    metric_value: int | None = None
    blocking: bool = False
    previous: int | None = None
    target: int | None = None
    reason: str = ""
    change: str = ""

    @property
    def actor(self) -> str:
        if self.rule == "protected-config-modified" and self.reason not in {
            "upstream_only",
            "invalid_proposal",
        }:
            return "owner"
        return "author"

    def format(self) -> str:
        """Render a concise diagnostic string."""
        loc = f"{self.path}:{self.line}"
        sym = f" ({self.symbol})" if self.symbol else ""
        return f"{loc}{sym}: [{self.rule}] {self.message}"

    def to_dict(self) -> dict[str, object]:
        """Serialize finding into JSON-friendly mapping."""
        return {
            "rule": self.rule,
            "fails_check": True,
            "grandfatherable": not self.blocking,
            "actor": self.actor,
            "reason": self.reason or ("mandatory" if self.blocking else "new"),
            "change": self.change or None,
            "previous": self.previous,
            "target": self.target,
            "ceiling": self.previous if self.previous is not None else self.target,
            "delta": self.metric_value - self.previous
            if self.metric_value is not None and self.previous is not None
            else None,
            "path": self.path,
            "line": self.line,
            "symbol": self.symbol,
            "fingerprint": self.fingerprint,
            "metric_value": self.metric_value,
            "blocking": self.blocking,
            "message": self.message,
        }

    def ratchet_key(self, canonical_path: str | None = None) -> tuple[str, str, str, str]:
        """Return line-independent identity key for differential ratcheting."""
        resolved_path = self.path if canonical_path is None else canonical_path
        if self.metric_value is not None:
            return (self.rule, resolved_path, self.symbol, "")
        return (self.rule, resolved_path, self.symbol, self.fingerprint)
