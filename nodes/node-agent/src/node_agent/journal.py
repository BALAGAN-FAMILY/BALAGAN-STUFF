from __future__ import annotations

import hashlib
import json
import sqlite3
import threading
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal


class JournalError(RuntimeError):
    pass


class ReplayConflict(JournalError):
    pass


class StaleGeneration(JournalError):
    pass


@dataclass(frozen=True, slots=True)
class CommandAcceptance:
    command_id: str
    duplicate: bool
    status: str
    result: dict[str, Any] | None


class CommandJournal:
    def __init__(self, path: Path, *, read_only: bool = False) -> None:
        if not read_only:
            path.parent.mkdir(parents=True, exist_ok=True)
        self.path = path
        self._lock = threading.RLock()
        self._connection = sqlite3.connect(
            f"file:{path.as_posix()}?mode=ro" if read_only else path,
            isolation_level=None,
            check_same_thread=False,
            timeout=30.0,
            uri=read_only,
        )
        self._connection.row_factory = sqlite3.Row
        if read_only:
            self._connection.execute("PRAGMA query_only=ON")
        else:
            self._connection.execute("PRAGMA journal_mode=WAL")
            self._connection.execute("PRAGMA synchronous=FULL")
            self._migrate()

    def close(self) -> None:
        with self._lock:
            self._connection.close()

    def _migrate(self) -> None:
        self._connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS commands (
                command_id TEXT PRIMARY KEY,
                payload_hash TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                command_type TEXT NOT NULL,
                user_id TEXT NOT NULL,
                user_generation INTEGER NOT NULL,
                desired_revision INTEGER NOT NULL,
                status TEXT NOT NULL,
                result_json TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS user_generations (
                user_id TEXT PRIMARY KEY,
                highest_generation INTEGER NOT NULL,
                deleted INTEGER NOT NULL DEFAULT 0,
                client_uuid TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS metadata (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS target_revision_fences (
                user_id TEXT NOT NULL,
                instance_id TEXT NOT NULL,
                generation INTEGER NOT NULL,
                revision INTEGER NOT NULL,
                PRIMARY KEY(user_id, instance_id)
            );
            CREATE TABLE IF NOT EXISTS outbound_messages (
                message_id TEXT PRIMARY KEY,
                body_json TEXT NOT NULL,
                created_at TEXT NOT NULL,
                sent_at TEXT,
                last_attempt_at TEXT
            );
            CREATE TABLE IF NOT EXISTS subscription_replicas (
                token_hash TEXT PRIMARY KEY,
                content TEXT NOT NULL,
                headers_json TEXT NOT NULL,
                digest TEXT NOT NULL,
                version INTEGER NOT NULL,
                deleted INTEGER NOT NULL DEFAULT 0,
                updated_at TEXT NOT NULL
            );
            """
        )
        outbound_columns = {
            row["name"]
            for row in self._connection.execute(
                "PRAGMA table_info(outbound_messages)"
            ).fetchall()
        }
        if "last_attempt_at" not in outbound_columns:
            self._connection.execute(
                "ALTER TABLE outbound_messages ADD COLUMN last_attempt_at TEXT"
            )
        self._connection.execute(
            "CREATE INDEX IF NOT EXISTS ix_outbound_unacknowledged "
            "ON outbound_messages(sent_at, last_attempt_at, created_at)"
        )
        legacy = self._connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='subscription_cache'"
        ).fetchone()
        if legacy is not None:
            for row in self._connection.execute(
                "SELECT token, content, headers_json FROM subscription_cache"
            ).fetchall():
                token_digest = hashlib.sha256(str(row["token"]).encode()).hexdigest()
                headers = json.loads(row["headers_json"])
                content = str(row["content"])
                digest = _subscription_digest(content, headers)
                self._connection.execute(
                    "INSERT OR IGNORE INTO subscription_replicas "
                    "(token_hash, content, headers_json, digest, version, deleted, updated_at) "
                    "VALUES (?, ?, ?, ?, 0, 0, ?)",
                    (token_digest, content, json.dumps(headers), digest, _utc_now()),
                )
        columns = {
            row["name"]
            for row in self._connection.execute(
                "PRAGMA table_info(user_generations)"
            ).fetchall()
        }
        if "client_uuid" not in columns:
            self._connection.execute(
                "ALTER TABLE user_generations ADD COLUMN client_uuid TEXT"
            )
        missing = self._connection.execute(
            "SELECT user_id FROM user_generations "
            "WHERE client_uuid IS NULL OR client_uuid = ''"
        ).fetchall()
        for row in missing:
            self._connection.execute(
                "UPDATE user_generations SET client_uuid = ? WHERE user_id = ?",
                (str(uuid.uuid4()), row["user_id"]),
            )

    def initialize_revision_fences(self, default_targets: list[str]) -> None:
        """Preserve ordering across an upgrade, including unfinished commands."""
        with self._transaction():
            # Rebuild maxima on startup as well: an older rollback image may have
            # appended commands without updating this additive table.
            rows = self._connection.execute(
                "SELECT payload_json, result_json, user_id, user_generation, "
                "command_type, desired_revision FROM commands "
                "WHERE command_type IN "
                "('user.upsert','user.enable','user.disable','user.delete')"
            ).fetchall()
            for row in rows:
                payload = json.loads(row["payload_json"])
                targets = payload.get("target_inbound_instance_ids")
                if not targets:
                    result = (
                        json.loads(row["result_json"]) if row["result_json"] else {}
                    )
                    targets = sorted(
                        set(default_targets)
                        | {
                            effect["inbound_instance_id"]
                            for effect in result.get("payload", {}).get("effects", [])
                        }
                    )
                # Historical payloads may predate integer IDs. Their normalized
                # ledger columns are authoritative; do not revalidate old wire data.
                self._reserve_target_revisions(
                    {
                        "command_type": row["command_type"],
                        "desired_revision": row["desired_revision"],
                    },
                    targets,
                    identity=(row["user_id"], row["user_generation"]),
                )
            self._connection.execute(
                "INSERT INTO metadata(key,value) VALUES ('target_fences_initialized','1') "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value"
            )

    def _reserve_target_revisions(
        self,
        payload: Mapping[str, Any],
        targets: list[str],
        *,
        identity: tuple[str, int] | None = None,
    ) -> None:
        if payload["command_type"] not in {
            "user.upsert",
            "user.enable",
            "user.disable",
            "user.delete",
        }:
            return
        user_id, generation = (
            identity if identity is not None else _user_identity(payload)
        )
        for instance_id in targets:
            self._connection.execute(
                """INSERT INTO target_revision_fences
                (user_id,instance_id,generation,revision) VALUES (?,?,?,?)
                ON CONFLICT(user_id,instance_id) DO UPDATE SET
                    generation=excluded.generation, revision=excluded.revision
                WHERE excluded.generation > target_revision_fences.generation
                   OR (excluded.generation = target_revision_fences.generation
                       AND excluded.revision > target_revision_fences.revision)""",
                (user_id, instance_id, generation, payload["desired_revision"]),
            )

    def target_superseded(self, payload: Mapping[str, Any], instance_id: str) -> bool:
        user_id, generation = _user_identity(payload)
        with self._lock:
            current_user = self._connection.execute(
                "SELECT highest_generation FROM user_generations WHERE user_id=?",
                (user_id,),
            ).fetchone()
            fence = self._connection.execute(
                "SELECT generation,revision FROM target_revision_fences "
                "WHERE user_id=? AND instance_id=?",
                (user_id, instance_id),
            ).fetchone()
        return bool(
            (current_user and current_user["highest_generation"] > generation)
            or (
                fence
                and (fence["generation"], fence["revision"])
                > (generation, payload["desired_revision"])
            )
        )

    def accept(
        self, message: Mapping[str, Any], *, default_targets: list[str] | None = None
    ) -> CommandAcceptance:
        payload = message.get("payload")
        if not isinstance(payload, Mapping):
            raise JournalError("command payload must be an object")
        command_id = _command_id(payload)
        command_type = _required_string(payload, "command_type")
        user_id, user_generation = _user_identity(payload)
        desired_revision = payload.get("desired_revision")
        if not isinstance(desired_revision, int) or isinstance(desired_revision, bool):
            raise JournalError("desired_revision must be an integer")
        payload_json = json.dumps(
            payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
        payload_hash = hashlib.sha256(payload_json.encode()).hexdigest()
        now = _utc_now()

        with self._transaction():
            existing = self._connection.execute(
                "SELECT payload_hash, status, result_json FROM commands WHERE command_id = ?",
                (command_id,),
            ).fetchone()
            if existing is not None:
                if existing["payload_hash"] != payload_hash:
                    raise ReplayConflict(
                        "same command_id was delivered with a different payload"
                    )
                result = (
                    json.loads(existing["result_json"])
                    if existing["result_json"]
                    else None
                )
                return CommandAcceptance(command_id, True, existing["status"], result)

            if command_type.startswith("subscription.") or command_type == "node.probe":
                self._connection.execute(
                    """INSERT INTO commands(
                        command_id, payload_hash, payload_json, command_type, user_id,
                        user_generation, desired_revision, status, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 'accepted', ?, ?)""",
                    (
                        command_id,
                        payload_hash,
                        payload_json,
                        command_type,
                        user_id,
                        user_generation,
                        desired_revision,
                        now,
                        now,
                    ),
                )
                return CommandAcceptance(command_id, False, "accepted", None)

            generation = self._connection.execute(
                "SELECT highest_generation, deleted, client_uuid "
                "FROM user_generations WHERE user_id = ?",
                (user_id,),
            ).fetchone()
            client_uuid = str(uuid.uuid4())
            if generation is not None:
                highest = generation["highest_generation"]
                deleted = bool(generation["deleted"])
                if user_generation < highest:
                    raise StaleGeneration(
                        f"user generation {user_generation} is older than {highest}"
                    )
                if (
                    user_generation == highest
                    and deleted
                    and command_type != "user.delete"
                ):
                    raise StaleGeneration(
                        "deleted generation cannot be enabled or recreated"
                    )
                if user_generation == highest:
                    client_uuid = generation["client_uuid"]

            self._connection.execute(
                """
                INSERT INTO user_generations(
                    user_id, highest_generation, deleted, client_uuid
                ) VALUES (?, ?, 0, ?)
                ON CONFLICT(user_id) DO UPDATE SET
                    highest_generation = excluded.highest_generation,
                    deleted = CASE
                        WHEN excluded.highest_generation > user_generations.highest_generation
                        THEN 0 ELSE user_generations.deleted END,
                    client_uuid = CASE
                        WHEN excluded.highest_generation > user_generations.highest_generation
                        THEN excluded.client_uuid ELSE user_generations.client_uuid END
                """,
                (user_id, user_generation, client_uuid),
            )
            self._connection.execute(
                """
                INSERT INTO commands(
                    command_id, payload_hash, payload_json, command_type, user_id,
                    user_generation, desired_revision, status, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'accepted', ?, ?)
                """,
                (
                    command_id,
                    payload_hash,
                    payload_json,
                    command_type,
                    user_id,
                    user_generation,
                    desired_revision,
                    now,
                    now,
                ),
            )
            self._reserve_target_revisions(
                payload,
                payload.get("target_inbound_instance_ids") or default_targets or [],
            )
        return CommandAcceptance(command_id, False, "accepted", None)

    def client_uuid(self, user_id: str) -> str:
        with self._lock:
            row = self._connection.execute(
                "SELECT client_uuid FROM user_generations WHERE user_id = ?",
                (user_id,),
            ).fetchone()
        if row is None or not row["client_uuid"]:
            raise JournalError(f"unknown user_id: {user_id}")
        return row["client_uuid"]

    def user_ids_by_client_uuid(self) -> dict[str, str]:
        """Return active Xray credential UUIDs mapped to Core subscription IDs."""

        with self._lock:
            rows = self._connection.execute(
                "SELECT user_id, client_uuid FROM user_generations "
                "WHERE deleted = 0 AND client_uuid IS NOT NULL AND client_uuid != ''"
            ).fetchall()
        return {str(row["client_uuid"]): str(row["user_id"]) for row in rows}

    def subscription_manifest(self) -> dict[str, str]:
        with self._lock:
            rows = self._connection.execute(
                "SELECT token_hash, digest FROM subscription_replicas"
            ).fetchall()
        return {row["token_hash"]: row["digest"] for row in rows}

    def subscription_get(self, token: str) -> tuple[str, dict[str, str]] | None:
        token_digest = hashlib.sha256(token.encode()).hexdigest()
        with self._lock:
            row = self._connection.execute(
                "SELECT content, headers_json, deleted FROM subscription_replicas "
                "WHERE token_hash = ?",
                (token_digest,),
            ).fetchone()
        if row is None or row["deleted"]:
            return None
        return str(row["content"]), json.loads(row["headers_json"])

    def subscription_gone(self, token: str) -> bool:
        token_digest = hashlib.sha256(token.encode()).hexdigest()
        with self._lock:
            row = self._connection.execute(
                "SELECT deleted FROM subscription_replicas WHERE token_hash = ?",
                (token_digest,),
            ).fetchone()
        return row is not None and bool(row["deleted"])

    def apply_subscription(self, payload: Mapping[str, Any]) -> None:
        token_digest = payload.get("token_hash")
        legacy_token = payload.get("token")
        legacy_format = (
            token_digest is None
            and isinstance(legacy_token, str)
            and bool(legacy_token)
        )
        if legacy_format:
            token_digest = hashlib.sha256(legacy_token.encode()).hexdigest()
        if not isinstance(token_digest, str) or len(token_digest) != 64:
            raise JournalError("token_hash must be a SHA-256 hex digest")
        try:
            int(token_digest, 16)
        except ValueError as exc:
            raise JournalError("token_hash must be a SHA-256 hex digest") from exc
        version = payload.get("command_id")
        if not isinstance(version, int) or isinstance(version, bool) or version < 1:
            raise JournalError("invalid subscription version")
        deleted = payload.get("command_type") == "subscription.delete"
        content = "" if deleted else payload.get("content")
        headers = {} if deleted else payload.get("headers")
        if not isinstance(content, str) or not isinstance(headers, dict):
            raise JournalError("subscription body and headers must be valid")
        if any(
            not isinstance(key, str)
            or not isinstance(value, str)
            or "\r" in key + value
            or "\n" in key + value
            or key.lower()
            in {
                "date",
                "server",
                "x-request-id",
                "content-length",
                "connection",
                "transfer-encoding",
            }
            for key, value in headers.items()
        ):
            raise JournalError("subscription contains a forbidden HTTP header")
        digest = "deleted" if deleted else _subscription_digest(content, headers)
        if (
            not legacy_format or payload.get("digest") is not None
        ) and digest != payload.get("digest"):
            raise JournalError("subscription digest mismatch")
        with self._transaction():
            self._connection.execute(
                """INSERT INTO subscription_replicas
                (token_hash, content, headers_json, digest, version, deleted, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(token_hash) DO UPDATE SET
                    content = excluded.content,
                    headers_json = excluded.headers_json,
                    digest = excluded.digest,
                    version = excluded.version,
                    deleted = excluded.deleted,
                    updated_at = excluded.updated_at
                WHERE excluded.version > subscription_replicas.version""",
                (
                    token_digest,
                    content,
                    json.dumps(headers, ensure_ascii=False),
                    digest,
                    version,
                    int(deleted),
                    _utc_now(),
                ),
            )

    def mark_running(self, command_id: str) -> None:
        self._update_status(command_id, "running")

    def mark_result(self, command_id: str, result: Mapping[str, Any]) -> None:
        status = result.get("payload", {}).get("status")
        if status not in {"succeeded", "retrying", "failed", "expired"}:
            raise JournalError(f"invalid command result status: {status}")
        result_json = json.dumps(
            result, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
        with self._transaction():
            row = self._connection.execute(
                "SELECT command_type, user_id, user_generation, payload_json "
                "FROM commands WHERE command_id = ?",
                (command_id,),
            ).fetchone()
            if row is None:
                raise JournalError(f"unknown command_id: {command_id}")
            self._connection.execute(
                "UPDATE commands SET status = ?, result_json = ?, updated_at = ? WHERE command_id = ?",
                (status, result_json, _utc_now(), command_id),
            )
            payload = json.loads(row["payload_json"])
            tombstone_generation = payload.get("tombstone_generation", True)
            if (
                row["command_type"] == "user.delete"
                and status == "succeeded"
                and tombstone_generation is not False
                and not any(
                    effect.get("superseded")
                    for effect in result.get("payload", {}).get("effects", [])
                )
            ):
                self._connection.execute(
                    """
                    UPDATE user_generations SET deleted = 1
                    WHERE user_id = ? AND highest_generation = ?
                    """,
                    (row["user_id"], row["user_generation"]),
                )

    def get(self, command_id: str) -> CommandAcceptance | None:
        with self._lock:
            row = self._connection.execute(
                "SELECT status, result_json FROM commands WHERE command_id = ?",
                (command_id,),
            ).fetchone()
        if row is None:
            return None
        result = json.loads(row["result_json"]) if row["result_json"] else None
        return CommandAcceptance(command_id, True, row["status"], result)

    def set_applied_revision(self, revision: int) -> None:
        with self._transaction():
            current = self._connection.execute(
                "SELECT value FROM metadata WHERE key = 'applied_revision'"
            ).fetchone()
            highest = max(int(current["value"]) if current else 0, revision)
            self._connection.execute(
                """INSERT INTO metadata(key, value) VALUES ('applied_revision', ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value""",
                (str(highest),),
            )

    def applied_revision(self) -> int:
        return int(self.get_metadata("applied_revision", "0"))

    def set_metadata(self, key: str, value: str) -> None:
        with self._transaction():
            self._connection.execute(
                """
                INSERT INTO metadata(key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
                """,
                (key, value),
            )

    def get_metadata(self, key: str, default: str) -> str:
        with self._lock:
            row = self._connection.execute(
                "SELECT value FROM metadata WHERE key = ?", (key,)
            ).fetchone()
        return row["value"] if row else default

    def enqueue_outbound(self, message_id: str, body: Mapping[str, Any]) -> None:
        body_json = json.dumps(
            body, ensure_ascii=False, sort_keys=True, separators=(",", ":")
        )
        with self._transaction():
            self._connection.execute(
                """
                INSERT OR IGNORE INTO outbound_messages(message_id, body_json, created_at)
                VALUES (?, ?, ?)
                """,
                (message_id, body_json, _utc_now()),
            )

    def pending_outbound(
        self, *, limit: int | None = None, retry_after_seconds: int | None = None
    ) -> list[dict[str, Any]]:
        query = "SELECT body_json FROM outbound_messages WHERE sent_at IS NULL"
        parameters: list[Any] = []
        if retry_after_seconds is not None:
            cutoff = (
                (datetime.now(UTC) - timedelta(seconds=retry_after_seconds))
                .isoformat()
                .replace("+00:00", "Z")
            )
            query += " AND (last_attempt_at IS NULL OR last_attempt_at <= ?)"
            parameters.append(cutoff)
        query += (
            " ORDER BY (last_attempt_at IS NOT NULL), "
            "COALESCE(last_attempt_at, created_at), created_at"
        )
        if limit is not None:
            query += " LIMIT ?"
            parameters.append(limit)
        with self._lock:
            rows = self._connection.execute(query, parameters).fetchall()
        return [json.loads(row["body_json"]) for row in rows]

    def mark_outbound_attempted(self, message_id: str) -> None:
        with self._transaction():
            self._connection.execute(
                "UPDATE outbound_messages SET last_attempt_at = ? "
                "WHERE message_id = ? AND sent_at IS NULL",
                (_utc_now(), message_id),
            )

    def mark_outbound_sent(self, message_id: str) -> None:
        with self._transaction():
            self._connection.execute(
                "UPDATE outbound_messages SET sent_at = ? WHERE message_id = ?",
                (_utc_now(), message_id),
            )

    def acknowledge_outbound_result(self, message_id: str, command_id: int) -> bool:
        """Retire a result only when Core confirms the matching command."""
        with self._transaction():
            row = self._connection.execute(
                "SELECT body_json FROM outbound_messages WHERE message_id = ? AND sent_at IS NULL",
                (message_id,),
            ).fetchone()
            if row is None:
                return False
            body = json.loads(row["body_json"])
            if (
                body.get("type") != "command_result"
                or body.get("payload", {}).get("command_id") != command_id
            ):
                return False
            self._connection.execute(
                "DELETE FROM outbound_messages WHERE message_id = ?", (message_id,)
            )
            # Subscription commands are additionally fenced by the durable
            # per-token version in subscription_replicas.  Once Core has
            # acknowledged their result, retaining their full body forever
            # provides no replay protection but makes an edge node grow without
            # bound whenever a subscription is refreshed.
            self._connection.execute(
                """DELETE FROM commands
                WHERE command_id = ?
                  AND command_type IN ('subscription.upsert', 'subscription.delete')
                  AND status IN ('succeeded', 'failed', 'expired')""",
                (str(command_id),),
            )
            return True

    def compact_retired_subscription_history(
        self, *, retention: timedelta
    ) -> dict[str, int]:
        """Remove confirmed history and reclaim SQLite space while offline.

        Call this only when every process holding the journal is stopped. The
        live subscription replica and all user-generation fences are retained.
        """
        cutoff = (datetime.now(UTC) - retention).isoformat().replace("+00:00", "Z")
        with self._transaction():
            pending_command_ids: set[str] = set()
            for row in self._connection.execute(
                "SELECT body_json FROM outbound_messages WHERE sent_at IS NULL"
            ).fetchall():
                try:
                    body = json.loads(row["body_json"])
                    command_id = body.get("payload", {}).get("command_id")
                    if body.get("type") == "command_result" and isinstance(
                        command_id, int
                    ):
                        pending_command_ids.add(str(command_id))
                except (TypeError, json.JSONDecodeError):
                    continue

            retired_messages = self._connection.execute(
                "DELETE FROM outbound_messages WHERE sent_at IS NOT NULL AND sent_at < ?",
                (cutoff,),
            ).rowcount
            rows = self._connection.execute(
                """SELECT command_id FROM commands
                WHERE command_type IN ('subscription.upsert', 'subscription.delete')
                  AND status IN ('succeeded', 'failed', 'expired')
                  AND updated_at < ?""",
                (cutoff,),
            ).fetchall()
            retired_commands = [
                row["command_id"]
                for row in rows
                if row["command_id"] not in pending_command_ids
            ]
            self._connection.executemany(
                "DELETE FROM commands WHERE command_id = ?",
                [(command_id,) for command_id in retired_commands],
            )

        self._connection.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        self._connection.execute("VACUUM")
        return {
            "outbound_messages": retired_messages,
            "subscription_commands": len(retired_commands),
        }

    def _update_status(self, command_id: str, status: Literal["running"]) -> None:
        with self._transaction():
            cursor = self._connection.execute(
                "UPDATE commands SET status = ?, updated_at = ? WHERE command_id = ?",
                (status, _utc_now(), command_id),
            )
            if cursor.rowcount != 1:
                raise JournalError(f"unknown command_id: {command_id}")

    def _transaction(self):
        return _Transaction(self._connection, self._lock)


class _Transaction:
    def __init__(self, connection: sqlite3.Connection, lock: threading.RLock) -> None:
        self.connection = connection
        self.lock = lock

    def __enter__(self):
        self.lock.acquire()
        self.connection.execute("BEGIN IMMEDIATE")
        return self

    def __exit__(self, exc_type, exc, traceback):
        try:
            self.connection.execute("ROLLBACK" if exc_type else "COMMIT")
        finally:
            self.lock.release()
        return False


def _required_string(payload: Mapping[str, Any], key: str) -> str:
    value = payload.get(key)
    if not isinstance(value, str) or not value:
        raise JournalError(f"{key} must be a non-empty string")
    return value


def _command_id(payload: Mapping[str, Any]) -> str:
    value = payload.get("command_id")
    if not isinstance(value, int) or isinstance(value, bool) or value < 1:
        raise JournalError("command_id must be a positive integer")
    return str(value)


def _user_identity(payload: Mapping[str, Any]) -> tuple[str, int]:
    if payload.get("command_type") == "node.probe":
        return "node-probe", 1
    user = (
        payload.get("user") if payload.get("command_type") == "user.upsert" else payload
    )
    if not isinstance(user, Mapping):
        raise JournalError("user command must contain a user object")
    raw_user_id = user.get("user_id")
    if (
        not isinstance(raw_user_id, int)
        or isinstance(raw_user_id, bool)
        or raw_user_id < 1
    ):
        raise JournalError("user_id must be a positive integer")
    generation = user.get("user_generation")
    if (
        isinstance(generation, bool)
        or not isinstance(generation, int)
        or generation < 1
    ):
        raise JournalError("user_generation must be a positive integer")
    return str(raw_user_id), generation


def _utc_now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _subscription_digest(content: str, headers: Mapping[str, str]) -> str:
    canonical = json.dumps(
        {
            "content": content,
            "headers": {key.lower(): value for key, value in headers.items()},
        },
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return "sha256:" + hashlib.sha256(canonical.encode()).hexdigest()
