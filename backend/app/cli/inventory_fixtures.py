"""Portable, HTTP-only Inventory fixture runner for the guarded local integration API.

Zero imports of the backend application, database engines, SQLAlchemy, psycopg,
FAISS, Ollama, or Neo4j. Communicates strictly via credentialed loopback HTTP.

Target attestation limitation:
    An HTTP-only client cannot independently prove which physical PostgreSQL
    database sits behind ``http://127.0.0.1:8000/api/v1``. Operators MUST start
    the backend with the guarded integration entrypoint:
        uv --directory backend run --no-sync --no-env-file \\
            python -m app.cli.integration serve --target integration --port 8000
"""

from __future__ import annotations

import argparse
import errno
import getpass
import hashlib
import json
import os
import re
import stat
import sys
import tempfile
import warnings
from collections.abc import Iterator
from contextlib import contextmanager, suppress
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx

APPROVED_API_BASE = "http://127.0.0.1:8000/api/v1"
APPROVED_ORIGIN = "http://127.0.0.1:3000"
APPROVED_COOKIE_NAME = "ms_integration_session"
APPROVED_ADMIN_EMAIL = "int-admin@example.edu"
APPROVED_STUDENT_EMAIL = "int-student@example.edu"
APPROVED_DATASET_IDENTITY = "makerspace-v2-local-integration"
EXPECTED_MANIFEST_VERSION = "inventory-fixtures-v1"
APPROVED_MANIFEST_SHA256 = "95d1ae46723bd1e3e560c0bbe7035cec66579dcd8244ba0e3618d7cde59f8645"
JOURNAL_VERSION = "inventory-fixture-journal-v2"
DATASET_LOCK_NAME = "approved-dataset.lock"

DEFAULT_MANIFEST_PATH = (
    Path(__file__).resolve().parents[3]
    / "infrastructure"
    / "fixtures"
    / "inventory_fixture_manifest_v1.json"
)
DEFAULT_JOURNAL_PATH = (
    Path.home()
    / ".makerspace-v2-integration"
    / "private"
    / "fixture-journals"
    / "inventory_fixture_journal.json"
)
REPO_ROOT = Path(__file__).resolve().parents[3]

W10_TARGET_TYPES: dict[str, str] = {
    "stock_receipt": "resource",
    "stock_adjustment": "resource",
    "physical_count": "resource",
    "asset_register": "resource",
    "asset_retire": "resource_asset",
}

OP_STATES = frozenset(
    {"not_started", "pending", "committed_verified", "unresolved", "rejected_halted"}
)
ALLOWED_TRANSITIONS: dict[str, frozenset[str]] = {
    "not_started": frozenset({"pending", "rejected_halted"}),
    "pending": frozenset({"committed_verified", "unresolved", "rejected_halted"}),
    "unresolved": frozenset({"committed_verified", "unresolved", "rejected_halted"}),
    "committed_verified": frozenset({"committed_verified"}),
    "rejected_halted": frozenset({"rejected_halted", "unresolved"}),
}

_TEMPLATE_RE = re.compile(r"\$\{([a-z0-9_]+)\.id\}")
_SLUG_RE = re.compile(r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
_UUID_PATH = r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}"
_MUTATION_ROUTES = {
    "categories_create": ("/inventory/categories", None),
    "categories_lifecycle": ("/inventory/categories/{target}/deactivate", None),
    "resources_create": ("/inventory/resources", None),
    "resources_lifecycle": ("/inventory/resources/{target}/deactivate", None),
    "consumable_receipts": ("/inventory/resources/{target}/receipts", "stock_receipt"),
    "consumable_adjustments": ("/inventory/resources/{target}/adjustments", "stock_adjustment"),
    "physical_counts": ("/inventory/resources/{target}/physical-counts", "physical_count"),
    "asset_registrations": ("/inventory/resources/{target}/assets", "asset_register"),
    "asset_retirements": ("/inventory/assets/{target}/retire", "asset_retire"),
}
_READ_QUERIES = {
    "/inventory/categories": {"limit", "offset"},
    "/inventory/resources": {"limit", "offset", "stock_status", "is_active"},
    "/inventory/assets": {"limit", "offset"},
    "/inventory/movements": {"limit", "offset"},
    "/inventory/catalog/categories": {"limit", "offset"},
    "/inventory/catalog/resources": {"limit", "offset"},
    "/reports/dashboard": set(),
    "/reports/low-stock": {"limit", "offset"},
    "/audit-logs": {"limit", "offset"},
    "/auth/me": set(),
    "/auth/csrf": set(),
}


class FixtureRunnerError(RuntimeError):
    """Safe, credential-free diagnostic error."""


class AuthenticationHaltedError(FixtureRunnerError):
    """Raised when an authenticated session expires or loses authority."""


def _now_utc() -> str:
    return datetime.now(UTC).isoformat()


def _parse_strict_loopback_url(raw: str, *, expected: str, label: str) -> str:
    if raw != expected:
        raise FixtureRunnerError(
            f"{label} must match the exact approved integration URL '{expected}'."
        )
    return expected


def validate_target_config(
    *,
    target: str,
    api_base: str,
    origin: str,
    dataset_id: str,
    manifest_dataset_id: str,
) -> tuple[str, str, str]:
    if target != "integration":
        raise FixtureRunnerError("Explicit --target integration is required.")
    clean_api = _parse_strict_loopback_url(
        api_base, expected=APPROVED_API_BASE, label="API base URL"
    )
    clean_origin = _parse_strict_loopback_url(
        origin, expected=APPROVED_ORIGIN, label="Origin header"
    )
    if dataset_id != APPROVED_DATASET_IDENTITY or dataset_id != manifest_dataset_id:
        raise FixtureRunnerError(
            f"Dataset identity mismatch: supplied '{dataset_id}', "
            f"manifest requires '{manifest_dataset_id}'."
        )
    return clean_api, clean_origin, dataset_id


def _load_json_exact(raw_bytes: bytes, label: str) -> Any:
    def unique_object(pairs):
        obj = {}
        for key, value in pairs:
            if key in obj:
                raise FixtureRunnerError(f"Duplicate JSON object key in {label}.")
            obj[key] = value
        return obj

    def invalid_constant(_value):
        raise FixtureRunnerError(f"Non-finite JSON value in {label}.")

    try:
        return json.loads(
            raw_bytes.decode("utf-8"),
            parse_float=Decimal,
            parse_constant=invalid_constant,
            object_pairs_hook=unique_object,
        )
    except (UnicodeDecodeError, ValueError):
        raise FixtureRunnerError(f"Invalid JSON in {label}.") from None


def _to_json_serializable(value: Any) -> Any:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, list):
        return [_to_json_serializable(x) for x in value]
    if isinstance(value, dict):
        return {k: _to_json_serializable(v) for k, v in value.items()}
    return value


def _decimal(value: Any, *, field: str) -> Decimal:
    if type(value) not in (str, int, Decimal):
        raise FixtureRunnerError(f"Field '{field}' must be an exact decimal.")
    try:
        dec = Decimal(value)
    except InvalidOperation:
        raise FixtureRunnerError(f"Field '{field}' is not a valid decimal.") from None
    if not dec.is_finite():
        raise FixtureRunnerError(f"Field '{field}' must be finite.")
    return dec


def _uuid(value: Any) -> str:
    if not isinstance(value, str) or not re.fullmatch(_UUID_PATH, value):
        raise FixtureRunnerError("Expected a canonical UUID.")
    if UUID(value).int == 0:
        raise FixtureRunnerError("Expected a non-nil UUID.")
    return value


def _creation_alias(op: dict[str, Any]) -> str | None:
    if op["phase"] in {"categories_create", "resources_create"}:
        return op["target_alias"]
    return op.get("created_asset_alias")


def _resource_alias(op: dict[str, Any]) -> str:
    return op.get("resource_alias", op["target_alias"])


def _validate_operation_routes(manifest: dict[str, Any]) -> None:
    generated = {}
    for op in manifest["ordered_mutations"]:
        route = _MUTATION_ROUTES.get(op.get("phase"))
        if route is None or op.get("method") != "POST":
            raise FixtureRunnerError("Unapproved fixture operation method or phase.")
        template, operation = route
        expected_path = "/api/v1" + template.format(target="${" + op["target_alias"] + ".id}")
        if op.get("w10_operation") != operation or op.get("path") != expected_path:
            raise FixtureRunnerError("Unapproved fixture operation route.")
        references = set(_TEMPLATE_RE.findall(json.dumps([op["path"], op["body"]])))
        if not references <= generated.keys():
            raise FixtureRunnerError("Fixture operation has an unresolved or forward alias.")
        alias = _creation_alias(op)
        if alias is not None:
            if alias in generated:
                raise FixtureRunnerError("Fixture alias has multiple creation operations.")
            generated[alias] = op["op_id"]
    if generated.keys() != {
        entity["alias"]
        for group in ("categories", "resources", "assets")
        for entity in manifest[group]
    }:
        raise FixtureRunnerError("Fixture creation operations do not cover the approved aliases.")


