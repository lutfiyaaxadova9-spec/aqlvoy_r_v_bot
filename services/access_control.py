from dataclasses import dataclass
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import secrets
import threading
from typing import Iterable

DEFAULT_ACCESS_STORE_PATH = Path("data/access_control.json")

STATUS_PENDING = "pending"
STATUS_APPROVED = "approved"
STATUS_REJECTED = "rejected"
STATUS_REVOKED = "revoked"

INVITE_PREFIX = "AQL"
_INVITE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_INVITE_PAYLOAD_PREFIX = "invite_"
_BARE_INVITE_RE = re.compile(r"^AQL[A-Z0-9]{5,20}$")
_GENERAL_CODE_RE = re.compile(r"^[A-Z0-9_-]{6,32}$")

_STORE_LOCK = threading.Lock()


@dataclass(frozen=True)
class RedeemResult:
    """Result of attempting to redeem an invitation code."""

    outcome: str
    user: dict | None = None
    invite: dict | None = None


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _resolve_store_path(store_path: Path | str | None) -> Path:
    if store_path is None:
        return DEFAULT_ACCESS_STORE_PATH
    return Path(store_path)


def _normalize_code(code: str | None) -> str:
    return (code or "").strip().upper()


def _empty_store() -> dict[str, dict]:
    return {"invites": {}, "users": {}}


def _load_store(store_path: Path) -> dict[str, dict]:
    if not store_path.exists():
        return _empty_store()
    try:
        raw = json.loads(store_path.read_text(encoding="utf-8"))
    except Exception:
        return _empty_store()
    if not isinstance(raw, dict):
        return _empty_store()
    invites = raw.get("invites")
    users = raw.get("users")
    return {
        "invites": dict(invites) if isinstance(invites, dict) else {},
        "users": dict(users) if isinstance(users, dict) else {},
    }


def _save_store(store_path: Path, data: dict[str, dict]) -> None:
    store_path.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = store_path.with_name(f"{store_path.name}.{secrets.token_hex(4)}.tmp")
    payload = json.dumps(data, ensure_ascii=False, indent=2)
    tmp_path.write_text(payload, encoding="utf-8")
    os.replace(tmp_path, store_path)


def _generate_unique_code(existing_invites: dict[str, dict]) -> str:
    for _ in range(32):
        suffix = "".join(secrets.choice(_INVITE_ALPHABET) for _ in range(6))
        candidate = f"{INVITE_PREFIX}{suffix}"
        if candidate not in existing_invites:
            return candidate
    raise RuntimeError("Noyob taklif kodi yaratib bo'lmadi.")


def _upsert_user_fields(
    users: dict[str, dict],
    user_id: int,
    *,
    username: str | None = None,
    full_name: str | None = None,
) -> dict:
    key = str(user_id)
    now = _utc_now_iso()
    record = dict(users.get(key) or {})
    record["user_id"] = int(user_id)
    if username is not None:
        record["username"] = username.strip() or None
    elif "username" not in record:
        record["username"] = None
    if full_name is not None:
        record["full_name"] = full_name.strip() or f"User {user_id}"
    elif not record.get("full_name"):
        record["full_name"] = f"User {user_id}"
    record.setdefault("created_at", now)
    record["updated_at"] = now
    users[key] = record
    return record


def is_owner(user_id: int | None, owner_ids: Iterable[int] = ()) -> bool:
    """Return True when the given Telegram user ID belongs to a configured owner."""
    if user_id is None:
        return False
    return int(user_id) in set(owner_ids)


def is_user_allowed(
    user_id: int | None,
    owner_ids: Iterable[int] = (),
    approved_user_ids: Iterable[int] = (),
    store_path: Path | str | None = DEFAULT_ACCESS_STORE_PATH,
) -> bool:
    """Check whether a Telegram user is an owner, static-approved, or approved in store."""
    if user_id is None:
        return False
    uid = int(user_id)
    if uid in set(owner_ids) or uid in set(approved_user_ids):
        return True

    resolved = _resolve_store_path(store_path)
    with _STORE_LOCK:
        data = _load_store(resolved)
        record = data["users"].get(str(uid))
        return isinstance(record, dict) and record.get("status") == STATUS_APPROVED


def get_user_record(
    user_id: int | None,
    store_path: Path | str | None = DEFAULT_ACCESS_STORE_PATH,
) -> dict | None:
    """Return a copy of the stored user access record if present."""
    if user_id is None:
        return None
    resolved = _resolve_store_path(store_path)
    with _STORE_LOCK:
        data = _load_store(resolved)
        record = data["users"].get(str(int(user_id)))
        return dict(record) if isinstance(record, dict) else None


