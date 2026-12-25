"""
_vault_core/_auth_gate.py
Handles HMAC-checksummed Teacher Unique ID generation, PBKDF2-SHA256 password
hashing, brute-force lockout, session verification, and strict READ vs WRITE RBAC.
"""

from __future__ import annotations

import datetime
import functools
import hashlib
import hmac
import json
import secrets
from dataclasses import dataclass
from typing import Any, Callable, TypeVar

from . import VaultAccessError, _CapabilityToken

F = TypeVar("F", bound=Callable[..., Any])

VALID_ROLES = frozenset({"TEACHER", "ADMIN", "CREATOR"})
VALID_GRADE_TIERS = frozenset(
    {"PRE_PRIMARY", "PRIMARY", "MIDDLE", "SECONDARY", "SENIOR_SECONDARY", "ALL"}
)
MAX_ACTIVE_TEACHERS = 40
MAX_FAILED_LOGINS = 5
LOCKOUT_SECONDS = 300  # 5-minute cooldown after 5 consecutive bad passwords


@dataclass(frozen=True)
class SessionContext:
    actor_id: str
    full_name: str
    role: str
    session_token: str
    issued_at: str


def require_permission(allowed_roles: set[str] | frozenset[str]) -> Callable[[F], F]:
    """
    Decorator blocking unauthenticated READ or unauthorized WRITE calls,
    and verifying that the capability ring has been properly sealed.
    """
    allowed = frozenset(allowed_roles)

    def decorator(func: F) -> F:
        @functools.wraps(func)
        def wrapper(self: Any, session: SessionContext | None, *args: Any, **kwargs: Any) -> Any:
            auth_gate = getattr(self, "_auth_gate", None)
            ring_manifest = getattr(self, "_ring_manifest", None)
            if auth_gate is None or not ring_manifest:
                raise VaultAccessError(
                    "Module capability ring is unsealed. Direct standalone calls are prohibited."
                )
            if session is None or not auth_gate.validate_session(session):
                raise VaultAccessError("Authentication required before accessing routine data.")
            if session.role not in allowed:
                raise VaultAccessError(
                    f"Access denied for role '{session.role}'. Required one of: {sorted(allowed)}."
                )
            return func(self, session, *args, **kwargs)

        return wrapper  # type: ignore[return-value]

    return decorator