def load_and_validate_manifest(
    manifest_path: Path,
    *,
    expected_sha256: str | None = None,
) -> tuple[dict[str, Any], str]:
    if not manifest_path.is_file():
        raise FixtureRunnerError(f"Manifest file not found: {manifest_path}")
    raw = manifest_path.read_bytes()
    digest = hashlib.sha256(raw).hexdigest()
    if expected_sha256 is not None and expected_sha256.strip().lower() != APPROVED_MANIFEST_SHA256:
        raise FixtureRunnerError("Manifest SHA-256 mismatch: only the approved digest is accepted.")
    if digest != APPROVED_MANIFEST_SHA256:
        raise FixtureRunnerError(
            f"Manifest SHA-256 mismatch: expected {APPROVED_MANIFEST_SHA256}, got {digest}."
        )
    manifest = _load_json_exact(raw, "manifest")
    if not isinstance(manifest, dict):
        raise FixtureRunnerError("Manifest root must be a JSON object.")
    if manifest.get("manifest_version") != EXPECTED_MANIFEST_VERSION:
        raise FixtureRunnerError(
            f"Unsupported manifest_version: {manifest.get('manifest_version')}."
        )

    for key in (
        "environment",
        "categories",
        "resources",
        "assets",
        "ordered_mutations",
        "expected_final_state",
    ):
        if key not in manifest:
            raise FixtureRunnerError(f"Manifest missing required section '{key}'.")

    env = manifest["environment"]
    if (
        env.get("api_base_url") != APPROVED_API_BASE
        or env.get("allowed_origin") != APPROVED_ORIGIN
        or env.get("session_cookie_name") != APPROVED_COOKIE_NAME
        or env.get("mutating_actor_email") != APPROVED_ADMIN_EMAIL
        or env.get("dataset_identity") != APPROVED_DATASET_IDENTITY
    ):
        raise FixtureRunnerError("Manifest environment does not match approved integration target.")

    aliases: set[str] = set()
    slugs: set[str] = set()
    skus: set[str] = set()
    tags: set[str] = set()
    serials: set[str] = set()

    for cat in manifest["categories"]:
        alias = cat.get("alias")
        slug = cat.get("slug")
        if not alias or alias in aliases:
            raise FixtureRunnerError(f"Duplicate or empty category alias: {alias!r}")
        if not slug or not _SLUG_RE.match(slug) or slug in slugs:
            raise FixtureRunnerError(f"Invalid or duplicate category slug: {slug!r}")
        aliases.add(alias)
        slugs.add(slug)

    for res in manifest["resources"]:
        alias = res.get("alias")
        sku = res.get("sku")
        if not alias or alias in aliases:
            raise FixtureRunnerError(f"Duplicate or empty resource alias: {alias!r}")
        if not sku or sku in skus:
            raise FixtureRunnerError(f"Duplicate or empty resource SKU: {sku!r}")
        if res.get("category_alias") not in aliases:
            raise FixtureRunnerError(f"Unknown category_alias on resource {alias!r}")
        _decimal(res.get("low_stock_threshold"), field=f"{alias}.low_stock_threshold")
        aliases.add(alias)
        skus.add(sku)

    for asset in manifest["assets"]:
        alias = asset.get("alias")
        tag = asset.get("asset_tag")
        serial = asset.get("serial_number")
        if not alias or alias in aliases:
            raise FixtureRunnerError(f"Duplicate or empty asset alias: {alias!r}")
        if not tag or tag in tags:
            raise FixtureRunnerError(f"Duplicate or empty asset_tag: {tag!r}")
        if serial is not None:
            if serial in serials:
                raise FixtureRunnerError(f"Duplicate serial_number: {serial!r}")
            serials.add(serial)
        if asset.get("resource_alias") not in aliases:
            raise FixtureRunnerError(f"Unknown resource_alias on asset {alias!r}")
        aliases.add(alias)
        tags.add(tag)

    ops = manifest["ordered_mutations"]
    if not isinstance(ops, list) or not ops:
        raise FixtureRunnerError("Manifest ordered_mutations must be a non-empty list.")
    seen_ops: set[str] = set()
    seen_w10_keys: set[tuple[str, str]] = set()
    prev_seq = 0
    for op in ops:
        seq = op.get("seq")
        op_id = op.get("op_id")
        if not isinstance(seq, int) or seq != prev_seq + 1:
            raise FixtureRunnerError(f"Invalid mutation sequence ordering at {op_id!r}: {seq!r}")
        prev_seq = seq
        if not op_id or op_id in seen_ops:
            raise FixtureRunnerError(f"Duplicate or empty op_id: {op_id!r}")
        for dep in op.get("depends_on", []):
            if dep not in seen_ops:
                raise FixtureRunnerError(
                    f"Operation {op_id!r} references missing or forward dependency {dep!r}."
                )
        w10_op = op.get("w10_operation")
        if w10_op is not None:
            if w10_op not in W10_TARGET_TYPES:
                raise FixtureRunnerError(f"Unsupported w10_operation: {w10_op!r}")
            if op.get("w11_target_type") != W10_TARGET_TYPES[w10_op]:
                raise FixtureRunnerError(f"Invalid w11_target_type on {op_id!r}.")
            key = op.get("idempotency_key")
            if not isinstance(key, str) or not key.strip() or len(key) > 128 or "," in key:
                raise FixtureRunnerError(f"Invalid idempotency_key on {op_id!r}.")
            if (w10_op, key) in seen_w10_keys:
                raise FixtureRunnerError(f"Duplicate W10 key on {op_id!r}.")
            seen_w10_keys.add((w10_op, key))
        seen_ops.add(op_id)

    _validate_operation_routes(manifest)
    return _to_json_serializable(manifest), digest


def _private_directory() -> Path:
    return Path.home().resolve() / ".makerspace-v2-integration" / "private" / "fixture-journals"


def _check_file_info(info: os.stat_result) -> None:
    if (
        not stat.S_ISREG(info.st_mode)
        or info.st_nlink != 1
        or getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
        or (os.name == "posix" and (info.st_mode & 0o077 or info.st_uid != os.getuid()))
    ):
        raise FixtureRunnerError("Expected a private regular file without links.")


def _check_file(path: Path) -> None:
    if path.exists() or path.is_symlink():
        _check_file_info(path.lstat())


def _validate_journal_path(journal_path: Path) -> Path:
    path = journal_path.expanduser().absolute()
    parent = _private_directory()
    if (
        path.parent != parent
        or parent.resolve() != parent
        or parent.is_relative_to(REPO_ROOT.resolve())
        or path.suffix != ".json"
        or path.resolve() != path
    ):
        raise FixtureRunnerError(
            "Journal must be a JSON file in the dedicated private directory outside the repository."
        )
    _check_file(path)
    return path


def _ensure_private_directory(parent: Path) -> None:
    if parent.resolve() != parent:
        raise FixtureRunnerError("Private journal directory cannot be redirected.")
    parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    info = parent.lstat()
    if not stat.S_ISDIR(info.st_mode) or (
        os.name == "posix" and (info.st_mode & 0o077 or info.st_uid != os.getuid())
    ):
        raise FixtureRunnerError(
            "Private journal directory must be owned by the operator with mode 0700."
        )


@contextmanager
def _file_lock(lock_path: Path) -> Iterator[None]:
    _ensure_private_directory(lock_path.parent)
    _check_file(lock_path)
    fd = os.open(lock_path, os.O_CREAT | os.O_RDWR | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(fd, "r+b") as fh:
        _check_file_info(os.fstat(fd))
        if not os.path.samestat(lock_path.lstat(), os.fstat(fd)):
            raise FixtureRunnerError("Lock file changed while opening it.")
        try:
            if os.name == "nt":
                import msvcrt

                fh.seek(0)
                msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)
            else:
                import fcntl

                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            raise FixtureRunnerError(
                "Another fixture runner holds the local execution lock."
            ) from None
        yield


@contextmanager
def acquire_journal_lock(journal_path: Path) -> Iterator[None]:
    _validate_journal_path(journal_path)
    with _file_lock(_private_directory() / DATASET_LOCK_NAME):
        yield