def get_invite(
    code: str | None,
    store_path: Path | str | None = DEFAULT_ACCESS_STORE_PATH,
) -> dict | None:
    """Return a copy of the invite record matching the normalized code."""
    normalized = _normalize_code(code)
    if not normalized:
        return None
    resolved = _resolve_store_path(store_path)
    with _STORE_LOCK:
        data = _load_store(resolved)
        record = data["invites"].get(normalized)
        return dict(record) if isinstance(record, dict) else None


def extract_invite_code(
    text: str | None,
    store_path: Path | str | None = DEFAULT_ACCESS_STORE_PATH,
) -> str | None:
    """Extract an invitation code from /start, /redeem, or bare invite text.

    Deliberately ignores /start ertak_<id> payloads and ordinary conversational words
    unless they match an existing invite code in the store.
    """
    cleaned = (text or "").strip()
    if not cleaned:
        return None

    parts = cleaned.split(maxsplit=1)
    head = parts[0]
    lower_head = head.lower()

    if lower_head.startswith("/start"):
        if len(parts) < 2:
            return None
        payload = parts[1].strip()
        if not payload or payload.lower().startswith("ertak_"):
            return None
        if payload.lower().startswith(_INVITE_PAYLOAD_PREFIX):
            candidate = _normalize_code(payload[len(_INVITE_PAYLOAD_PREFIX) :])
            return candidate or None
        candidate = _normalize_code(payload)
        return candidate if _GENERAL_CODE_RE.match(candidate) else None

    if lower_head.startswith("/redeem"):
        if len(parts) < 2:
            return None
        candidate = _normalize_code(parts[1])
        return candidate or None

    if cleaned.startswith("/") or len(parts) > 1:
        return None

    candidate = _normalize_code(cleaned)
    if _BARE_INVITE_RE.match(candidate):
        return candidate
    if _GENERAL_CODE_RE.match(candidate) and get_invite(candidate, store_path=store_path) is not None:
        return candidate
    return None


def create_invite(
    created_by: int,
    max_uses: int = 1,
    requires_approval: bool = True,
    store_path: Path | str | None = DEFAULT_ACCESS_STORE_PATH,
) -> dict:
    """Create and persist a new invitation code."""
    if max_uses < 1:
        raise ValueError("Taklifnoma foydalanish soni kamida 1 bo'lishi kerak.")

    resolved = _resolve_store_path(store_path)
    with _STORE_LOCK:
        data = _load_store(resolved)
        code = _generate_unique_code(data["invites"])
        record = {
            "code": code,
            "created_by": int(created_by),
            "created_at": _utc_now_iso(),
            "max_uses": int(max_uses),
            "uses": 0,
            "requires_approval": bool(requires_approval),
            "revoked": False,
            "used_by": [],
        }
        data["invites"][code] = record
        _save_store(resolved, data)
        return dict(record)


def redeem_invite(
    code: str | None,
    user_id: int,
    *,
    username: str | None = None,
    full_name: str | None = None,
    store_path: Path | str | None = DEFAULT_ACCESS_STORE_PATH,
) -> RedeemResult:
    """Redeem an invitation code for a Telegram user.

    Strict two-step invites set user status to 'pending' so the owner can approve/reject.
    Instant invites (requires_approval=False) set user status to 'approved' immediately.
    """
    normalized = _normalize_code(code)
    if not normalized:
        return RedeemResult(outcome="invalid")

    resolved = _resolve_store_path(store_path)
    with _STORE_LOCK:
        data = _load_store(resolved)
        uid = int(user_id)
        existing_user = data["users"].get(str(uid))
        if isinstance(existing_user, dict) and existing_user.get("status") == STATUS_APPROVED:
            return RedeemResult(outcome="already_approved", user=dict(existing_user))

        invite = data["invites"].get(normalized)
        if not isinstance(invite, dict):
            return RedeemResult(outcome="invalid")

        if invite.get("revoked"):
            return RedeemResult(outcome="revoked", invite=dict(invite))

        used_by = list(invite.get("used_by") or [])
        uses = int(invite.get("uses") or 0)
        max_uses = int(invite.get("max_uses") or 1)
        already_used_this_code = uid in used_by

        if (
            isinstance(existing_user, dict)
            and existing_user.get("status") == STATUS_PENDING
            and (already_used_this_code or bool(invite.get("requires_approval", True)))
        ):
            return RedeemResult(
                outcome="already_pending",
                user=dict(existing_user),
                invite=dict(invite),
            )

        if not already_used_this_code and uses >= max_uses:
            return RedeemResult(outcome="exhausted", invite=dict(invite))

        if not already_used_this_code:
            used_by.append(uid)
            invite["used_by"] = used_by
            invite["uses"] = uses + 1

        user_record = _upsert_user_fields(
            data["users"],
            uid,
            username=username,
            full_name=full_name,
        )
        now = _utc_now_iso()
        user_record["invite_code"] = normalized
        user_record["requested_at"] = now

        if invite.get("requires_approval", True):
            user_record["status"] = STATUS_PENDING
            user_record["approved_at"] = None
            user_record["approved_by"] = None
            outcome = STATUS_PENDING
        else:
            user_record["status"] = STATUS_APPROVED
            user_record["approved_at"] = now
            user_record["approved_by"] = invite.get("created_by")
            outcome = STATUS_APPROVED

        _save_store(resolved, data)
        return RedeemResult(
            outcome=outcome,
            user=dict(user_record),
            invite=dict(invite),
        )


