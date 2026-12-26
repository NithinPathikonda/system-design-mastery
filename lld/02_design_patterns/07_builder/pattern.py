"""
Builder Pattern (Creational) - SDE-III Implementation
Scenario: Immutable DatabaseConfig Builder with cross-field validation.

Solves telescoping constructors, validates single-field and cross-field
invariants at build() time, masks secrets in repr(), and freezes nested
mappings with MappingProxyType so callers cannot mutate built configs.
"""

from __future__ import annotations
from dataclasses import dataclass, field
from types import MappingProxyType
from typing import Dict, Mapping, Optional


class ConfigBuildError(Exception):
    """Raised when DatabaseConfig parameters violate single- or cross-field invariants."""


@dataclass(frozen=True)
class DatabaseConfig:
    """Truly immutable database configuration (secrets omitted from repr)."""

    host: str
    port: int
    database_name: str
    username: str
    password: str = field(repr=False)
    min_connections: int = 1
    max_connections: int = 10
    timeout_seconds: float = 30.0
    ssl_enabled: bool = True
    connection_properties: Mapping[str, str] = field(default_factory=lambda: MappingProxyType({}))

    def __post_init__(self) -> None:
        # Freeze any plain dict passed directly to DatabaseConfig(...)
        if not isinstance(self.connection_properties, MappingProxyType):
            object.__setattr__(
                self, "connection_properties", MappingProxyType(dict(self.connection_properties))
            )


class DatabaseConfigBuilder:
    """Fluent Builder for DatabaseConfig with single- and cross-field validation."""

    def __init__(self) -> None:
        self._host: Optional[str] = None
        self._port: int = 5432
        self._database_name: Optional[str] = None
        self._username: Optional[str] = None
        self._password: Optional[str] = None
        self._min_connections: int = 1
        self._max_connections: int = 10
        self._timeout_seconds: float = 30.0
        self._ssl_enabled: bool = True
        self._connection_properties: Dict[str, str] = {}

    def with_host(self, host: str) -> DatabaseConfigBuilder:
        if not host.strip():
            raise ConfigBuildError("host must be non-empty")
        self._host = host.strip()
        return self

    def with_port(self, port: int) -> DatabaseConfigBuilder:
        if isinstance(port, bool) or not (1 <= port <= 65535):
            raise ConfigBuildError(f"port must be an int in [1, 65535], got {port!r}")
        self._port = port
        return self

    def with_database(self, name: str) -> DatabaseConfigBuilder:
        if not name.strip():
            raise ConfigBuildError("database name must be non-empty")
        self._database_name = name.strip()
        return self

    def with_credentials(self, username: str, password: str) -> DatabaseConfigBuilder:
        if not username.strip() or not password:
            raise ConfigBuildError("username and password must be non-empty")
        self._username = username.strip()
        self._password = password
        return self

    def with_pool_bounds(self, min_connections: int, max_connections: int) -> DatabaseConfigBuilder:
        if isinstance(min_connections, bool) or isinstance(max_connections, bool):
            raise ConfigBuildError("pool bounds must be integers")
        if min_connections < 1 or max_connections < 1:
            raise ConfigBuildError("pool bounds must be >= 1")
        self._min_connections = min_connections
        self._max_connections = max_connections
        return self

    def with_timeout(self, seconds: float) -> DatabaseConfigBuilder:
        if isinstance(seconds, bool) or seconds <= 0:
            raise ConfigBuildError(f"timeout_seconds must be > 0, got {seconds!r}")
        self._timeout_seconds = float(seconds)
        return self

    def with_ssl(self, enabled: bool) -> DatabaseConfigBuilder:
        self._ssl_enabled = bool(enabled)
        return self

    def add_property(self, key: str, value: str) -> DatabaseConfigBuilder:
        if not key.strip():
            raise ConfigBuildError("property key must be non-empty")
        self._connection_properties[key.strip()] = value
        return self

    def build(self) -> DatabaseConfig:
        """Validate required fields and cross-field invariants before creating the immutable object."""
        if not self._host:
            raise ConfigBuildError("host is required")
        if not self._database_name:
            raise ConfigBuildError("database name is required")
        if not self._username or not self._password:
            raise ConfigBuildError("credentials are required")
        if self._min_connections > self._max_connections:
            raise ConfigBuildError(
                f"min_connections ({self._min_connections}) cannot exceed "
                f"max_connections ({self._max_connections})"
            )
        sslmode = self._connection_properties.get("sslmode", "").lower()
        if not self._ssl_enabled and sslmode in {"require", "verify-ca", "verify-full"}:
            raise ConfigBuildError(
                f"conflicting config: ssl_enabled=False cannot be combined with sslmode={sslmode!r}"
            )

        return DatabaseConfig(
            host=self._host,
            port=self._port,
            database_name=self._database_name,
            username=self._username,
            password=self._password,
            min_connections=self._min_connections,
            max_connections=self._max_connections,
            timeout_seconds=self._timeout_seconds,
            ssl_enabled=self._ssl_enabled,
            connection_properties=MappingProxyType(dict(self._connection_properties)),
        )


if __name__ == "__main__":
    builder = (
        DatabaseConfigBuilder()
        .with_host("db.internal.prod.aws")
        .with_port(5432)
        .with_database("payments_ledger")
        .with_credentials("service_user", "superSecurePass#99")
        .with_pool_bounds(min_connections=5, max_connections=50)
        .with_timeout(5.0)
        .with_ssl(True)
        .add_property("application_name", "order_service")
    )
    cfg1 = builder.build()
    assert cfg1.host == "db.internal.prod.aws" and cfg1.port == 5432
    assert cfg1.min_connections == 5 and cfg1.max_connections == 50
    assert cfg1.connection_properties["application_name"] == "order_service"

    # 1. Edge case: secret password is never exposed in repr()
    assert "superSecurePass#99" not in repr(cfg1)

    # 2. Edge case: built config's nested mapping is truly immutable & isolated from later builder mutations
    try:
        cfg1.connection_properties["sslmode"] = "disable"  # type: ignore[index]
        raise AssertionError("connection_properties must be immutable")
    except TypeError:
        pass

    builder.add_property("application_name", "billing_worker")
    cfg2 = builder.build()
    assert cfg1.connection_properties["application_name"] == "order_service"
    assert cfg2.connection_properties["application_name"] == "billing_worker"

    # 3. Edge case: cross-field invariants rejected at build() time
    try:
        (
            DatabaseConfigBuilder()
            .with_host("db.local")
            .with_database("app")
            .with_credentials("u", "p")
            .with_pool_bounds(min_connections=20, max_connections=10)
            .build()
        )
        raise AssertionError("min_connections > max_connections must fail")
    except ConfigBuildError:
        pass

    try:
        (
            DatabaseConfigBuilder()
            .with_host("db.local")
            .with_database("app")
            .with_credentials("u", "p")
            .with_ssl(False)
            .add_property("sslmode", "verify-full")
            .build()
        )
        raise AssertionError("ssl_enabled=False with sslmode=verify-full must fail")
    except ConfigBuildError:
        pass

    # 4. Edge case: bool-as-int port, non-positive timeout, and missing required fields fail fast
    for bad_call in (
        lambda: DatabaseConfigBuilder().with_port(True),
        lambda: DatabaseConfigBuilder().with_timeout(0.0),
        lambda: DatabaseConfigBuilder().with_host("   "),
        lambda: DatabaseConfigBuilder().with_host("db.local").build(),
    ):
        try:
            bad_call()
            raise AssertionError("invalid builder input must raise ConfigBuildError")
        except ConfigBuildError:
            pass

    print("Builder pattern verified!")