def _sync_directory(parent: Path) -> None:
    # Windows does not expose a portable stdlib directory fsync.
    if os.name != "posix":
        return
    fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY)
    try:
        try:
            os.fsync(fd)
        except OSError as exc:
            if exc.errno not in (errno.EINVAL, errno.ENOTSUP):
                raise
            warnings.warn(
                "Filesystem does not support directory fsync.", RuntimeWarning, stacklevel=2
            )
    finally:
        os.close(fd)


def atomic_write_journal(journal_path: Path, data: dict[str, Any]) -> None:
    """Persist before dispatch and halt if durability cannot be established."""
    _validate_journal_path(journal_path)
    _ensure_private_directory(journal_path.parent)
    temp_path = None
    try:
        fd, name = tempfile.mkstemp(prefix=".fixture-", suffix=".tmp", dir=journal_path.parent)
        temp_path = Path(name)
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
            json.dump(data, fh, indent=2, allow_nan=False)
            fh.write("\n")
            fh.flush()
            os.fsync(fh.fileno())
        _check_file(journal_path)
        os.replace(temp_path, journal_path)
        _sync_directory(journal_path.parent)
    except OSError:
        raise FixtureRunnerError(
            "Failed to persist execution journal; do not retry the mutation."
        ) from None
    finally:
        if temp_path is not None:
            temp_path.unlink(missing_ok=True)


def load_journal(journal_path: Path) -> dict[str, Any] | None:
    _validate_journal_path(journal_path)
    if not journal_path.exists():
        return None
    try:
        data = _load_json_exact(journal_path.read_bytes(), "execution journal")
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise FixtureRunnerError(f"Execution journal is corrupted or unreadable: {exc}") from None
    if not isinstance(data, dict) or data.get("journal_version") != JOURNAL_VERSION:
        raise FixtureRunnerError(
            "Incompatible journal. Fixture journal v2 is required; preserve the old file."
        )
    for required in (
        "manifest_version",
        "manifest_sha256",
        "api_base_url",
        "dataset_identity",
        "actor_uuid",
        "aliases",
        "operations",
    ):
        if required not in data:
            raise FixtureRunnerError(f"Execution journal missing required field '{required}'.")
    if not isinstance(data["operations"], list) or not isinstance(data["aliases"], dict):
        raise FixtureRunnerError("Execution journal has invalid operations or aliases structure.")
    for entry in data["operations"]:
        if not isinstance(entry, dict) or not isinstance(entry.get("state"), str):
            raise FixtureRunnerError("Malformed journal operation entry.")
        if entry["state"] not in OP_STATES:
            raise FixtureRunnerError("Invalid journal operation state.")
    return data


def verify_journal_binding(
    journal: dict[str, Any],
    *,
    manifest_version: str,
    manifest_sha256: str,
    api_base: str,
    dataset_id: str,
    actor_uuid: str | None = None,
    expected_ops: list[tuple[int, str]] | None = None,
) -> None:
    if journal["manifest_version"] != manifest_version:
        raise FixtureRunnerError("Journal manifest_version does not match manifest.")
    if journal["manifest_sha256"] != manifest_sha256:
        raise FixtureRunnerError("Journal manifest_sha256 does not match manifest.")
    if journal["api_base_url"] != api_base:
        raise FixtureRunnerError("Journal api_base_url does not match target.")
    if journal["dataset_identity"] != dataset_id:
        raise FixtureRunnerError("Journal dataset_identity does not match target.")
    _uuid(journal["actor_uuid"])
    if actor_uuid is not None and journal["actor_uuid"] != _uuid(actor_uuid):
        raise FixtureRunnerError("Journal actor_uuid does not match authenticated actor.")
    if expected_ops is not None:
        actual_ops = [(e.get("seq"), e.get("op_id")) for e in journal["operations"]]
        if actual_ops != expected_ops:
            raise FixtureRunnerError("Journal operation list does not match manifest ordering.")


def _set_op_state(entry: dict[str, Any], new_state: str) -> None:
    cur = entry["state"]
    if new_state not in ALLOWED_TRANSITIONS.get(cur, frozenset()):
        raise FixtureRunnerError(
            f"Illegal state transition on {entry['op_id']}: {cur} -> {new_state}"
        )
    entry["state"] = new_state


def _init_journal(
    *,
    manifest: dict[str, Any],
    manifest_sha256: str,
    api_base: str,
    dataset_id: str,
    actor_email: str,
    actor_uuid: str,
) -> dict[str, Any]:
    return {
        "journal_version": JOURNAL_VERSION,
        "manifest_version": manifest["manifest_version"],
        "manifest_sha256": manifest_sha256,
        "api_base_url": api_base,
        "dataset_identity": dataset_id,
        "actor_email": actor_email,
        "actor_uuid": actor_uuid,
        "created_at_utc": _now_utc(),
        "status": "in_progress",
        "aliases": {},
        "operations": [
            {
                "seq": op["seq"],
                "op_id": op["op_id"],
                "phase": op["phase"],
                "state": "not_started",
                "w10_operation": op.get("w10_operation"),
                "target_type": op.get("w11_target_type"),
                "target_uuid": None,
                "idempotency_key": op.get("idempotency_key"),
                "request_payload": None,
                "response": None,
                "http_status": None,
                "resolved_entity_id": None,
                "inventory_revision_after": None,
                "on_hand_after": None,
                "recorded_at_utc": None,
                "error": None,
            }
            for op in manifest["ordered_mutations"]
        ],
    }


def _resolve_template(value: Any, aliases: dict[str, str]) -> Any:
    if isinstance(value, str):

        def _repl(match: re.Match[str]) -> str:
            alias = match.group(1)
            if alias not in aliases:
                raise FixtureRunnerError(f"Unresolved logical alias '${{{alias}.id}}'.")
            return aliases[alias]

        return _TEMPLATE_RE.sub(_repl, value)
    if isinstance(value, list):
        return [_resolve_template(x, aliases) for x in value]
    if isinstance(value, dict):
        return {k: _resolve_template(v, aliases) for k, v in value.items()}
    return value


def _validate_request(request: httpx.Request) -> None:
    url = request.url
    if (
        url.scheme != "http"
        or url.host != "127.0.0.1"
        or url.port != 8000
        or url.userinfo
        or url.fragment
        or request.headers.get("host") != "127.0.0.1:8000"
        or request.headers.get("origin") != APPROVED_ORIGIN
        or not url.raw_path.startswith(b"/api/v1/")
        or b"%" in url.raw_path.split(b"?", 1)[0]
    ):
        raise FixtureRunnerError("Refusing request outside the approved local fixture API.")
    path = url.path.removeprefix("/api/v1")
    keys = [key for key, _ in url.params.multi_items()]
    if len(set(keys)) != len(keys):
        raise FixtureRunnerError("Duplicate request query parameter.")
    if request.method == "GET":
        allowed = _READ_QUERIES.get(path)
        if allowed is not None and set(keys) <= allowed:
            return
        if not keys and (
            re.fullmatch(r"/inventory/resources/" + _UUID_PATH, path)
            or re.fullmatch(r"/inventory/assets/" + _UUID_PATH + r"/admin", path)
        ):
            return
        if path in {f"/inventory/operations/{op}/outcome" for op in W10_TARGET_TYPES} and keys == [
            "target_id"
        ]:
            _uuid(url.params["target_id"])
            return
    if (
        request.method == "POST"
        and not url.query
        and (
            path in {"/auth/login", "/auth/logout"}
            or any(
                re.fullmatch(re.escape(template).replace(r"\{target\}", _UUID_PATH), path)
                for template, _ in _MUTATION_ROUTES.values()
            )
        )
    ):
        return
    raise FixtureRunnerError("Unapproved fixture method, route, or query.")


class _FixtureClient(httpx.Client):
    def build_request(self, method, url, **kwargs):
        path = str(url)
        if (
            not path.startswith("/")
            or path.startswith("//")
            or any(segment in {".", ".."} for segment in path.split("/"))
            or any(char in path for char in "%?#\\")
        ):
            raise FixtureRunnerError("Fixture requests require a plain relative API path.")
        return super().build_request(method, url, **kwargs)


def _build_client(
    api_base: str,
    *,
    transport: httpx.BaseTransport | None = None,
) -> httpx.Client:
    return _FixtureClient(
        base_url=_parse_strict_loopback_url(api_base, expected=APPROVED_API_BASE, label="API base"),
        timeout=20.0,
        follow_redirects=False,
        trust_env=False,
        transport=transport,
        event_hooks={"request": [_validate_request]},
    )


