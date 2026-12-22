# Phase 7.4.1.3 — Password Security Design & Read-Only Audit

**Project:** Makerspace V2 (`D:/Makerspace-Capstone`, branch `develop`)  
**Mode:** Strictly read-only audit — no implementation files, dependencies, `.env`, migrations, DB roles, databases, Docker resources, or Git history were modified.  
**References:** [phase-7.4.1.1-authentication-design.md](file:///d:/Makerspace-Capstone/docs/audits/phase-7.4.1.1-authentication-design.md), [phase-7.4.1.2-session-model-results.md](file:///d:/Makerspace-Capstone/docs/audits/phase-7.4.1.2-session-model-results.md).

---

## 1. Existing Implementation Findings

- **Identity model ([identity.py](file:///d:/Makerspace-Capstone/backend/app/models/identity.py)):**
  - `User` has `password_hash: Mapped[str]` (`TEXT NOT NULL`), `email` (`VARCHAR(255)`, unique case-insensitively via `uq_users_email_lower`), `is_active` (`BOOLEAN`, default `true`), and `last_login_at` (`TIMESTAMPTZ`, nullable).
  - `UserSession` (`user_sessions`) is implemented and migrated to head `9a9a7e530518` on `makerspace_v2_test`.
- **Core directory (`backend/app/core/`):** Contains only `config.py` and `database.py` — **no `security.py` or password utilities exist yet**.
- **Exceptions ([errors.py](file:///d:/Makerspace-Capstone/backend/app/services/errors.py)):** Contains `ServiceError`, `NotFoundError`, `ValidationError`, `InactiveUserError`, `ConflictError`, `InsufficientStockError`, `DuplicateOperationError` — **no `AuthenticationError` exists yet**.
- **Services & schemas:** No login, password verification, or user-registration services/schemas exist yet.

---

## 2. Dependency Findings (`backend/pyproject.toml`)

Current runtime dependencies: `fastapi>=0.115`, `uvicorn[standard]>=0.30`, `pydantic-settings>=2.5`, `sqlalchemy>=2.0`, `psycopg[binary]>=3.2`, `alembic>=1.13`.

- `pwdlib[argon2]` is **not** installed.
- Argon2 support is **not** currently available.
- **Zero** conflicting or redundant password-hashing packages (`passlib`, `bcrypt`, `argon2-cffi`, etc.) exist.

---

## 3. Security Gaps

1. **No Argon2id hasher:** No utility to hash, verify, or upgrade password hashes.
2. **No password policy validation:** No min/max length guard (needed to prevent weak passwords and DoS hashing of multi-MB strings).
3. **No dummy verification helper:** Login for unknown emails must execute a dummy Argon2id verify to reduce timing-based account enumeration.
4. **No `AuthenticationError`:** Generic auth failures should map to HTTP `401 Unauthorized` without distinguishing unknown email, wrong password, or inactive account.
5. **No unusable-hash helper:** Automated/inactive `system` users need a guaranteed non-loginable marker hash (never accepted by `verify_password()`).

---

## 4. Recommended Implementation Design

### A. Dependency
Add **`pwdlib[argon2]>=0.2`** to `[project].dependencies` in [backend/pyproject.toml](file:///d:/Makerspace-Capstone/backend/pyproject.toml) and sync via `uv lock` / `uv sync`.

### B. `backend/app/core/security.py`
- `PASSWORD_MIN_LENGTH = 12` (NIST SP 800-63B aligned), `PASSWORD_MAX_LENGTH = 128` (DoS guard).
- Module-level Argon2id hasher: `_password_hasher = PasswordHash.recommended()` (or explicit `Argon2Hasher()`).
- Precomputed module-level `_DUMMY_PASSWORD_HASH` generated once at import using `_password_hasher.hash(...)` (for constant-cost dummy verification on unknown users).
- **Public functions:**
  1. `validate_password_policy(password: str) -> None`: rejects empty/non-string, `< 12` chars, or `> 128` chars with `ValidationError` (never strips characters, never echoes the password in errors).
  2. `hash_password(password: str) -> str`: validates policy, returns Argon2id hash string (`$argon2id$...`).
  3. `verify_password(password: str, password_hash: str) -> bool`: returns `False` safely for empty password, overly long password (`> 128`), unusable marker hash, or malformed hash (catches `UnknownHashError` / `ValueError` — never raises with hash contents).
  4. `verify_and_update_password(password: str, password_hash: str) -> tuple[bool, str | None]`: returns `(verified, new_hash_if_rehash_needed)` so login can transparently upgrade outdated Argon2 parameters.
  5. `verify_dummy_password(password: str) -> None`: runs `_password_hasher.verify(...)` against `_DUMMY_PASSWORD_HASH` and always discards the result.
  6. `generate_opaque_token(num_bytes: int = 32) -> str` & `hash_token(raw_token: str) -> str`: stdlib `secrets.token_urlsafe(num_bytes)` and lowercase 64-char hex `hashlib.sha256` (ready for Phase 7.4.1.4 session creation).

### C. Error Handling (`backend/app/services/errors.py`)
- Add `AuthenticationError(ServiceError)` with default safe message `"Invalid email or password."`.
- Never include plaintext passwords, hashes, or user-existence hints in exception messages or logs.

---

## 5. Test Plan (`tests/backend/test_password_security.py`)

Pure unit tests (no DB required):
1. `hash_password()` produces valid `$argon2id$` hash with unique random salt per call.
2. `verify_password()` accepts matching password and rejects wrong password.
3. `verify_password()` rejects empty, `> 128`-char, malformed, and unusable marker hashes cleanly (returns `False`, never leaks hash).
4. `verify_and_update_password()` verifies correctly and returns `(True, None)` for current parameters (and `(False, None)` on wrong password).
5. `validate_password_policy()` enforces `12 <= len <= 128`, preserves whitespace/unicode without stripping, and never includes password in error message.
6. `verify_dummy_password()` executes without raising and exposes no value.
7. `generate_opaque_token()` + `hash_token()` produce URL-safe tokens and lowercase 64-char hex SHA-256 digests matching `UserSession`'s `CHAR(64)` regex.

---

## 6. Risks & Open Decisions

- **Decision 1:** Approve adding `pwdlib[argon2]>=0.2` to `backend/pyproject.toml` (and running `uv add --project backend "pwdlib[argon2]"`).
- **Decision 2:** Confirm password length bounds (`12` min, `128` max).
- **Decision 3:** Confirm whether `generate_opaque_token()` / `hash_token()` should be included in `security.py` now or deferred to Phase 7.4.1.4.

---

## 7. Exact Implementation Scope for Phase 7.4.1.3 (Once Approved)

1. Add `pwdlib[argon2]` dependency to `backend/pyproject.toml` + `backend/uv.lock`.
2. Add `AuthenticationError` to `backend/app/services/errors.py` (and export in `services/__init__.py`).
3. Create `backend/app/core/security.py`.
4. Create `tests/backend/test_password_security.py`.
5. Run Ruff + `tests/backend` + confirm no DB/migration/route changes.
6. Write `docs/audits/phase-7.4.1.3-password-security-results.md`.

**Read-only audit complete. Stopped pending your review and approval.**
