"""
Single Responsibility Principle (SRP) - SDE-III Refactored

Each component has one clear actor / reason to change:
1. User (Domain Entity): identity and invariants (hides password_hash in repr).
2. PasswordHasher (Protocol + PBKDF2PasswordHasher): salted password hashing & verification.
3. UserRepository (Protocol + InMemoryUserRepository): atomic persistence & uniqueness.
4. EmailNotifier (Protocol + RecordingEmailNotifier): notification transport.
5. RegistrationService: coordinates the registration workflow without owning SQL, crypto, or SMTP.
"""

from __future__ import annotations
from dataclasses import dataclass, field
import hashlib
import hmac
import secrets
import threading
from typing import Dict, List, Optional, Protocol, Tuple
import uuid


class RegistrationError(Exception):
    """Base domain error for user registration."""


class InvalidUserInputError(RegistrationError):
    """Raised when username, email, or password is invalid."""


class DuplicateUsernameError(RegistrationError):
    """Raised when attempting to register an already taken username."""


@dataclass(frozen=True)
class User:
    id: str
    username: str
    email: str
    password_hash: str = field(repr=False)


class PasswordHasher(Protocol):
    def hash(self, raw_password: str) -> str: ...
    def verify(self, raw_password: str, stored_hash: str) -> bool: ...


class PBKDF2PasswordHasher:
    """
    Salted PBKDF2-HMAC-SHA256 password hasher using Python's standard library.
    (In production, Argon2id or scrypt is preferred; never use plain unsalted SHA-256.)
    """

    def __init__(self, iterations: int = 100_000) -> None:
        self._iterations = iterations

    def hash(self, raw_password: str) -> str:
        salt = secrets.token_bytes(16)
        dk = hashlib.pbkdf2_hmac("sha256", raw_password.encode("utf-8"), salt, self._iterations)
        return f"pbkdf2_sha256${self._iterations}${salt.hex()}${dk.hex()}"

    def verify(self, raw_password: str, stored_hash: str) -> bool:
        parts = stored_hash.split("$")
        if len(parts) != 4 or parts[0] != "pbkdf2_sha256":
            return False
        iterations = int(parts[1])
        salt = bytes.fromhex(parts[2])
        expected = bytes.fromhex(parts[3])
        candidate = hashlib.pbkdf2_hmac("sha256", raw_password.encode("utf-8"), salt, iterations)
        return hmac.compare_digest(candidate, expected)


class UserRepository(Protocol):
    def save_unique(self, user: User) -> None: ...
    def find_by_username(self, username: str) -> Optional[User]: ...


class InMemoryUserRepository:
    """Thread-safe repository enforcing case-insensitive username uniqueness atomically."""

    def __init__(self) -> None:
        self._store: Dict[str, User] = {}
        self._lock = threading.Lock()

    def save_unique(self, user: User) -> None:
        key = user.username.lower()
        with self._lock:
            if key in self._store:
                raise DuplicateUsernameError(f"username '{user.username}' already exists")
            self._store[key] = user

    def find_by_username(self, username: str) -> Optional[User]:
        with self._lock:
            return self._store.get(username.strip().lower())


class EmailNotifier(Protocol):
    def send_welcome(self, email: str, username: str) -> None: ...


class RecordingEmailNotifier:
    def __init__(self, *, should_fail: bool = False) -> None:
        self.should_fail = should_fail
        self.sent: List[Tuple[str, str]] = []
        self._lock = threading.Lock()

    def send_welcome(self, email: str, username: str) -> None:
        if self.should_fail:
            raise ConnectionError("SMTP server unreachable")
        with self._lock:
            self.sent.append((email, username))


class RegistrationService:
    def __init__(
        self,
        repository: UserRepository,
        hasher: PasswordHasher,
        notifier: EmailNotifier,
    ) -> None:
        self._repo = repository
        self._hasher = hasher
        self._notifier = notifier

    def register_user(self, username: str, email: str, raw_password: str) -> User:
        clean_user = username.strip()
        clean_email = email.strip()
        if not clean_user:
            raise InvalidUserInputError("username must be non-empty")
        if "@" not in clean_email or clean_email.startswith("@") or clean_email.endswith("@"):
            raise InvalidUserInputError(f"invalid email: {email!r}")
        if len(raw_password) < 8:
            raise InvalidUserInputError("password must be at least 8 characters")

        # Hash outside any repository lock (CPU-intensive KDF must not block other users).
        hashed_pwd = self._hasher.hash(raw_password)
        new_user = User(
            id=uuid.uuid4().hex[:8],
            username=clean_user,
            email=clean_email,
            password_hash=hashed_pwd,
        )
        self._repo.save_unique(new_user)
        self._notifier.send_welcome(clean_email, clean_user)
        return new_user


if __name__ == "__main__":
    # Use lower iterations in self-check so test suite finishes in milliseconds.
    repo = InMemoryUserRepository()
    hasher = PBKDF2PasswordHasher(iterations=10_000)
    notifier = RecordingEmailNotifier()
    service = RegistrationService(repository=repo, hasher=hasher, notifier=notifier)

    # 1. Happy path: salted hash verifies, password_hash omitted from repr, welcome email sent
    u1 = service.register_user("john_doe", "john@example.com", "mySuperSecret123")
    assert repo.find_by_username("JOHN_DOE") == u1
    assert hasher.verify("mySuperSecret123", u1.password_hash)
    assert not hasher.verify("wrongPassword", u1.password_hash)
    assert u1.password_hash not in repr(u1)
    assert notifier.sent == [("john@example.com", "john_doe")]

    # Two users with the exact same password get distinct salted hashes
    u2 = service.register_user("jane_doe", "jane@example.com", "mySuperSecret123")
    assert u1.password_hash != u2.password_hash

    # 2. Edge case: case-insensitive duplicate registration & concurrent race — only one succeeds
    try:
        service.register_user("John_Doe", "other@example.com", "anotherSecret123")
        raise AssertionError("case-insensitive duplicate username must fail")
    except DuplicateUsernameError:
        pass

    race_barrier = threading.Barrier(10)
    race_wins: List[str] = []
    win_lock = threading.Lock()

    def race_register(idx: int) -> None:
        race_barrier.wait()
        try:
            u = service.register_user("contested_user", f"u{idx}@example.com", "validPassword99")
            with win_lock:
                race_wins.append(u.id)
        except DuplicateUsernameError:
            pass

    threads = [threading.Thread(target=race_register, args=(i,)) for i in range(10)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert len(race_wins) == 1

    # 3. Edge case: invalid inputs rejected before hashing or saving
    for args in (
        ("   ", "a@b.com", "validPass123"),
        ("bob", "not-an-email", "validPass123"),
        ("bob", "bob@b.com", "short"),
    ):
        try:
            service.register_user(*args)
            raise AssertionError(f"invalid input {args!r} must fail")
        except InvalidUserInputError:
            pass

    # 4. Edge case: email outage after DB save propagates error without losing persisted user
    notifier.should_fail = True
    try:
        service.register_user("alice", "alice@example.com", "validPassword99")
        raise AssertionError("SMTP error should propagate")
    except ConnectionError:
        pass
    assert repo.find_by_username("alice") is not None

    print("Single Responsibility Principle verified!")