def _check_response_no_redirect(resp: httpx.Response, label: str) -> None:
    if 300 <= resp.status_code < 400:
        raise FixtureRunnerError(f"Refused redirect ({resp.status_code}) on {label}.")


def authenticate_actor(
    client: httpx.Client,
    *,
    origin: str,
    expected_email: str,
    password: str,
    required_permissions: set[str],
) -> tuple[str, str, dict[str, Any]]:
    """Authenticate and verify integration cookie, actor email, and required permissions."""
    r = client.post(
        "/auth/login",
        headers={"Origin": origin},
        json={"email": expected_email, "password": password},
    )
    _check_response_no_redirect(r, "/auth/login")
    if r.status_code != 200:
        raise FixtureRunnerError(
            f"Authentication failed for {expected_email}: HTTP {r.status_code}."
        )
    if not any(
        cookie.name == APPROVED_COOKIE_NAME
        and cookie.value
        and cookie.domain in {"127.0.0.1", ".127.0.0.1"}
        and cookie.path == "/"
        for cookie in r.cookies.jar
    ):
        raise FixtureRunnerError(
            "Expected a fresh ms_integration_session cookie for the pinned host."
        )
    me = client.get("/auth/me", headers={"Origin": origin})
    _check_response_no_redirect(me, "/auth/me")
    if me.status_code != 200:
        raise FixtureRunnerError(
            f"Failed to verify actor identity via /auth/me: HTTP {me.status_code}."
        )
    me_data = _object(_load_json_exact(me.content, "actor response"))
    user = _object(me_data.get("user"))
    actor_uuid = _uuid(user.get("id"))
    if user.get("email") != expected_email or user.get("is_active") is not True:
        raise FixtureRunnerError("Authenticated actor mismatch for the active synthetic account.")
    perms = me_data.get("permissions")
    if not isinstance(perms, list) or not all(isinstance(item, str) for item in perms):
        raise FixtureRunnerError("Actor permissions response is malformed.")
    missing = sorted(required_permissions - set(perms))
    if missing:
        raise FixtureRunnerError(
            f"Authenticated actor '{expected_email}' lacks required permissions: {missing}."
        )
    csrf_resp = client.get("/auth/csrf", headers={"Origin": origin})
    _check_response_no_redirect(csrf_resp, "/auth/csrf")
    if csrf_resp.status_code != 200:
        raise FixtureRunnerError(f"Failed to acquire CSRF token: HTTP {csrf_resp.status_code}.")
    csrf_token = _object(_load_json_exact(csrf_resp.content, "CSRF response")).get("csrf_token")
    if not isinstance(csrf_token, str) or not csrf_token:
        raise FixtureRunnerError("Backend returned an invalid CSRF token response.")
    return actor_uuid, csrf_token, me_data


def _logout_quietly(client: httpx.Client, *, origin: str, csrf_token: str) -> None:
    with suppress(Exception):
        client.post("/auth/logout", headers={"Origin": origin, "X-CSRF-Token": csrf_token})


def _read_password_interactive(email: str) -> str:
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        try:
            pw = getpass.getpass(f"Password for {email}: ")
        except getpass.GetPassWarning:
            raise FixtureRunnerError(
                "Secure interactive password input is unavailable in this shell."
            ) from None
    if not pw:
        raise FixtureRunnerError("Password must be non-empty.")
    return pw


def _object(data: Any) -> dict[str, Any]:
    if not isinstance(data, dict):
        raise FixtureRunnerError("Expected an API response object.")
    return data


def _read(client, path, origin, *, params=None) -> dict[str, Any]:
    response = client.get(path, params=params, headers={"Origin": origin})
    _check_response_no_redirect(response, path)
    if response.status_code in (401, 403):
        raise AuthenticationHaltedError("Session expired or lost read permission.")
    if response.status_code != 200:
        raise FixtureRunnerError(f"Read failed on {path}: HTTP {response.status_code}.")
    return _object(_load_json_exact(response.content, path))


def _fetch_all_pages(
    client: httpx.Client,
    path: str,
    *,
    origin: str,
    params: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], int]:
    items: list[dict[str, Any]] = []
    ids: set[str] = set()
    total: int | None = None
    limit = 100
    while True:
        offset = len(items)
        body = _read(
            client, path, origin, params={**(params or {}), "limit": limit, "offset": offset}
        )
        page, page_total = body.get("items"), body.get("total")
        if (
            not isinstance(page, list)
            or type(page_total) is not int
            or page_total < 0
            or type(body.get("offset")) is not int
            or body["offset"] != offset
            or type(body.get("limit")) is not int
            or body["limit"] != limit
            or (total is not None and total != page_total)
            or offset > page_total
            or len(page) != min(limit, page_total - offset)
        ):
            raise FixtureRunnerError(f"Inconsistent pagination on {path}.")
        total = page_total
        for row in page:
            identifier = _uuid(_object(row).get("id"))
            if identifier in ids:
                raise FixtureRunnerError(f"Duplicate paginated identity on {path}.")
            ids.add(identifier)
        items.extend(page)
        if len(items) == total:
            return items, total


def assert_fresh_inventory_empty(client: httpx.Client, *, origin: str) -> None:
    """Confirm all Inventory business collections are completely empty across all pages."""
    for path in (
        "/inventory/categories",
        "/inventory/resources",
        "/inventory/assets",
        "/inventory/movements",
    ):
        items, total = _fetch_all_pages(client, path, origin=origin)
        if total != 0 or items:
            raise FixtureRunnerError(
                f"Refusing fresh fixture execution: {path} is non-empty (total={total})."
            )


def _fields(data: Any, expected: dict[str, Any], label: str) -> None:
    row = _object(data)
    for key, value in expected.items():
        if key not in row:
            raise FixtureRunnerError(f"Missing {label} field '{key}'.")
        actual = row[key]
        if isinstance(value, Decimal):
            matches = _decimal(actual, field=key) == value
        else:
            matches = type(value) is type(actual) and actual == value
        if not matches:
            raise FixtureRunnerError(f"Unexpected {label} field '{key}'.")


def _without(row: dict[str, Any], *keys: str) -> dict[str, Any]:
    return {key: value for key, value in row.items() if key not in keys}


def _manifest_entity(manifest, group, alias):
    return next(row for row in manifest[group] if row["alias"] == alias)


def _expected_effect(manifest, op, aliases, actor_uuid):
    """Project the approved operation at its original position in the fixture sequence."""
    earlier = manifest["ordered_mutations"][: op["seq"] - 1]
    phase = op["phase"]
    alias = op["target_alias"]
    body = op["body"] or {}
    effect = {}
    if phase.startswith("categories_"):
        meta = _manifest_entity(manifest, "categories", alias)
        effect["categories"] = {
            **_without(meta, "alias", "parent_alias", "final_is_active"),
            "id": aliases[alias],
            "parent_id": aliases[meta["parent_alias"]] if meta["parent_alias"] else None,
            "is_active": phase == "categories_create",
        }
        return effect

    resource_alias = _resource_alias(op)
    resource_id = aliases[resource_alias]
    meta = _manifest_entity(manifest, "resources", resource_alias)
    prev = [
        old
        for old in earlier
        if _resource_alias(old) == resource_alias and old.get("w10_operation")
    ]
    before = sum((Decimal(old["expected_on_hand_delta"]) for old in prev), Decimal(0))
    after = before + Decimal(op.get("expected_on_hand_delta", "0"))
    revision = sum(old["expected_revision_delta"] for old in prev)
    revision += op.get("expected_revision_delta", 0)
    active = phase != "resources_lifecycle" and not any(
        old["phase"] == "resources_lifecycle" and old["target_alias"] == resource_alias
        for old in earlier
    )
    effect["resources"] = {
        **_without(meta, "alias", "category_alias", "final_is_active"),
        "id": resource_id,
        "category_id": aliases[meta["category_alias"]],
        "low_stock_threshold": Decimal(meta["low_stock_threshold"]),
        "is_active": active,
        "on_hand_qty": after,
        "available_qty": after,
        "reserved_qty": Decimal(0),
        "allocated_qty": Decimal(0),
        "unavailable_qty": Decimal(0),
        "inventory_revision": str(revision),
    }

    asset_id = None
    if phase.startswith("asset_"):
        asset_alias = op.get("created_asset_alias", alias)
        asset_id = aliases[asset_alias]
        asset = _manifest_entity(manifest, "assets", asset_alias)
        retired = phase == "asset_retirements"
        effect["assets"] = {
            **_without(asset, "alias", "resource_alias", "final_status", "notes"),
            "id": asset_id,
            "resource_id": resource_id,
            "resource_type": meta["resource_type"],
            "usage_mode": meta["usage_mode"],
            "status": "retired" if retired else "available",
            "is_bookable": False if retired else asset["is_bookable"],
            "max_booking_duration_minutes": None
            if retired
            else asset["max_booking_duration_minutes"],
        }
    if op["movement_type"] is not None:
        effect["movement"] = {
            "asset_id": asset_id,
            "resource_id": resource_id,
            "resource_type": meta["resource_type"],
            "movement_type": op["movement_type"],
            "quantity": abs(after - before),
            "on_hand_before": before,
            "on_hand_after": after,
            "actor_id": actor_uuid,
            "reason": body["reason"],
            "reference_type": body.get("reference_type"),
            "reference_id": body.get("reference_id"),
            **{
                f"{field}_{when}": Decimal(0)
                for field in ("reserved", "allocated", "unavailable")
                for when in ("before", "after")
            },
        }
    return effect


