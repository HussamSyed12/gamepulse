"""Versioned events and canonical, strict JSON decoding."""

from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from enum import StrEnum
import json
import re
from typing import Any

_ID = re.compile(r"[A-Za-z0-9_-]{1,64}", re.ASCII)
_ISO = re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d{1,6})?(?:Z|[+-]\d{2}:\d{2})")
_CURRENCY = re.compile(r"[A-Z]{3}")


class InvalidEvent(ValueError):
    """An input did not match an accepted schema."""


class Kind(StrEnum):
    FIRST_OPEN = "first_open"
    SESSION = "session"
    PURCHASE = "purchase"


def _pairs(items: list[tuple[str, Any]]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for key, value in items:
        if key in out:
            raise InvalidEvent(f"duplicate JSON key: {key}")
        out[key] = value
    return out


def parse_json(text: bytes | str) -> Any:
    def reject_nonfinite(token: str) -> None:
        raise InvalidEvent(f"not valid JSON: {token}")
    try:
        return json.loads(text, object_pairs_hook=_pairs, parse_constant=reject_nonfinite)
    except (UnicodeError, json.JSONDecodeError, RecursionError) as exc:
        raise InvalidEvent("invalid JSON") from exc


def _id(value: Any, field: str) -> str:
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise InvalidEvent(f"{field} must be 1–64 ASCII letters, numbers, hyphens or underscores")
    return value


def _timestamp(value: Any) -> str:
    if not isinstance(value, str) or not _ISO.fullmatch(value):
        raise InvalidEvent("occurred_at must be an ISO 8601 timestamp with a timezone")
    try:
        return datetime.fromisoformat(value).astimezone(timezone.utc).isoformat(
            timespec="microseconds"
        ).replace("+00:00", "Z")
    except (ValueError, OverflowError) as exc:
        raise InvalidEvent("invalid occurred_at") from exc


@dataclass(frozen=True, slots=True)
class Event:
    v: int
    event_id: str
    player_id: str
    kind: Kind
    occurred_at: str
    country: str | None = None
    platform: str | None = None
    currency: str | None = None
    amount_minor: int | None = None
    transaction_id: str | None = None

    @classmethod
    def parse(cls, obj: Any) -> "Event":
        common = {"v", "event_id", "player_id", "kind", "occurred_at"}
        if not isinstance(obj, dict) or type(obj.get("v")) is not int or obj["v"] != 1:
            raise InvalidEvent("only schema version 1 is supported")
        try:
            kind = Kind(obj.get("kind"))
        except ValueError as exc:
            raise InvalidEvent("unknown event kind") from exc

        specific = {
            Kind.FIRST_OPEN: {"country", "platform"},
            Kind.SESSION: set(),
            Kind.PURCHASE: {"currency", "amount_minor", "transaction_id"},
        }
        if set(obj) != common | specific[kind]:
            raise InvalidEvent(f"incorrect fields for {kind}")

        kwargs = {}
        if kind == Kind.FIRST_OPEN:
            country, platform = obj["country"], obj["platform"]
            if not isinstance(country, str) or not re.fullmatch(r"[A-Z]{2}", country):
                raise InvalidEvent("country must be an uppercase two-letter code")
            if platform not in ("android", "ios"):
                raise InvalidEvent("platform must be android or ios")
            kwargs = {"country": country, "platform": platform}
        elif kind == Kind.PURCHASE:
            currency, amount = obj["currency"], obj["amount_minor"]
            if not isinstance(currency, str) or not _CURRENCY.fullmatch(currency):
                raise InvalidEvent("currency must be an uppercase three-letter code")
            if type(amount) is not int or not 1 <= amount <= 1_000_000_000:
                raise InvalidEvent("amount_minor must be a positive integer up to one billion")
            kwargs = {
                "currency": currency,
                "amount_minor": amount,
                "transaction_id": _id(obj["transaction_id"], "transaction_id"),
            }
        return cls(1, _id(obj["event_id"], "event_id"), _id(obj["player_id"], "player_id"),
                   kind, _timestamp(obj["occurred_at"]), **kwargs)

    def canonical(self) -> str:
        return json.dumps({k: v for k, v in asdict(self).items() if v is not None},
                          separators=(",", ":"), sort_keys=True)