class _AuthGate:
    def __init__(
        self,
        token: _CapabilityToken,
        expected_sig: str,
        master_secret: str,
        registration_secret: str,
        ledger: Any,
    ) -> None:
        self._badge = token.claim_slot("auth", expected_sig)
        self._auth_gate = self
        self._ring_manifest: dict[str, str] | None = None
        self._master_secret = master_secret.encode("utf-8")
        self._registration_secret = registration_secret.encode("utf-8")
        self._ledger = ledger
        self._active_sessions: dict[str, SessionContext] = {}
        self._failed_attempts: dict[str, list[float]] = {}

    def bind_ring_manifest(self, ring_manifest: dict[str, str]) -> None:
        if ring_manifest.get("auth") != self._badge:
            raise VaultAccessError("Ring manifest mismatch on _AuthGate.")
        self._ring_manifest = dict(ring_manifest)

    def _compute_id_checksum(self, base_id: str) -> str:
        digest = hmac.new(
            self._master_secret, base_id.encode("utf-8"), hashlib.sha256
        ).hexdigest()
        return digest[:4].upper()

    def mint_unique_teacher_id(self, year: int, sequence_no: int) -> str:
        """
        Generates a tamper-evident Teacher Unique ID: e.g., TCH-2026-001-8F3A.
        The trailing 4-character hex tag is an HMAC-SHA256 signature of the prefix.
        """
        if sequence_no < 0 or sequence_no > 999:
            raise ValueError("sequence_no must be between 0 and 999.")
        base_id = f"TCH-{year}-{sequence_no:03d}"
        checksum = self._compute_id_checksum(base_id)
        return f"{base_id}-{checksum}"

    def verify_unique_id_checksum(self, unique_id: str) -> bool:
        """Validates structural format and cryptographic HMAC checksum of a Unique ID."""
        if not isinstance(unique_id, str):
            return False
        parts = unique_id.strip().split("-")
        if len(parts) != 4 or parts[0] != "TCH":
            return False
        if not (parts[1].isdigit() and len(parts[1]) == 4):
            return False
        if not (parts[2].isdigit() and len(parts[2]) == 3):
            return False
        base_id = "-".join(parts[:3])
        return hmac.compare_digest(self._compute_id_checksum(base_id), parts[3].upper())

    @staticmethod
    def _hash_password(password: str, salt_hex: str | None = None) -> tuple[str, str]:
        if len(password) < 8:
            raise ValueError("Password must be at least 8 characters long.")
        salt = bytes.fromhex(salt_hex) if salt_hex else secrets.token_bytes(16)
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 200_000)
        return salt.hex(), dk.hex()

    def bootstrap_system_account(
        self,
        account_id: str,
        full_name: str,
        password: str,
        role: str = "CREATOR",
    ) -> bool:
        """
        Idempotently initializes a bootstrap CREATOR or ADMIN account if it does not
        already exist in the database. Returns True if newly created, False if existing.
        """
        if role not in {"CREATOR", "ADMIN"}:
            raise ValueError("bootstrap_system_account only supports CREATOR or ADMIN roles.")
        if not self.verify_unique_id_checksum(account_id):
            raise VaultAccessError("Bootstrap ID failed cryptographic checksum verification.")
        if self._ledger.get_user_raw(account_id) is not None:
            return False

        salt_hex, pw_hash = self._hash_password(password)
        self._ledger.insert_user_raw(
            teacher_id=account_id,
            full_name=full_name,
            role=role,
            grade_tier="ALL",
            subjects=["SYSTEM_ADMIN"],
            homeroom_class=None,
            max_daily_periods=0,
            is_placeholder=1,
            salt_hex=salt_hex,
            pw_hash=pw_hash,
        )
        self._ledger.append_audit(
            account_id,
            f"BOOTSTRAP_{role}",
            {"account_id": account_id, "full_name": full_name, "role": role},
        )
        return True

    def login(self, actor_id: str, password: str) -> SessionContext:
        """Authenticates a user ID + password and issues a signed SessionContext."""
        actor_id = actor_id.strip().upper() if isinstance(actor_id, str) else ""
        if not self.verify_unique_id_checksum(actor_id):
            raise VaultAccessError(f"Invalid or forged Unique ID checksum: '{actor_id}'.")

        now_ts = datetime.datetime.now(datetime.timezone.utc).timestamp()
        recent_failures = [
            t for t in self._failed_attempts.get(actor_id, []) if now_ts - t < LOCKOUT_SECONDS
        ]
        self._failed_attempts[actor_id] = recent_failures
        if len(recent_failures) >= MAX_FAILED_LOGINS:
            raise VaultAccessError(
                f"Account '{actor_id}' temporarily locked due to repeated failed sign-ins."
            )

        user = self._ledger.get_user_raw(actor_id)
        if not user or not user["active"]:
            raise VaultAccessError("Account not found or inactive.")

        _, computed_hash = self._hash_password_verify(password, user["pw_salt"])
        if not hmac.compare_digest(computed_hash, user["pw_hash"]):
            recent_failures.append(now_ts)
            self._failed_attempts[actor_id] = recent_failures
            if len(recent_failures) >= MAX_FAILED_LOGINS:
                self._ledger.append_audit(
                    actor_id,
                    "AUTH_LOCKOUT_ALERT",
                    {"failed_attempts": len(recent_failures)},
                )
            raise VaultAccessError("Invalid credentials.")

        self._failed_attempts.pop(actor_id, None)
        session = SessionContext(
            actor_id=actor_id,
            full_name=user["full_name"],
            role=user["role"],
            session_token=secrets.token_hex(24),
            issued_at=datetime.datetime.now(datetime.timezone.utc).isoformat(),
        )
        self._active_sessions[session.session_token] = session
        return session

    @staticmethod
    def _hash_password_verify(password: str, salt_hex: str) -> tuple[str, str]:
        salt = bytes.fromhex(salt_hex)
        dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 200_000)
        return salt_hex, dk.hex()

    def logout(self, session: SessionContext) -> None:
        self._active_sessions.pop(session.session_token, None)

    def validate_session(self, session: SessionContext | None) -> bool:
        if session is None:
            return False
        stored = self._active_sessions.get(session.session_token)
        return stored is not None and stored == session

    def get_session_by_token(self, token_str: str | None) -> SessionContext | None:
        if not token_str:
            return None
        return self._active_sessions.get(token_str)

    @require_permission({"ADMIN", "CREATOR"})
    def next_available_sequence(self, session: SessionContext, year: int = 2026) -> int:
        """Finds the next unused 3-digit sequence number for minting a new Teacher ID."""
        existing = self._ledger.list_all_user_ids_raw()
        used_seqs: set[int] = set()
        prefix = f"TCH-{year}-"
        for uid in existing:
            if uid.startswith(prefix):
                parts = uid.split("-")
                if len(parts) == 4 and parts[2].isdigit():
                    used_seqs.add(int(parts[2]))
        for seq in range(1, 1000):
            if seq not in used_seqs:
                return seq
        raise RuntimeError(f"All sequence slots exhausted for year {year}.")

    @require_permission({"ADMIN", "CREATOR"})
    def register_new_teacher(
        self,
        session: SessionContext,
        admin_registration_secret: str,
        year: int,
        sequence_no: int,
        full_name: str,
        role: str,
        grade_tier: str,
        subjects: list[str],
        initial_password: str,
        homeroom_class: str | None = None,
        max_daily_periods: int = 6,
        is_placeholder: bool = True,
    ) -> str:
        """
        Requires BOTH an authenticated ADMIN/CREATOR session AND the separate
        Admin Registration Secret to mint a new Teacher Unique ID.
        Enforces the school cap of at most 40 active teachers.
        """
        if not hmac.compare_digest(
            admin_registration_secret.encode("utf-8"), self._registration_secret
        ):
            raise VaultAccessError("Invalid Admin Registration Secret. ID creation blocked.")
        if role not in VALID_ROLES:
            raise ValueError(f"Role must be one of {sorted(VALID_ROLES)}.")
        if grade_tier not in VALID_GRADE_TIERS:
            raise ValueError(f"grade_tier must be one of {sorted(VALID_GRADE_TIERS)}.")
        if not subjects:
            raise ValueError("At least one subject qualification is required.")
        if role == "TEACHER" and self._ledger.count_active_teachers() >= MAX_ACTIVE_TEACHERS:
            raise ValueError(
                f"School capacity limit reached: maximum {MAX_ACTIVE_TEACHERS} active teachers."
            )

        new_id = self.mint_unique_teacher_id(year, sequence_no)
        if self._ledger.get_user_raw(new_id) is not None:
            raise VaultAccessError(f"Unique ID '{new_id}' is already registered.")

        salt_hex, pw_hash = self._hash_password(initial_password)
        self._ledger.insert_user_raw(
            teacher_id=new_id,
            full_name=full_name,
            role=role,
            grade_tier=grade_tier,
            subjects=subjects,
            homeroom_class=homeroom_class,
            max_daily_periods=max_daily_periods,
            is_placeholder=1 if is_placeholder else 0,
            salt_hex=salt_hex,
            pw_hash=pw_hash,
        )
        self._ledger.append_audit(
            session.actor_id,
            "MINT_UNIQUE_ID",
            {
                "new_id": new_id,
                "full_name": full_name,
                "role": role,
                "grade_tier": grade_tier,
                "subjects": subjects,
                "homeroom_class": homeroom_class,
                "is_placeholder": is_placeholder,
            },
        )
        return new_id

    @require_permission({"ADMIN", "CREATOR"})
    def update_teacher_profile(
        self,
        session: SessionContext,
        teacher_id: str,
        full_name: str | None = None,
        grade_tier: str | None = None,
        subjects: list[str] | None = None,
        homeroom_class: str | None = None,
        max_daily_periods: int | None = None,
        is_placeholder: bool = False,
    ) -> dict[str, Any]:
        """
        Allows Administration/Creator to replace placeholder teacher names, subjects,
        or homeroom assignments with live school roster data while preserving Unique IDs.
        """
        if not self.verify_unique_id_checksum(teacher_id):
            raise VaultAccessError(f"Invalid Unique ID checksum: '{teacher_id}'.")
        existing = self._ledger.get_user_raw(teacher_id)
        if not existing:
            raise KeyError(f"Teacher '{teacher_id}' not found.")

        updated_name = full_name if full_name is not None else existing["full_name"]
        updated_tier = grade_tier if grade_tier is not None else existing["grade_tier"]
        if updated_tier not in VALID_GRADE_TIERS:
            raise ValueError(f"Invalid grade_tier: {updated_tier}")
        updated_subjects = (
            subjects if subjects is not None else json.loads(existing["subjects_json"])
        )
        updated_homeroom = (
            homeroom_class if homeroom_class is not None else existing["homeroom_class"]
        )
        updated_max_p = (
            max_daily_periods
            if max_daily_periods is not None
            else int(existing["max_daily_periods"])
        )

        self._ledger.update_user_raw(
            teacher_id=teacher_id,
            full_name=updated_name,
            grade_tier=updated_tier,
            subjects=updated_subjects,
            homeroom_class=updated_homeroom,
            max_daily_periods=updated_max_p,
            is_placeholder=1 if is_placeholder else 0,
        )
        summary = {
            "teacher_id": teacher_id,
            "full_name": updated_name,
            "grade_tier": updated_tier,
            "subjects": updated_subjects,
            "homeroom_class": updated_homeroom,
            "max_daily_periods": updated_max_p,
            "is_placeholder": is_placeholder,
        }
        self._ledger.append_audit(session.actor_id, "UPDATE_TEACHER_PROFILE", summary)
        return summary

    @require_permission({"TEACHER", "ADMIN", "CREATOR"})
    def list_teachers(
        self, session: SessionContext, include_system_accounts: bool = False
    ) -> list[dict[str, Any]]:
        """
        Returns active teacher directory (excluding password salts/hashes).
        Requires authenticated READ access.
        """
        rows = self._ledger.list_users_raw(include_system_accounts=include_system_accounts)
        sanitized: list[dict[str, Any]] = []
        for r in rows:
            sanitized.append(
                {
                    "teacher_id": r["teacher_id"],
                    "full_name": r["full_name"],
                    "role": r["role"],
                    "grade_tier": r["grade_tier"],
                    "subjects": json.loads(r["subjects_json"]),
                    "homeroom_class": r["homeroom_class"],
                    "max_daily_periods": int(r["max_daily_periods"]),
                    "is_placeholder": bool(r["is_placeholder"]),
                    "active": bool(r["active"]),
                }
            )
        return sanitized