def _only_fields(row, expected, optional, label):
    _fields(row, expected, label)
    if set(row) - expected.keys() - optional:
        raise FixtureRunnerError(f"Unexpected fields in {label}.")
    for key in optional & row.keys():
        if key in {"created_at", "updated_at"}:
            _check_timestamp(row[key])
        elif row[key] is not None and not isinstance(row[key], str):
            raise FixtureRunnerError(f"Malformed optional {label} field.")


def _check_timestamp(value):
    if not isinstance(value, str):
        raise FixtureRunnerError("Missing or malformed fixture timestamp.")
    try:
        if datetime.fromisoformat(value).utcoffset() is None:
            raise ValueError
    except ValueError:
        raise FixtureRunnerError("Invalid fixture timestamp.") from None


def _validated_result(manifest, op, data, aliases, actor_uuid):
    """Validate before publishing an alias or recording an immutable response."""
    row = _object(data)
    phase = op["phase"]
    alias = _creation_alias(op)
    created_id = None
    if alias is not None:
        entity = _object(row.get("asset")) if phase == "asset_registrations" else row
        created_id = _uuid(entity.get("id"))
        if created_id in aliases.values():
            raise FixtureRunnerError("Created entity conflicts with an existing journal alias.")
        aliases = {**aliases, alias: created_id}

    effect = _expected_effect(manifest, op, aliases, actor_uuid)
    stamps = {"created_at", "updated_at"}
    if not op.get("w10_operation"):
        group, expected = next(iter(effect.items()))
        _only_fields(row, expected, stamps, group)
        return aliases, expected["id"], effect

    expected_keys = {"resource", "movement", "replayed"}
    if phase.startswith("asset_"):
        expected_keys.add("asset")
        _only_fields(
            row.get("asset"),
            effect["assets"],
            stamps | {"resource_name", "resource_sku"},
            "asset response",
        )
    if phase == "physical_counts":
        expected_keys.add("no_change")
        _fields(row, {"no_change": op["expected_no_change"]}, "physical count")
    if row.get("replayed") is not False or set(row) != expected_keys:
        raise FixtureRunnerError("Malformed original fixture response.")
    _only_fields(row.get("resource"), effect["resources"], stamps, "resource response")
    movement = row["movement"]
    if "movement" in effect:
        movement_id = _uuid(_object(movement).get("id"))
        _only_fields(
            movement,
            {**effect["movement"], "id": movement_id},
            stamps | {"resource_name", "resource_sku", "asset_tag", "actor_name"},
            "movement response",
        )
    else:
        if movement is not None:
            raise FixtureRunnerError("Zero-difference count must not return a movement.")
        movement_id = None
    entity_id = (
        effect["assets"]["id"] if "assets" in effect else movement_id or effect["resources"]["id"]
    )
    return aliases, entity_id, effect


def _request_evidence(op, aliases):
    target = None if _creation_alias(op) == op["target_alias"] else aliases[op["target_alias"]]
    return {
        "target_uuid": target,
        "request_payload": _resolve_template(op["body"], aliases),
    }


def _verify_entries(manifest, journal):
    """Rebuild the proven alias map in execution order and validate every state."""
    actor = _uuid(journal.get("actor_uuid"))
    proto = _init_journal(
        manifest=manifest,
        manifest_sha256=APPROVED_MANIFEST_SHA256,
        api_base=APPROVED_API_BASE,
        dataset_id=APPROVED_DATASET_IDENTITY,
        actor_email=APPROVED_ADMIN_EMAIL,
        actor_uuid=actor,
    )
    if (
        journal["journal_version"] != JOURNAL_VERSION
        or set(journal) - {"completed_at_utc"} != set(proto)
        or journal["actor_email"] != APPROVED_ADMIN_EMAIL
        or journal["status"]
        not in {
            "in_progress",
            "completed",
            "halted_unresolved",
            "halted_auth_expired",
            "halted_unexpected_status",
            "halted_malformed_response",
        }
    ):
        raise FixtureRunnerError("Malformed fixture journal metadata.")
    _check_timestamp(journal["created_at_utc"])
    aliases = {}
    count = 0
    outstanding = False
    movements = set()
    for op, entry, initial in zip(
        manifest["ordered_mutations"], journal["operations"], proto["operations"], strict=True
    ):
        if set(entry) != set(initial):
            raise FixtureRunnerError("Incomplete or unexpected journal operation evidence.")
        binding_fields = (
            "seq",
            "op_id",
            "phase",
            "w10_operation",
            "target_type",
            "idempotency_key",
        )
        _fields(entry, {key: initial[key] for key in binding_fields}, "operation binding")
        state = entry["state"]
        if state == "not_started":
            _fields(entry, initial, "unstarted operation")
            outstanding = True
            continue
        if outstanding or state not in {
            "pending",
            "unresolved",
            "rejected_halted",
            "committed_verified",
        }:
            raise FixtureRunnerError("Journal is not a legal sequential execution prefix.")
        _fields(entry, _request_evidence(op, aliases), "original request evidence")
        _check_timestamp(entry["recorded_at_utc"])
        if state != "committed_verified":
            if any(
                entry[key] is not None
                for key in (
                    "response",
                    "resolved_entity_id",
                    "inventory_revision_after",
                    "on_hand_after",
                )
            ) or (entry["http_status"] is not None and type(entry["http_status"]) is not int):
                raise FixtureRunnerError("Unresolved operation contains invalid result evidence.")
            if entry["error"] is not None and not isinstance(entry["error"], str):
                raise FixtureRunnerError("Invalid journal error evidence.")
            outstanding = True
            continue
        aliases, entity_id, effect = _validated_result(
            manifest, op, entry["response"], aliases, actor
        )
        if "movement" in effect:
            mid = entry["response"]["movement"]["id"]
            if mid in movements:
                raise FixtureRunnerError("Multiple journal operations refer to the same movement.")
            movements.add(mid)
        _fields(entry, _completion_evidence(op, entity_id, effect), "committed result")
        count += 1
    if journal["aliases"] != aliases:
        raise FixtureRunnerError(
            "Journal aliases do not match their completed creation operations."
        )
    if journal["status"] == "completed" and (
        count != len(manifest["ordered_mutations"])
        or not isinstance(journal.get("completed_at_utc"), str)
    ):
        raise FixtureRunnerError("Journal claims completion without a fully verified prefix.")
    if "completed_at_utc" in journal:
        if journal["status"] != "completed":
            raise FixtureRunnerError("Unexpected journal completion timestamp.")
        _check_timestamp(journal["completed_at_utc"])
    return count


def _completion_evidence(op, entity_id, effect):
    resource = effect.get("resources")
    return {
        "http_status": op["expected_status"],
        "resolved_entity_id": entity_id,
        "inventory_revision_after": resource["inventory_revision"] if resource else None,
        "on_hand_after": str(resource["on_hand_qty"].quantize(Decimal("0.001")))
        if resource
        else None,
        "error": None,
    }


def _publish_result(manifest, op, journal, entry, data):
    aliases, entity, effect = _validated_result(
        manifest, op, data, journal["aliases"], journal["actor_uuid"]
    )
    _set_op_state(entry, "committed_verified")
    entry.update(
        _completion_evidence(op, entity, effect), response=data, recorded_at_utc=_now_utc()
    )
    journal["aliases"] = aliases


