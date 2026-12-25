"""
_vault_core/__init__.py
Protected capability-token ring & secret loader for the School Routine Optimizer.

Sub-modules (_auth_gate, _ledger_chain, _ga_solver, _visualizer) are mutually
bound inside VaultHandle via a single-use runtime _CapabilityToken. Attempting
to import and instantiate internal classes directly outside unlock_vault()
raises VaultAccessError immediately.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
from pathlib import Path
from typing import Any

PROJECT_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SECRETS_FILE = PROJECT_ROOT / ".vault_secrets.env"
DEFAULT_DB_PATH = PROJECT_ROOT / "school_routine.db"


class VaultAccessError(PermissionError):
    """Raised when an unauthenticated or unauthorized call accesses core internals."""


class DataIntegrityError(RuntimeError):
    """Raised when the cryptographic SHA-256 audit chain or SQLite state digest fails verification."""


class _CapabilityToken:
    """
    Single-use runtime capability token proving callers passed through unlock_vault().
    Each core component claims its dedicated slot once; after VaultHandle seals the
    token, any further instantiation attempt (even with a leaked reference) fails.
    """

    _REQUIRED_SLOTS = frozenset({"ledger", "auth", "solver", "visualizer"})

    def __init__(self, vault_signature: str, ring_nonce: bytes) -> None:
        self._vault_signature = vault_signature
        self._ring_nonce = ring_nonce
        self._claimed_slots: dict[str, str] = {}
        self._sealed = False

    def claim_slot(self, slot_name: str, expected_signature: str) -> str:
        if self._sealed:
            raise VaultAccessError(
                f"Capability token is already sealed; cannot instantiate '{slot_name}'."
            )
        if slot_name not in self._REQUIRED_SLOTS:
            raise VaultAccessError(f"Unknown vault ring slot: '{slot_name}'.")
        if slot_name in self._claimed_slots:
            raise VaultAccessError(f"Duplicate instantiation blocked for slot '{slot_name}'.")
        if not hmac.compare_digest(self._vault_signature, expected_signature):
            raise VaultAccessError(f"Invalid capability signature for slot '{slot_name}'.")

        component_badge = hmac.new(
            self._ring_nonce,
            f"{slot_name}:{expected_signature}".encode("utf-8"),
            hashlib.sha256,
        ).hexdigest()
        self._claimed_slots[slot_name] = component_badge
        return component_badge

    def seal_ring(self) -> dict[str, str]:
        if set(self._claimed_slots.keys()) != self._REQUIRED_SLOTS:
            missing = sorted(self._REQUIRED_SLOTS - set(self._claimed_slots.keys()))
            raise VaultAccessError(f"Cannot seal incomplete vault ring; missing: {missing}")
        self._sealed = True
        return dict(self._claimed_slots)


def load_or_init_secrets(secrets_file: str | Path | None = None) -> dict[str, str]:
    """
    Loads school vault secrets from environment variables or a local .vault_secrets.env
    file. On first bootstrap, generates strong cryptographic secrets automatically so
    credentials never have to be hardcoded in source code.
    """
    target_path = Path(secrets_file) if secrets_file else DEFAULT_SECRETS_FILE
    file_values: dict[str, str] = {}

    if target_path.exists():
        for raw_line in target_path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, val = line.split("=", 1)
            file_values[key.strip()] = val.strip()

    keys_defaults = {
        "SCHOOL_MASTER_SECRET": lambda: f"MSTR-{secrets.token_urlsafe(28)}",
        "SCHOOL_REGISTRATION_SECRET": lambda: f"MINT-{secrets.token_urlsafe(20)}",
        "SCHOOL_CREATOR_INITIAL_PASSWORD": lambda: f"Creator#{secrets.token_hex(6)}",
        "SCHOOL_PRINCIPAL_INITIAL_PASSWORD": lambda: f"Principal#{secrets.token_hex(6)}",
    }

    resolved: dict[str, str] = {}
    wrote_new = False
    for key, generator in keys_defaults.items():
        env_val = os.environ.get(key)
        if env_val:
            resolved[key] = env_val
        elif key in file_values and file_values[key]:
            resolved[key] = file_values[key]
        else:
            resolved[key] = generator()
            file_values[key] = resolved[key]
            wrote_new = True

    if wrote_new and not os.environ.get("SCHOOL_SKIP_SECRET_WRITE"):
        lines = [
            "# Auto-generated local school vault credentials (DO NOT COMMIT TO GIT)",
            *[f"{k}={file_values[k]}" for k in keys_defaults],
            "",
        ]
        target_path.write_text("\n".join(lines), encoding="utf-8")

    return resolved


class VaultHandle:
    """
    Controlled facade exposing only RBAC-protected operations to top-level scripts
    and the web/CLI portal.
    """

    def __init__(
        self,
        master_secret: str,
        registration_secret: str,
        db_path: str | Path = DEFAULT_DB_PATH,
    ) -> None:
        if len(master_secret) < 16 or len(registration_secret) < 12:
            raise VaultAccessError(
                "Master secret (>=16 chars) and registration secret (>=12 chars) required."
            )

        ring_nonce = secrets.token_bytes(32)
        self._vault_sig = hmac.new(
            master_secret.encode("utf-8"),
            ring_nonce,
            hashlib.sha256,
        ).hexdigest()
        token = _CapabilityToken(self._vault_sig, ring_nonce)

        # Nested lazy imports bound strictly to the capability token & mutual ring
        from ._auth_gate import _AuthGate
        from ._ga_solver import _GeneticSubstitutionSolver
        from ._ledger_chain import _LedgerChain
        from ._visualizer import _TimetableVisualizer

        self._ledger = _LedgerChain(
            token=token,
            expected_sig=self._vault_sig,
            master_secret=master_secret,
            db_path=str(db_path),
        )
        self._auth = _AuthGate(
            token=token,
            expected_sig=self._vault_sig,
            master_secret=master_secret,
            registration_secret=registration_secret,
            ledger=self._ledger,
        )
        self._solver = _GeneticSubstitutionSolver(
            token=token,
            expected_sig=self._vault_sig,
            ledger=self._ledger,
        )
        self._viz = _TimetableVisualizer(
            token=token,
            expected_sig=self._vault_sig,
            ledger=self._ledger,
        )

        # Seal the capability ring and wire mutual authentication gates across all modules
        ring_manifest = token.seal_ring()
        self._ledger.bind_auth_gate(self._auth, ring_manifest)
        self._auth.bind_ring_manifest(ring_manifest)
        self._solver.bind_auth_gate(self._auth, ring_manifest)
        self._viz.bind_auth_gate(self._auth, ring_manifest)

    @property
    def auth(self) -> Any:
        return self._auth

    @property
    def ledger(self) -> Any:
        return self._ledger

    @property
    def solver(self) -> Any:
        return self._solver

    @property
    def visualizer(self) -> Any:
        return self._viz

    def close(self) -> None:
        """Closes the underlying SQLite connection cleanly."""
        self._ledger.close()

    def __enter__(self) -> VaultHandle:
        return self

    def __exit__(self, exc_type: Any, exc_val: Any, exc_tb: Any) -> None:
        self.close()


def unlock_vault(
    master_secret: str | None = None,
    registration_secret: str | None = None,
    db_path: str | Path = DEFAULT_DB_PATH,
    secrets_file: str | Path | None = None,
) -> VaultHandle:
    """
    Single entry point to initialize the protected school routine core.
    If secrets are omitted, securely loads (or initializes) .vault_secrets.env.
    """
    if master_secret is None or registration_secret is None:
        loaded = load_or_init_secrets(secrets_file)
        master_secret = master_secret or loaded["SCHOOL_MASTER_SECRET"]
        registration_secret = registration_secret or loaded["SCHOOL_REGISTRATION_SECRET"]

    return VaultHandle(
        master_secret=master_secret,
        registration_secret=registration_secret,
        db_path=db_path,
    )