def approve_user(
    user_id: int,
    approved_by: int,
    *,
    username: str | None = None,
    full_name: str | None = None,
    store_path: Path | str | None = DEFAULT_ACCESS_STORE_PATH,
) -> dict:
    """Approve a user so they can access all bot features."""
    resolved = _resolve_store_path(store_path)
    with _STORE_LOCK:
        data = _load_store(resolved)
        record = _upsert_user_fields(
            data["users"],
            int(user_id),
            username=username,
            full_name=full_name,
        )
        now = _utc_now_iso()
        record["status"] = STATUS_APPROVED
        record["approved_at"] = now
        record["approved_by"] = int(approved_by)
        _save_store(resolved, data)
        return dict(record)


def set_user_status(
    user_id: int,
    status: str,
    actor_id: int,
    store_path: Path | str | None = DEFAULT_ACCESS_STORE_PATH,
) -> dict | None:
    """Update an existing user's status to 'rejected' or 'revoked'."""
    if status not in {STATUS_REJECTED, STATUS_REVOKED}:
        raise ValueError(f"Noto'g'ri status: {status}")

    resolved = _resolve_store_path(store_path)
    with _STORE_LOCK:
        data = _load_store(resolved)
        key = str(int(user_id))
        record = data["users"].get(key)
        if not isinstance(record, dict):
            return None
        record["status"] = status
        record["updated_at"] = _utc_now_iso()
        record["reviewed_by"] = int(actor_id)
        _save_store(resolved, data)
        return dict(record)


def revoke_invite(
    code: str | None,
    store_path: Path | str | None = DEFAULT_ACCESS_STORE_PATH,
) -> dict | None:
    """Revoke an existing invitation code so it can no longer be redeemed."""
    normalized = _normalize_code(code)
    if not normalized:
        return None

    resolved = _resolve_store_path(store_path)
    with _STORE_LOCK:
        data = _load_store(resolved)
        invite = data["invites"].get(normalized)
        if not isinstance(invite, dict):
            return None
        invite["revoked"] = True
        _save_store(resolved, data)
        return dict(invite)


def list_invites(
    include_inactive: bool = False,
    store_path: Path | str | None = DEFAULT_ACCESS_STORE_PATH,
) -> list[dict]:
    """List invitation records, newest first."""
    resolved = _resolve_store_path(store_path)
    with _STORE_LOCK:
        data = _load_store(resolved)
        invites = [dict(v) for v in data["invites"].values() if isinstance(v, dict)]
    if not include_inactive:
        invites = [
            inv
            for inv in invites
            if not inv.get("revoked") and int(inv.get("uses") or 0) < int(inv.get("max_uses") or 1)
        ]
    invites.sort(key=lambda item: item.get("created_at") or "", reverse=True)
    return invites


def list_users(
    status: str | None = None,
    store_path: Path | str | None = DEFAULT_ACCESS_STORE_PATH,
) -> list[dict]:
    """List user access records, optionally filtered by status."""
    resolved = _resolve_store_path(store_path)
    with _STORE_LOCK:
        data = _load_store(resolved)
        users = [dict(v) for v in data["users"].values() if isinstance(v, dict)]
    if status is not None:
        users = [u for u in users if u.get("status") == status]
    users.sort(key=lambda item: item.get("updated_at") or "", reverse=True)
    return users