def _validate_w11_payload(body: Any, *, expected_op: str) -> dict[str, Any]:
    required = {
        "operation",
        "outcome",
        "target_type",
        "target_id",
        "original_status",
        "original_response",
    }
    if not isinstance(body, dict) or set(body.keys()) != required:
        raise FixtureRunnerError("Malformed W11 outcome response envelope.")
    if body["operation"] != expected_op:
        raise FixtureRunnerError("W11 outcome operation mismatch.")
    if body["outcome"] not in ("committed", "unknown", "legacy_reconciliation_required"):
        raise FixtureRunnerError("Unknown W11 outcome value.")
    return body


def run_mutations(
    *,
    client: httpx.Client,
    origin: str,
    csrf_token: str,
    manifest: dict[str, Any],
    journal: dict[str, Any],
    journal_path: Path,
) -> dict[str, Any]:
    """Execute unstarted mutations strictly in order, persisting pending state BEFORE dispatch."""
    prefix = _check_journal(manifest, journal)
    entries_by_op = {e["op_id"]: e for e in journal["operations"]}
    if any(
        e["state"] in {"pending", "unresolved", "rejected_halted"} for e in journal["operations"]
    ):
        raise FixtureRunnerError(
            "Journal contains pending, unresolved, or halted operations. Run 'recover' first."
        )

    if prefix == 0:
        assert_fresh_inventory_empty(client, origin=origin)
        _verify_audits(client, origin, [], journal["actor_uuid"])

    if prefix == len(journal["operations"]):
        verify_http_state(client=client, origin=origin, manifest=manifest, journal=journal)
        return {"executed": 0, "skipped": prefix, "status": "completed"}
    if prefix:
        _verify_inventory_prefix(client, origin, manifest, journal, prefix)
    executed = 0
    skipped = 0

    for op in manifest["ordered_mutations"]:
        entry = entries_by_op[op["op_id"]]
        if entry["state"] == "committed_verified":
            skipped += 1
            continue

        # Validate prerequisite dependencies are committed_verified
        for dep in op.get("depends_on", []):
            if entries_by_op[dep]["state"] != "committed_verified":
                raise FixtureRunnerError(
                    f"Prerequisite '{dep}' is not committed_verified for '{op['op_id']}'."
                )

        aliases = journal["aliases"]
        resolved_path = _resolve_template(op["path"], aliases)
        rel_path = (
            resolved_path[len("/api/v1") :]
            if resolved_path.startswith("/api/v1")
            else resolved_path
        )
        evidence = _request_evidence(op, aliases)
        resolved_body = evidence["request_payload"]
        target_uuid = evidence["target_uuid"]

        # Pre-check authoritative revision when required by the operation payload
        if isinstance(resolved_body, dict) and "expected_revision" in resolved_body:
            rv = client.get(f"/inventory/resources/{target_uuid}", headers={"Origin": origin})
            _check_response_no_redirect(rv, f"/inventory/resources/{target_uuid}")
            if rv.status_code == 401:
                raise AuthenticationHaltedError("Session expired before revision pre-check.")
            if rv.status_code != 200:
                raise FixtureRunnerError(
                    f"Revision pre-check failed on {op['op_id']}: HTTP {rv.status_code}."
                )
            resource = _object(_load_json_exact(rv.content, "resource revision"))
            _fields(resource, {"id": target_uuid}, "revision preflight")
            cur_rev = resource.get("inventory_revision")
            if cur_rev != str(resolved_body["expected_revision"]):
                raise FixtureRunnerError(
                    f"Revision mismatch before {op['op_id']}: current={cur_rev}, "
                    f"expected={resolved_body['expected_revision']}."
                )

        # Persist pending state BEFORE dispatching HTTP mutation
        _set_op_state(entry, "pending")
        entry["target_uuid"] = target_uuid
        entry["request_payload"] = resolved_body
        entry["recorded_at_utc"] = _now_utc()
        atomic_write_journal(journal_path, journal)

        headers = {"Origin": origin, "X-CSRF-Token": csrf_token}
        if op.get("idempotency_key") is not None:
            headers["Idempotency-Key"] = op["idempotency_key"]

        try:
            resp = client.request(
                op["method"],
                rel_path,
                headers=headers,
                json=resolved_body if resolved_body is not None else None,
            )
            _check_response_no_redirect(resp, rel_path)
        except Exception as exc:
            _set_op_state(entry, "unresolved")
            entry["error"] = f"{type(exc).__name__}: transport failure"
            journal["status"] = "halted_unresolved"
            atomic_write_journal(journal_path, journal)
            raise FixtureRunnerError(
                f"Transport uncertainty on {op['op_id']}; state preserved as unresolved."
            ) from None

        if resp.status_code == 401:
            _set_op_state(entry, "unresolved")
            entry["http_status"] = 401
            entry["error"] = "Authentication expired during dispatch."
            journal["status"] = "halted_auth_expired"
            atomic_write_journal(journal_path, journal)
            raise AuthenticationHaltedError(
                f"Session expired on {op['op_id']}; mutation preserved as unresolved."
            )

        if resp.status_code != op["expected_status"]:
            _set_op_state(entry, "unresolved" if resp.status_code >= 500 else "rejected_halted")
            entry["http_status"] = resp.status_code
            entry["error"] = (
                f"Unexpected HTTP status {resp.status_code} (expected {op['expected_status']})."
            )
            journal["status"] = "halted_unexpected_status"
            atomic_write_journal(journal_path, journal)
            raise FixtureRunnerError(entry["error"])

        try:
            data = _object(_load_json_exact(resp.content, f"response:{op['op_id']}"))
            _publish_result(manifest, op, journal, entry, data)
        except FixtureRunnerError as exc:
            _set_op_state(entry, "unresolved")
            entry["http_status"] = resp.status_code
            entry["error"] = str(exc)
            journal["status"] = "halted_malformed_response"
            atomic_write_journal(journal_path, journal)
            raise

        atomic_write_journal(journal_path, journal)
        executed += 1

    verify_http_state(client=client, origin=origin, manifest=manifest, journal=journal)
    journal["status"] = "completed"
    journal["completed_at_utc"] = _now_utc()
    atomic_write_journal(journal_path, journal)
    return {"executed": executed, "skipped": skipped, "status": "completed"}


def _committed_outcome(client, origin, op, entry):
    response = client.get(
        f"/inventory/operations/{op['w10_operation']}/outcome",
        params={"target_id": entry["target_uuid"]},
        headers={"Origin": origin, "Idempotency-Key": entry["idempotency_key"]},
    )
    _check_response_no_redirect(response, "W11")
    if response.status_code in (401, 403):
        raise AuthenticationHaltedError("Session expired or lost permission during W11 recovery.")
    if response.status_code != 200:
        raise FixtureRunnerError(f"W11 lookup refused with HTTP {response.status_code}.")
    if response.headers.get("cache-control") != "no-store":
        raise FixtureRunnerError("W11 response is missing no-store.")
    body = _validate_w11_payload(
        _load_json_exact(response.content, "W11"), expected_op=op["w10_operation"]
    )
    if body["outcome"] != "committed":
        raise FixtureRunnerError(
            f"W11 outcome is {body['outcome']}; manual review required (no auto-retry)."
        )
    _fields(
        body,
        {
            "target_type": op["w11_target_type"],
            "target_id": entry["target_uuid"],
            "original_status": op["expected_status"],
        },
        "W11 committed metadata",
    )
    return _object(body["original_response"])


def _check_journal(manifest, journal):
    verify_journal_binding(
        journal,
        manifest_version=manifest["manifest_version"],
        manifest_sha256=APPROVED_MANIFEST_SHA256,
        api_base=APPROVED_API_BASE,
        dataset_id=APPROVED_DATASET_IDENTITY,
        expected_ops=[(op["seq"], op["op_id"]) for op in manifest["ordered_mutations"]],
    )
    return _verify_entries(manifest, journal)


def recover_unresolved(
    *,
    client: httpx.Client,
    origin: str,
    manifest: dict[str, Any],
    journal: dict[str, Any],
    journal_path: Path,
) -> dict[str, Any]:
    """Recover a single W10 outcome. Never infer non-W10 provenance or redispatch."""
    index = _check_journal(manifest, journal)
    if index == len(journal["operations"]):
        return {"recovered": 0, "still_unresolved": 0}
    entry = journal["operations"][index]
    if entry["state"] == "not_started":
        return {"recovered": 0, "still_unresolved": 0}
    op = manifest["ordered_mutations"][index]
    # Even a rejection may describe a different attempt than the uncertain one.
    if entry["state"] == "rejected_halted":
        _set_op_state(entry, "unresolved")
    if not op.get("w10_operation"):
        _set_op_state(entry, "unresolved")
        entry["error"] = (
            "Non-W10 operation requires manual reconciliation; current state cannot prove origin."
        )
        journal["status"] = "halted_unresolved"
        atomic_write_journal(journal_path, journal)
        raise FixtureRunnerError(entry["error"])
    try:
        original = _committed_outcome(client, origin, op, entry)
        _publish_result(manifest, op, journal, entry, original)
    except (FixtureRunnerError, httpx.HTTPError):
        _set_op_state(entry, "unresolved")
        entry["error"] = "W11 recovery did not establish an exact committed result."
        journal["status"] = "halted_unresolved"
        atomic_write_journal(journal_path, journal)
        raise
    journal["status"] = "in_progress"
    atomic_write_journal(journal_path, journal)
    return {"recovered": 1, "still_unresolved": 0}


def _inventory_rows(client, origin):
    return {
        group: _fetch_all_pages(client, f"/inventory/{group}", origin=origin)[0]
        for group in ("categories", "resources", "assets", "movements")
    }


def _discover_aliases(manifest, rows):
    """For partial verification, identify stable fixture names without inventing W11 handles."""
    aliases = {}
    for group, key in (("categories", "slug"), ("resources", "sku"), ("assets", "asset_tag")):
        for entity in manifest[group]:
            matches = [item["id"] for item in rows[group] if item.get(key) == entity[key]]
            if len(matches) != 1 or matches[0] in aliases.values():
                raise FixtureRunnerError("Missing or ambiguous fixture identity.")
            aliases[entity["alias"]] = matches[0]
    return aliases


def _audit_expected(op, effect, movement_id):
    phase = op["phase"]
    body = op["body"] or {}
    if "categories" in effect:
        kind, entity = "category", effect["categories"]
        after = (
            {key: entity[key] for key in ("slug", "name", "parent_id", "is_active")}
            if phase == "categories_create"
            else {"is_active": False}
        )
    elif "assets" in effect:
        kind, entity = "resource_asset", effect["assets"]
        after = {
            "status": entity["status"],
            "is_bookable": entity["is_bookable"],
            "movement_id": movement_id,
            "on_hand_qty": effect["resources"]["on_hand_qty"],
        }
        if phase == "asset_registrations":
            after.update(
                {
                    key: entity[key]
                    for key in (
                        "resource_id",
                        "asset_tag",
                        "serial_number",
                        "condition",
                        "max_booking_duration_minutes",
                    )
                }
            )
        else:
            after["reason"] = body["reason"]
    else:
        kind, entity = "resource", effect["resources"]
        if phase == "resources_create":
            after = {
                key: entity[key]
                for key in (
                    "category_id",
                    "sku",
                    "name",
                    "resource_type",
                    "usage_mode",
                    "low_stock_threshold",
                    "requires_approval",
                    "is_active",
                )
            }
        elif phase == "resources_lifecycle":
            after = {"is_active": False}
        else:
            after = {
                "on_hand_qty": entity["on_hand_qty"],
                "inventory_revision": entity["inventory_revision"],
            }
            if movement_id:
                after.update(movement_id=movement_id, movement_type=op["movement_type"])
            if phase == "physical_counts":
                after["counted_quantity"] = Decimal(body["counted_quantity"])
    return {
        "action": op["audit_action"],
        "entity_type": kind,
        "entity_id": entity["id"],
        "reason": body.get("reason")
        if op.get("w10_operation") and kind != "resource_asset"
        else None,
    }, after


def _verify_audits(client, origin, expected, actor_uuid):
    rows, _ = _fetch_all_pages(client, "/audit-logs", origin=origin)
    indexed = {}
    for row in rows:
        action = row.get("action")
        if not isinstance(action, str):
            raise FixtureRunnerError("Missing audit action.")
        if action.startswith(("category.", "resource.", "asset.", "inventory.")):
            key = (action, _uuid(row.get("entity_id")))
            indexed.setdefault(key, []).append(row)
    for fields, after in expected:
        key = (fields["action"], fields["entity_id"])
        group = indexed.get(key, [])
        # Each movement has a unique required ID. No-op counts have a distinct action.
        matching = [
            index
            for index, row in enumerate(group)
            if "movement_id" not in after
            or (
                isinstance(row.get("after_data"), dict)
                and row["after_data"].get("movement_id") == after["movement_id"]
            )
        ]
        if len(matching) != 1:
            raise FixtureRunnerError("Missing or ambiguous fixture audit event.")
        row = group.pop(matching[0])
        _fields(row, {**fields, "actor_id": actor_uuid}, "fixture audit event")
        _fields(row.get("after_data"), after, "fixture audit payload")
    if any(indexed.values()):
        raise FixtureRunnerError("Unexpected Inventory audit events in fixture dataset.")


def _verify_inventory_prefix(client, origin, manifest, journal, count, *, actor_uuid=None):
    rows = _inventory_rows(client, origin)
    aliases = journal["aliases"] if journal else _discover_aliases(manifest, rows)
    actor_uuid = _uuid(journal["actor_uuid"] if journal else actor_uuid)
    current = {group: {} for group in ("categories", "resources", "assets")}
    movements = {row["id"]: row for row in rows["movements"]}
    audit = []
    w11_checked = 0
    for index, op in enumerate(manifest["ordered_mutations"][:count]):
        effect = _expected_effect(manifest, op, aliases, actor_uuid)
        for group in current.keys() & effect.keys():
            entity = effect[group]
            current[group][entity["id"]] = entity
        expected = effect.get("movement")
        movement_id = None
        entry = journal["operations"][index] if journal else None
        if entry is not None and op.get("w10_operation"):
            original = _committed_outcome(client, origin, op, entry)
            # Binding already revalidated the saved snapshot against the manifest.
            if original != entry["response"]:
                raise FixtureRunnerError("W11 original snapshot differs from the verified journal.")
            w11_checked += 1
        if expected is not None:
            if entry is not None:
                movement_id = entry["response"]["movement"]["id"]
            else:
                # Public movement evidence can identify the row, but not its W10 handle.
                matches = [
                    mid
                    for mid, row in movements.items()
                    if all(
                        row.get(key) == expected[key]
                        for key in ("resource_id", "asset_id", "movement_type", "reason")
                    )
                ]
                if len(matches) != 1:
                    raise FixtureRunnerError("Movement evidence is missing or ambiguous.")
                movement_id = matches[0]
            _fields(movements.pop(movement_id, None), expected, "fixture movement")
        audit.append(_audit_expected(op, effect, movement_id))

    for group, expected in current.items():
        if {row["id"] for row in rows[group]} != expected.keys():
            raise FixtureRunnerError(f"Current fixture {group} do not match the committed prefix.")
        for row in rows[group]:
            _fields(row, expected[row["id"]], f"fixture {group}")
    for item in manifest["assets"]:
        asset_id = aliases.get(item["alias"])
        if asset_id in current["assets"]:
            detail = _read(client, f"/inventory/assets/{asset_id}/admin", origin)
            _fields(
                detail,
                {**current["assets"][asset_id], "notes": item["notes"]},
                "asset admin detail",
            )
    if movements:
        raise FixtureRunnerError("Unexpected movements outside the committed fixture prefix.")
    _verify_audits(client, origin, audit, actor_uuid)
    return current, w11_checked


def _verify_stock_reports(client, origin, current):
    active = {rid for rid, row in current.items() if row["is_active"]}
    status = {"in_stock": set(), "low_stock": set(), "out_of_stock": set()}
    replenishment = set()
    for rid, row in current.items():
        qty, threshold = row["available_qty"], row["low_stock_threshold"]
        key = "out_of_stock" if qty <= 0 else "low_stock" if qty <= threshold else "in_stock"
        status[key].add(rid)
        if rid in active and qty <= threshold:
            replenishment.add(rid)
    for key, ids in status.items():
        for active_only in (False, True):
            params = {"stock_status": key}
            if active_only:
                params["is_active"] = "true"
            listed, _ = _fetch_all_pages(
                client, "/inventory/resources", origin=origin, params=params
            )
            if {row["id"] for row in listed} != (ids & active if active_only else ids):
                raise FixtureRunnerError(
                    "Stock classification identities do not match the fixture."
                )
    dashboard = _read(client, "/reports/dashboard", origin)
    _fields(
        dashboard.get("inventory"),
        {
            "active_resource_count": len(active),
            "low_stock_count": len(status["low_stock"] & active),
            "out_of_stock_count": len(status["out_of_stock"] & active),
            "total_on_hand_qty": sum((current[rid]["on_hand_qty"] for rid in active), Decimal(0)),
            "total_available_qty": sum(
                (current[rid]["available_qty"] for rid in active), Decimal(0)
            ),
        },
        "dashboard inventory",
    )
    low, _ = _fetch_all_pages(client, "/reports/low-stock", origin=origin)
    if {row["id"] for row in low} != replenishment:
        raise FixtureRunnerError("Replenishment identities do not match the fixture.")
    return len(replenishment)


def verify_http_state(
    *,
    client: httpx.Client,
    origin: str,
    manifest: dict[str, Any],
    journal: dict[str, Any] | None = None,
    student_client: httpx.Client | None = None,
    actor_uuid: str | None = None,
) -> dict[str, Any]:
    """Verify current business state and, with a complete journal, all original W11 results."""
    count = len(manifest["ordered_mutations"])
    if journal is not None and _check_journal(manifest, journal) != count:
        raise FixtureRunnerError("Full verification requires a complete verified journal.")
    current, w11_checked = _verify_inventory_prefix(
        client, origin, manifest, journal, count, actor_uuid=actor_uuid
    )
    totals = manifest["expected_final_state"]["totals"]
    if journal is not None and w11_checked != totals["idempotency_records_delta"]:
        raise FixtureRunnerError("Full verification requires all approved W11 outcomes.")
    replenishment_count = _verify_stock_reports(client, origin, current["resources"])
    if student_client is not None:
        for group in ("categories", "resources"):
            items, _ = _fetch_all_pages(
                student_client, f"/inventory/catalog/{group}", origin=origin
            )
            active = {rid for rid, row in current[group].items() if row["is_active"]}
            if {row["id"] for row in items} != active:
                raise FixtureRunnerError(
                    "Student catalog differs from the active fixture identities."
                )
    return {
        "http_verified": journal is not None,
        "verification_scope": "full_journal_backed" if journal else "partial_no_journal",
        "categories": len(current["categories"]),
        "resources": len(current["resources"]),
        "assets": len(current["assets"]),
        "movements": totals["inventory_movements_delta"],
        "dashboard_total_on_hand": "21.000",
        "replenishment_total": replenishment_count,
        "inventory_business_audit_events": count,
        "w11_committed_checked": w11_checked,
        "student_catalog_checked": student_client is not None,
        "db_internal_invariants_note": (
            "ACLs, retention flags, and direct database row counts are not verified by HTTP."
        ),
    }


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=__doc__,
        allow_abbrev=False,
    )
    sub = parser.add_subparsers(dest="command", required=True)
    for name in ("plan", "run", "recover", "verify"):
        p = sub.add_parser(name, allow_abbrev=False)
        p.add_argument("--target", choices=("integration",), required=True)
        p.add_argument("--dataset-id", required=True)
        p.add_argument("--api-base", default=APPROVED_API_BASE)
        p.add_argument("--origin", default=APPROVED_ORIGIN)
        p.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST_PATH)
        p.add_argument("--expected-manifest-sha256", default=None)
        p.add_argument("--journal", type=Path, default=DEFAULT_JOURNAL_PATH)
        if name == "verify":
            p.add_argument("--verify-student", action="store_true")
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    try:
        manifest, manifest_sha = load_and_validate_manifest(
            args.manifest,
            expected_sha256=args.expected_manifest_sha256,
        )
        api_base, origin, dataset_id = validate_target_config(
            target=args.target,
            api_base=args.api_base,
            origin=args.origin,
            dataset_id=args.dataset_id,
            manifest_dataset_id=manifest["environment"]["dataset_identity"],
        )
        journal_path = _validate_journal_path(args.journal)

        expected_ops = [(o["seq"], o["op_id"]) for o in manifest["ordered_mutations"]]
        if args.command == "plan":
            existing_journal = load_journal(journal_path)
            if existing_journal is not None:
                verify_journal_binding(
                    existing_journal,
                    manifest_version=manifest["manifest_version"],
                    manifest_sha256=manifest_sha,
                    api_base=api_base,
                    dataset_id=dataset_id,
                    expected_ops=expected_ops,
                )
                _verify_entries(manifest, existing_journal)
            print(
                json.dumps(
                    {
                        "command": "plan",
                        "status": "VALID",
                        "manifest_version": manifest["manifest_version"],
                        "manifest_sha256": manifest_sha,
                        "api_base": api_base,
                        "dataset_identity": dataset_id,
                        "categories": len(manifest["categories"]),
                        "resources": len(manifest["resources"]),
                        "assets": len(manifest["assets"]),
                        "ordered_mutations": len(manifest["ordered_mutations"]),
                        "journal_exists": existing_journal is not None,
                    },
                    indent=2,
                )
            )
            return 0

        password = _read_password_interactive(APPROVED_ADMIN_EMAIL)
        with acquire_journal_lock(journal_path), _build_client(api_base) as client:
            req_perms = {"inventory.read", "inventory.manage"}
            if args.command in {"run", "verify"}:
                req_perms |= {"reports.read", "audit.read"}
            actor_uuid, csrf_token, _ = authenticate_actor(
                client,
                origin=origin,
                expected_email=APPROVED_ADMIN_EMAIL,
                password=password,
                required_permissions=req_perms,
            )
            try:
                existing = load_journal(journal_path)
                if args.command == "run":
                    if existing is None:
                        journal = _init_journal(
                            manifest=manifest,
                            manifest_sha256=manifest_sha,
                            api_base=api_base,
                            dataset_id=dataset_id,
                            actor_email=APPROVED_ADMIN_EMAIL,
                            actor_uuid=actor_uuid,
                        )
                    else:
                        verify_journal_binding(
                            existing,
                            manifest_version=manifest["manifest_version"],
                            manifest_sha256=manifest_sha,
                            api_base=api_base,
                            dataset_id=dataset_id,
                            actor_uuid=actor_uuid,
                            expected_ops=expected_ops,
                        )
                        journal = existing
                    res = run_mutations(
                        client=client,
                        origin=origin,
                        csrf_token=csrf_token,
                        manifest=manifest,
                        journal=journal,
                        journal_path=journal_path,
                    )
                    print(json.dumps({"command": "run", **res}, indent=2))
                    return 0

                if args.command == "recover":
                    if existing is None:
                        raise FixtureRunnerError("No execution journal exists to recover.")
                    verify_journal_binding(
                        existing,
                        manifest_version=manifest["manifest_version"],
                        manifest_sha256=manifest_sha,
                        api_base=api_base,
                        dataset_id=dataset_id,
                        actor_uuid=actor_uuid,
                        expected_ops=expected_ops,
                    )
                    res = recover_unresolved(
                        client=client,
                        origin=origin,
                        manifest=manifest,
                        journal=existing,
                        journal_path=journal_path,
                    )
                    print(json.dumps({"command": "recover", **res}, indent=2))
                    return 0

                # verify
                if existing is not None:
                    verify_journal_binding(
                        existing,
                        manifest_version=manifest["manifest_version"],
                        manifest_sha256=manifest_sha,
                        api_base=api_base,
                        dataset_id=dataset_id,
                        actor_uuid=actor_uuid,
                        expected_ops=expected_ops,
                    )
                student_cli = None
                student_csrf = None
                try:
                    if args.verify_student:
                        st_pw = _read_password_interactive(APPROVED_STUDENT_EMAIL)
                        student_cli = _build_client(api_base)
                        _, student_csrf, _ = authenticate_actor(
                            student_cli,
                            origin=origin,
                            expected_email=APPROVED_STUDENT_EMAIL,
                            password=st_pw,
                            required_permissions={"inventory.browse"},
                        )
                    res = verify_http_state(
                        client=client,
                        origin=origin,
                        manifest=manifest,
                        journal=existing,
                        student_client=student_cli,
                        actor_uuid=actor_uuid,
                    )
                finally:
                    if student_cli is not None:
                        if student_csrf is not None:
                            _logout_quietly(student_cli, origin=origin, csrf_token=student_csrf)
                        student_cli.close()
                print(json.dumps({"command": "verify", **res}, indent=2))
                return 0
            finally:
                _logout_quietly(client, origin=origin, csrf_token=csrf_token)
    except FixtureRunnerError as exc:
        print(f"Fixture runner stopped: {exc}", file=sys.stderr)
        return 1
    except (OSError, EOFError, KeyboardInterrupt, httpx.HTTPError):
        print(
            "Fixture runner stopped on an I/O or operator interruption. Preserve the journal.",
            file=sys.stderr,
        )
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
