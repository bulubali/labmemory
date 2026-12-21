"""Meko backend for LabMemory, implemented against the verified local Meko.

Verified against meko 1.20261215.0 on 2026-12-21 (see
docs/meko-integration-plan.md for the measured facts):

- MCP endpoint ``http://127.0.0.1:7777/mcp`` (Streamable HTTP, Bearer
  token); REST at ``/api/v1`` on the same port.
- ``memory_add`` takes ``text`` plus a ``metadata`` JSON object and
  returns a UUID. LabMemory ids (``DEAD-01`` ...) live in metadata
  (``labmemory_id``) and in a text header; the full record is also
  serialised as a ``LabMemory-Record-JSON`` line so every field
  round-trips through plain text (REST list responses carry text only).
- ``memory_search`` returns ``score`` (0-1) and ``raw_similarity_score``;
  metadata ``filters`` work locally (``contains`` matches list values).
- ``memory_update`` is writer-only: a different ``agent_id`` gets
  ``{"error": "not_found"}``. Supersession therefore never edits in
  place — it adds the new version with ``supersedes`` metadata and the
  adapter computes status from the chain (a record is superseded when
  its stored status says so or a successor points at it).
- ``memory_get_all`` returns only the 20 newest memories locally (page
  arguments are ignored), so enumeration uses REST
  ``GET /memories?datapack_id=...&page=&page_size=`` (page_size <= 100),
  which paginates the full datapack.

Beyond the MemoryStore surface, the adapter exposes the Meko context
parts LabMemory's demo uses: knowledge-base upload/search, artifacts,
learnings (list / promote / keep), decision-trace logging via
conversation turns with plan+reasoning, and datapack metrics.

The Bearer token is resolved at runtime (explicit argument, then
``MEKO_TOKEN``/``MEKO_API_KEY``, then the Antigravity MCP config) and is
never logged or written to disk by this module.

Cloud backend (``backend="cloud"``, measured 2026-12-21 against Meko
Cloud MCP 3.2.4 via the local surrogate relay on 127.0.0.1:18788):

- MCP only, no REST: enumeration uses ``memory_get_all`` pagination
  (page/page_size honoured, ``total_pages`` returned; listing rows
  carry text in ``data`` without metadata, so records parse from the
  ``LabMemory-Record-JSON`` text marker). Responses arrive as
  ``text/event-stream``; the transport parses SSE.
- ``memory_search`` rejects the ``filters`` argument (validation
  error), so cloud search relies on client-side kind/status filtering.
  Hits still carry ``score`` and ``raw_similarity_score``.
- ``memory_update`` is NOT writer-isolated on cloud: a second
  ``agent_id`` under the same account replaced another agent's memory
  text and the change persisted (verified by read-back). LabMemory
  still never edits in place; supersession adds a new version.
- Promote moves a memory out of memory search entirely
  (``memory_get_by_id`` then returns ``not_found``) and into knowledge
  search, mirroring local behaviour. Cloud has no keep-as-memory, so
  canonical records are protected by the never-promote rule alone;
  platform self-learning could in principle promote a learning later,
  which the demo's end-to-end chain checks would surface.
- Knowledge upload is two-step: ``knowledgebase_upload_document``
  returns a presigned S3 POST (url + fields); the file is POSTed to
  S3, then ``knowledgebase_document_status`` reports ``COMPLETED``.
  Presigned fields are credentials for one object and are never
  logged.
- Traces: conversation messages become visible after a few seconds
  (async ingestion); ``context_search`` calls populate
  ``selflearning_query_log`` rows (query text, band, best score);
  ``track_token_usage`` records token observations. There is no
  ``datapack_metrics`` or call-log REST on cloud; metrics come from
  ``datapack_describe`` + ``selflearning_status``.
- ``datapack_describe`` exposes ``datapack_ysql_connection_string``
  (empty on the shared cloud backend; status ``active``). Meko Cloud
  runs on YugabyteDB (Postgres-compatible) per vendor docs, but no
  SQL surface is exposed to clients, so LabMemory claims storage via
  Meko's memory/knowledge/artifact APIs, not direct Postgres use.
"""

from __future__ import annotations

import base64
import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from pathlib import Path

from .models import MemoryRecord
from .store import SearchResult, tokenize

_MARKER = "LabMemory-Record-JSON: "
_NAMESPACE = "labmemory"


class MekoError(RuntimeError):
    """A Meko call failed; carries the server's error code and detail."""

    def __init__(self, code: str, detail: str = "") -> None:
        self.code = code
        self.detail = detail
        super().__init__(f"Meko error {code}: {detail}" if detail else f"Meko error {code}")


def _find_authorization(obj: object) -> str | None:
    if isinstance(obj, dict):
        for key, value in obj.items():
            if key.lower() == "authorization" and isinstance(value, str):
                return value
            found = _find_authorization(value)
            if found:
                return found
    elif isinstance(obj, list):
        for value in obj:
            found = _find_authorization(value)
            if found:
                return found
    return None


def _resolve_token(explicit: str | None) -> str:
    if explicit:
        return explicit if explicit.lower().startswith("bearer ") else f"Bearer {explicit}"
    for env_name in ("MEKO_TOKEN", "MEKO_API_KEY"):
        value = os.environ.get(env_name)
        if value:
            return value if value.lower().startswith("bearer ") else f"Bearer {value}"
    config_path = Path(
        os.environ.get(
            "MEKO_MCP_CONFIG", str(Path.home() / ".gemini" / "config" / "mcp_config.json")
        )
    )
    if config_path.exists():
        found = _find_authorization(json.loads(config_path.read_text(encoding="utf-8")))
        if found:
            return found
    raise MekoError(
        "token_missing",
        "no Meko token via argument, MEKO_TOKEN/MEKO_API_KEY, or MCP config",
    )


def _record_text(record: MemoryRecord) -> str:
    payload = json.dumps(record.to_dict(), ensure_ascii=False, separators=(",", ":"))
    return (
        f"[LabMemory {record.id}] {record.title}\n"
        f"Kind: {record.kind} | Version: {record.version} | "
        f"Status at write: {record.status} | Tags: {', '.join(record.tags) or '-'} | "
        f"Created by: {record.created_by or '-'} | "
        f"References: {', '.join(record.references) or '-'}\n\n"
        f"{record.body}\n\n{_MARKER}{payload}"
    )


def _record_metadata(record: MemoryRecord) -> dict:
    return {
        "labmemory_namespace": _NAMESPACE,
        "labmemory_id": record.id,
        "labmemory_kind": record.kind,
        "labmemory_version": record.version,
        "labmemory_status_at_write": record.status,
        "labmemory_supersedes": record.supersedes or "",
        "labmemory_tags": list(record.tags),
        "labmemory_references": list(record.references),
        "labmemory_created_by": record.created_by,
        "labmemory_title": record.title,
        "labmemory_canonical": True,
    }


def _parse_record(text: str, metadata: dict | None = None) -> MemoryRecord | None:
    """Parse a LabMemory record out of a Meko memory text/metadata pair."""
    if _MARKER in text:
        payload = text.rsplit(_MARKER, 1)[1].strip().splitlines()[0]
        try:
            return MemoryRecord.from_dict(json.loads(payload))
        except (ValueError, KeyError, TypeError):
            pass
    meta = metadata or {}
    if meta.get("labmemory_namespace") != _NAMESPACE or not meta.get("labmemory_id"):
        return None
    body = text.split("\n\n", 1)[1] if "\n\n" in text else text
    return MemoryRecord(
        id=meta["labmemory_id"],
        kind=meta.get("labmemory_kind", "fact"),
        title=meta.get("labmemory_title", ""),
        body=body,
        version=int(meta.get("labmemory_version", 1)),
        supersedes=meta.get("labmemory_supersedes") or None,
        status=meta.get("labmemory_status_at_write", "active"),
        tags=list(meta.get("labmemory_tags", [])),
        created_by=meta.get("labmemory_created_by", ""),
        references=list(meta.get("labmemory_references", [])),
    )


class MekoStore:
    """MemoryStore backed by a local Meko datapack.

    Args:
        datapack: Datapack name or UUID. Created when missing (unless
            ``create=False``).
        endpoint: MCP endpoint URL.
        token: Bearer token; resolved from the environment/config when
            omitted. Never persisted.
        agent_id: Meko agent identity for this store's writes.
        create: Create the datapack when it does not exist.
    """

    # Guard thresholds on Meko's raw cosine similarity (raw_similarity_score),
    # which is stable across datapacks; the reranked score drifts with the
    # candidate set. Calibrated against GreenLog dead ends: true repeats
    # raw 0.454-0.653, weak overlaps 0.302-0.479, compliant/unrelated
    # approaches <= 0.338 (see docs/meko-integration-plan.md).
    guard_block_threshold = 0.43
    guard_warn_threshold = 0.28

    def __init__(
        self,
        datapack: str = "labmemory-smoke",
        *,
        endpoint: str | None = None,
        token: str | None = None,
        agent_id: str = "labmemory:greenlog",
        create: bool = True,
        backend: str = "local",
    ) -> None:
        if backend not in ("local", "cloud"):
            raise ValueError(f"unknown Meko backend: {backend!r}")
        self.backend = backend
        if backend == "cloud":
            # Meko Cloud is reached through the local surrogate relay,
            # which injects the real credential; the adapter sends a
            # dummy header that the relay drops.
            self.endpoint = endpoint or os.environ.get(
                "MEKO_CLOUD_MCP_URL", "http://127.0.0.1:18788/mcp"
            )
            self.rest_base = None
            self._auth = "Bearer relay"
        else:
            self.endpoint = endpoint or os.environ.get(
                "MEKO_MCP_URL", "http://127.0.0.1:7777/mcp"
            )
            self.rest_base = os.environ.get("MEKO_REST_URL") or (
                self.endpoint.rsplit("/mcp", 1)[0] + "/api/v1"
            )
            self._auth = _resolve_token(token)
        self.agent_id = agent_id
        self._session_id: str | None = None
        self._rpc_id = 0
        self._uuid_by_record_id: dict[str, str] = {}
        self.keep_failures: list[str] = []
        self._initialize()
        bootstrap = self._conversation_create(
            agent_id="labmemory:bootstrap",
            session_id=f"labmemory-boot-{uuid.uuid4().hex[:12]}",
            datapack_id=None,
        )
        self.datapack_id = self._resolve_datapack(datapack, bootstrap, create=create)
        self.datapack = datapack
        self.conversation_id = self._conversation_create(
            agent_id=agent_id,
            session_id=f"labmemory-{uuid.uuid4().hex[:12]}",
            datapack_id=self.datapack_id,
        )

    # -- transport ---------------------------------------------------------

    def _initialize(self) -> None:
        self._rpc(
            "initialize",
            {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "labmemory", "version": "1.0"},
            },
        )
        try:
            self._rpc("notifications/initialized", {}, notification=True)
        except MekoError:
            pass

    def _rpc(
        self, method: str, params: dict, *, notification: bool = False, _attempt: int = 0
    ) -> dict:
        self._rpc_id += 1
        body: dict = {"jsonrpc": "2.0", "method": method, "params": params}
        if not notification:
            body["id"] = self._rpc_id
        headers = {
            "Authorization": self._auth,
            "Content-Type": "application/json",
            "Accept": "application/json, text/event-stream",
        }
        if self._session_id:
            headers["Mcp-Session-Id"] = self._session_id
        request = urllib.request.Request(
            self.endpoint, data=json.dumps(body).encode("utf-8"), headers=headers
        )
        try:
            with urllib.request.urlopen(request, timeout=120) as response:
                self._session_id = (
                    response.headers.get("Mcp-Session-Id") or self._session_id
                )
                if notification:
                    response.read()
                    return {}
                content_type = response.headers.get_content_type()
                if content_type == "text/event-stream":
                    return self._read_sse_result(response, self._rpc_id)
                raw = response.read()
        except urllib.error.HTTPError as exc:
            if exc.code in (429, 502, 503) and _attempt < 2:
                # Transient gateway/rate-limit responses from the
                # hosted endpoint: bounded retry with backoff.
                time.sleep(2 * (_attempt + 1))
                return self._rpc(
                    method, params, notification=notification, _attempt=_attempt + 1
                )
            raise MekoError(f"http_{exc.code}", exc.read()[:300].decode("utf-8", "replace"))
        except urllib.error.URLError as exc:
            raise MekoError("unreachable", str(exc.reason))
        if not raw:
            return {}
        payload = json.loads(raw)
        if "error" in payload and payload["error"]:
            error = payload["error"]
            raise MekoError(str(error.get("code", "rpc_error")), str(error.get("message", "")))
        return payload.get("result", {})

    @staticmethod
    def _read_sse_result(response, request_id: int) -> dict:
        """Read a Streamable HTTP event stream until the matching result."""
        data_lines: list[bytes] = []
        while True:
            line = response.readline()
            if not line:
                raise MekoError("sse_eof", "event stream ended before the result")
            line = line.rstrip(b"\r\n")
            if line.startswith(b"data:"):
                data_lines.append(line[5:].lstrip(b" "))
            elif not line and data_lines:
                payload = json.loads(b"\n".join(data_lines))
                data_lines = []
                if payload.get("id") != request_id:
                    continue
                if payload.get("error"):
                    error = payload["error"]
                    raise MekoError(
                        str(error.get("code", "rpc_error")),
                        str(error.get("message", "")),
                    )
                return payload.get("result", {})

    def _tool(self, name: str, arguments: dict) -> object:
        result = self._rpc("tools/call", {"name": name, "arguments": arguments})
        content = result.get("content") or []
        text = ""
        for item in content:
            if isinstance(item, dict) and item.get("type") == "text":
                text = item.get("text", "")
                break
        if result.get("isError"):
            # Cloud validation failures arrive as isError with plain text.
            raise MekoError("tool_error", text[:300])
        if not text:
            return result
        try:
            parsed = json.loads(text)
        except ValueError:
            return text
        if isinstance(parsed, dict) and parsed.get("error"):
            raise MekoError(str(parsed["error"]), str(parsed.get("detail", "")))
        return parsed

    def _rest(self, method: str, path: str, body: dict | None = None) -> object:
        if self.rest_base is None:
            raise MekoError(
                "not_supported_on_cloud",
                f"REST {method} {path} has no Meko Cloud equivalent",
            )
        headers = {
            "Authorization": self._auth,
            "Accept": "application/json",
            "User-Agent": "labmemory/1.0",
        }
        data = None
        if body is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(body).encode("utf-8")
        request = urllib.request.Request(
            self.rest_base + path, data=data, headers=headers, method=method
        )
        try:
            with urllib.request.urlopen(request, timeout=60) as response:
                payload = json.loads(response.read() or b"{}")
        except urllib.error.HTTPError as exc:
            raw = exc.read()
            try:
                error = json.loads(raw).get("error", {})
                raise MekoError(
                    str(error.get("code", f"http_{exc.code}")),
                    str(error.get("message", "")),
                )
            except ValueError:
                raise MekoError(f"http_{exc.code}", raw[:300].decode("utf-8", "replace"))
        except urllib.error.URLError as exc:
            raise MekoError("unreachable", str(exc.reason))
        if isinstance(payload, dict) and payload.get("error"):
            error = payload["error"]
            raise MekoError(str(error.get("code", "rest_error")), str(error.get("message", "")))
        return payload.get("data") if isinstance(payload, dict) else payload

    # -- datapack / conversation bootstrap --------------------------------

    def _conversation_create(
        self, *, agent_id: str, session_id: str, datapack_id: str | None
    ) -> str:
        args: dict = {
            "agent_id": agent_id,
            "session_id": session_id,
            "title": "LabMemory",
        }
        if datapack_id:
            args["datapack_id"] = datapack_id
        result = self._tool("conversation_create", args)
        conversation_id = result.get("id") if isinstance(result, dict) else None
        if not conversation_id:
            raise MekoError("conversation_create_failed", str(result)[:300])
        return conversation_id

    def _resolve_datapack(
        self, datapack: str, bootstrap_conversation: str, *, create: bool
    ) -> str:
        try:
            uuid.UUID(datapack)
            return datapack
        except ValueError:
            pass
        listed = self._tool(
            "datapack_list",
            {"conversation_id": bootstrap_conversation, "query": datapack, "limit": 100},
        )
        items = listed if isinstance(listed, list) else []
        for item in items:
            if item.get("datapack_name") == datapack or item.get("name") == datapack:
                return item.get("datapack_id") or item.get("id")
        if not create:
            raise MekoError("datapack_not_found", datapack)
        created = self._tool(
            "datapack_create",
            {"conversation_id": bootstrap_conversation, "name": datapack},
        )
        datapack_id = created.get("datapack_id") or created.get("id")
        if not datapack_id:
            raise MekoError("datapack_create_failed", str(created)[:300])
        return datapack_id

    def delete_datapack(self) -> object:
        """Delete this store's datapack (test cleanup; irreversible)."""
        return self._tool(
            "datapack_delete",
            {"conversation_id": self.conversation_id, "datapack_id": self.datapack_id},
        )

    # -- record plumbing ----------------------------------------------------

    def _apply_statuses(self, records: list[MemoryRecord]) -> list[MemoryRecord]:
        successor_targets = {r.supersedes for r in records if r.supersedes}
        for record in records:
            if record.id in successor_targets:
                record.status = "superseded"
        return records

    def _all_records(self) -> list[MemoryRecord]:
        """Every LabMemory record in the datapack, insertion order.

        Locally enumerates via REST pagination (the local MCP
        ``memory_get_all`` returns only the 20 newest). On cloud,
        ``memory_get_all`` paginates properly (page/page_size with
        ``total_pages``); listing rows carry text in ``data`` without
        metadata, so records parse from the text marker.
        Non-LabMemory memories are skipped.
        """
        collected: list[tuple[str, int, MemoryRecord]] = []
        sequence = 0
        page = 1
        while True:
            if self.backend == "cloud":
                data = self._tool(
                    "memory_get_all",
                    {
                        "conversation_id": self.conversation_id,
                        "datapack_id": self.datapack_id,
                        "agent_id": self.agent_id,
                        "page": page,
                        "page_size": 100,
                    },
                )
            else:
                data = self._rest(
                    "GET",
                    f"/memories?datapack_id={self.datapack_id}&scope=memories"
                    f"&page={page}&page_size=100",
                )
            memories = data.get("memories", []) if isinstance(data, dict) else []
            for memory in memories:
                record = _parse_record(memory.get("data", ""))
                if record is None:
                    continue
                self._uuid_by_record_id[record.id] = memory["id"]
                collected.append((memory.get("created_at", ""), sequence, record))
                sequence += 1
            total_pages = data.get("total_pages", 1) if isinstance(data, dict) else 1
            if page >= total_pages:
                break
            page += 1
        # Listings return newest first; insertion order is created_at
        # ascending, with later pages holding older rows (sequence
        # breaks ties).
        collected.sort(key=lambda item: (item[0], -item[1]))
        records = [record for _, _, record in collected]
        return self._apply_statuses(records)

    def _records_by_id(self) -> dict[str, MemoryRecord]:
        return {r.id: r for r in self._all_records()}

    # -- MemoryStore surface -------------------------------------------------

    def add(self, record: MemoryRecord) -> MemoryRecord:
        if self.get(record.id) is not None:
            raise ValueError(f"duplicate record id: {record.id}")
        result = self._tool(
            "memory_add",
            {
                "text": _record_text(record),
                "metadata": json.dumps(_record_metadata(record)),
                "conversation_id": self.conversation_id,
                "datapack_id": self.datapack_id,
                "agent_id": self.agent_id,
            },
        )
        results = result.get("results", []) if isinstance(result, dict) else []
        if not results or not results[0].get("id"):
            raise MekoError("memory_add_failed", str(result)[:300])
        self._uuid_by_record_id[record.id] = results[0]["id"]
        # Canonical records are kept immediately: kept memories leave the
        # learnings queue and become promote-proof, so a later promotion
        # can never move a version-chain record out of memory search.
        try:
            self.keep_memories([results[0]["id"]])
        except MekoError as exc:
            self.keep_failures.append(f"{record.id}: {exc.code}")
        stored = self.get(record.id)
        if stored is not None:
            record.status = stored.status
        return record

    def get(self, record_id: str) -> MemoryRecord | None:
        records = self._records_by_id()
        record = records.get(record_id)
        if record is None:
            # Recovery path: a foreign in-place edit (possible on
            # cloud, where memory_update is not writer-isolated) can
            # strip the text marker and hide the record from
            # enumeration. If its UUID is known from an earlier
            # enumeration/search, fetch it directly and rebuild from
            # metadata.
            memory_uuid = self._uuid_by_record_id.get(record_id)
            if memory_uuid:
                raw = self._tool(
                    "memory_get_by_id",
                    {
                        "memory_id": memory_uuid,
                        "conversation_id": self.conversation_id,
                        "datapack_id": self.datapack_id,
                        "agent_id": self.agent_id,
                    },
                )
                if isinstance(raw, dict):
                    parsed = _parse_record(raw.get("memory", ""), raw.get("metadata"))
                    if parsed is not None:
                        return parsed
            return None
        memory_uuid = self._uuid_by_record_id.get(record_id)
        if memory_uuid:
            raw = self._tool(
                "memory_get_by_id",
                {
                    "memory_id": memory_uuid,
                    "conversation_id": self.conversation_id,
                    "datapack_id": self.datapack_id,
                    "agent_id": self.agent_id,
                },
            )
            if isinstance(raw, dict):
                parsed = _parse_record(raw.get("memory", ""), raw.get("metadata"))
                if parsed is not None:
                    parsed.status = record.status
                    return parsed
        return record

    def search(
        self,
        query: str,
        *,
        tags: list[str] | None = None,
        kind: str | None = None,
        limit: int = 10,
        include_superseded: bool = False,
    ) -> list[SearchResult]:
        if limit <= 0:
            return []
        wanted_tags = {t.lower() for t in (tags or [])}
        if not tokenize(query):
            if not wanted_tags:
                return []
            results = []
            for record in self._all_records():
                if kind is not None and record.kind != kind:
                    continue
                if not include_superseded and not record.is_active:
                    continue
                if wanted_tags & {t.lower() for t in record.tags}:
                    results.append(SearchResult(record=record, score=1.0))
            results.sort(key=lambda r: r.record.id)
            return results[:limit]

        filters: dict = {"labmemory_namespace": _NAMESPACE}
        if kind is not None:
            filters["labmemory_kind"] = kind
        args = {
            "query": query,
            "conversation_id": self.conversation_id,
            "datapack_id": self.datapack_id,
            "agent_id": self.agent_id,
            "limit": max(50, limit * 10),
        }
        if self.backend == "local":
            # Cloud memory_search rejects unknown arguments; namespace
            # and kind filtering happen client-side there.
            args["filters"] = json.dumps(filters)
        try:
            raw = self._tool("memory_search", args)
        except MekoError as exc:
            if exc.code != "filters_not_supported":
                raise
            args.pop("filters", None)
            raw = self._tool("memory_search", args)
        hits = raw.get("results", []) if isinstance(raw, dict) else []
        statuses = {r.id: r.status for r in self._all_records()}
        results: list[SearchResult] = []
        for hit in hits:
            record = _parse_record(hit.get("memory", ""), hit.get("metadata"))
            if record is None:
                continue
            self._uuid_by_record_id[record.id] = hit["id"]
            record.status = statuses.get(record.id, record.status)
            if kind is not None and record.kind != kind:
                continue
            if not include_superseded and not record.is_active:
                continue
            score = float(hit.get("score", 0.0))
            if wanted_tags:
                matched = len(wanted_tags & {t.lower() for t in record.tags})
                score = min(1.0, score + 0.05 * matched)
            if score > 0:
                raw_score = hit.get("raw_similarity_score")
                results.append(
                    SearchResult(
                        record=record,
                        score=score,
                        raw_score=float(raw_score) if raw_score is not None else None,
                    )
                )
        results.sort(key=lambda r: (-r.score, r.record.id))
        return results[:limit]

    def supersede(self, old_id: str, new_record: MemoryRecord) -> MemoryRecord:
        records = self._records_by_id()
        old = records.get(old_id)
        if old is None:
            raise KeyError(f"cannot supersede unknown record: {old_id}")
        if not old.is_active:
            raise ValueError(f"record {old_id} is already superseded")
        if new_record.id in records:
            raise ValueError(f"duplicate record id: {new_record.id}")
        new_record.supersedes = old_id
        new_record.version = old.version + 1
        new_record.status = "active"
        return self.add(new_record)

    def list_all(self, *, include_superseded: bool = True) -> list[MemoryRecord]:
        records = self._all_records()
        if not include_superseded:
            records = [r for r in records if r.is_active]
        return records

    def __len__(self) -> int:
        return len(self._all_records())

    def current_version(self, record_id: str) -> MemoryRecord | None:
        records = self._records_by_id()
        record = records.get(record_id)
        if record is None:
            return None
        while True:
            successor = next(
                (r for r in records.values() if r.supersedes == record.id), None
            )
            if successor is None:
                return record
            record = successor

    def version_chain(self, record_id: str) -> list[MemoryRecord]:
        records = self._records_by_id()
        current = self.current_version(record_id)
        if current is None:
            return []
        chain = [current]
        cursor = current
        while cursor.supersedes is not None:
            previous = records.get(cursor.supersedes)
            if previous is None:
                break
            chain.append(previous)
            cursor = previous
        chain.reverse()
        return chain

    # -- diagnostics ---------------------------------------------------------

    def uuid_for(self, record_id: str) -> str | None:
        if record_id not in self._uuid_by_record_id:
            self._all_records()
            return self._uuid_by_record_id.get(record_id)
        # A cached UUID can go stale when the datapack is wiped and
        # reseeded by another store instance (cloud test rotation).
        # Verify it still resolves; refresh once if not.
        cached = self._uuid_by_record_id[record_id]
        try:
            self._tool(
                "memory_get_by_id",
                {
                    "memory_id": cached,
                    "conversation_id": self.conversation_id,
                    "datapack_id": self.datapack_id,
                    "agent_id": self.agent_id,
                },
            )
        except MekoError as exc:
            if exc.code != "not_found":
                raise
            self._uuid_by_record_id.pop(record_id, None)
            self._all_records()
        return self._uuid_by_record_id.get(record_id)

    def metadata_for(self, record_id: str) -> dict | None:
        memory_uuid = self.uuid_for(record_id)
        if not memory_uuid:
            return None
        raw = self._tool(
            "memory_get_by_id",
            {
                "memory_id": memory_uuid,
                "conversation_id": self.conversation_id,
                "datapack_id": self.datapack_id,
                "agent_id": self.agent_id,
            },
        )
        return raw.get("metadata") if isinstance(raw, dict) else None

    # -- Meko context parts beyond the store surface -------------------------

    def describe(self) -> object:
        return self._tool(
            "datapack_describe",
            {"conversation_id": self.conversation_id, "datapack_id": self.datapack_id},
        )

    def metrics(self, days: int = 0) -> object:
        if self.backend == "cloud":
            # No datapack_metrics on cloud; describe + self-learning
            # status carry the equivalent counters.
            return {
                "describe": self.describe(),
                "selflearning": self._tool(
                    "selflearning_status",
                    {
                        "conversation_id": self.conversation_id,
                        "datapack_id": self.datapack_id,
                    },
                ),
            }
        return self._tool(
            "datapack_metrics",
            {
                "conversation_id": self.conversation_id,
                "datapack_id": self.datapack_id,
                "days": days,
            },
        )

    def context_search(self, query: str, *, limit: int = 10) -> object:
        """Search memory + knowledge + conversations in one Meko call."""
        return self._tool(
            "context_search",
            {
                "query": query,
                "conversation_id": self.conversation_id,
                "datapack_id": self.datapack_id,
                "agent_id": self.agent_id,
                "limit": limit,
            },
        )

    def upload_knowledge_file(self, path: str | Path, *, timeout_s: float = 180.0) -> dict:
        """Upload a local file to the datapack knowledge base and wait for indexing."""
        file_path = Path(path).expanduser().resolve()
        if self.backend == "cloud":
            return self._upload_knowledge_cloud(file_path, timeout_s=timeout_s)
        result = self._tool(
            "knowledgebase_upload_file",
            {
                "path": str(file_path),
                "conversation_id": self.conversation_id,
                "datapack_id": self.datapack_id,
                "agent_id": self.agent_id,
            },
        )
        info = result if isinstance(result, dict) else {"result": result}
        document_key = (
            info.get("document_key") or info.get("key") or info.get("document_id")
        )
        if document_key:
            deadline = time.time() + timeout_s
            while time.time() < deadline:
                status = self._tool(
                    "knowledgebase_document_status",
                    {
                        "document_key": document_key,
                        "conversation_id": self.conversation_id,
                        "datapack_id": self.datapack_id,
                        "agent_id": self.agent_id,
                    },
                )
                state = status.get("state") if isinstance(status, dict) else None
                if state in ("completed", "failed", "abandoned", "oversized"):
                    info["status"] = status
                    break
                time.sleep(2.0)
        return info

    def _upload_knowledge_cloud(self, file_path: Path, *, timeout_s: float) -> dict:
        """Cloud upload: presigned S3 POST, then poll document status.

        The presigned fields are single-object credentials: they are
        used for the POST and never logged or returned.
        """
        import hashlib
        import mimetypes

        data = file_path.read_bytes()
        result = self._tool(
            "knowledgebase_upload_document",
            {
                "filename": file_path.name,
                "size": len(data),
                "content_hash": hashlib.sha256(data).hexdigest(),
                "content_head_base64": base64.b64encode(data[:3072]).decode("ascii"),
                "conversation_id": self.conversation_id,
                "datapack_id": self.datapack_id,
                "agent_id": self.agent_id,
            },
        )
        info = result if isinstance(result, dict) else {"result": result}
        document_key = info.get("key") or info.get("document_key")
        fields = info.get("fields") or {}
        url = info.get("url")
        if not document_key:
            document_key = fields.get("key")
        # Strip single-object credentials from anything returned/logged.
        info = {k: v for k, v in info.items() if k not in ("fields", "url")}
        if not info.get("already_uploaded"):
            if not url or not fields:
                raise MekoError("kb_upload_no_presign", str(info)[:300])
            boundary = "----labmemory" + uuid.uuid4().hex
            parts = []
            for name, value in fields.items():
                parts.append(
                    f"--{boundary}\r\nContent-Disposition: form-data; "
                    f"name=\"{name}\"\r\n\r\n{value}\r\n".encode("utf-8")
                )
            content_type = (
                mimetypes.guess_type(file_path.name)[0] or "application/octet-stream"
            )
            parts.append(
                f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; "
                f"filename=\"{file_path.name}\"\r\nContent-Type: {content_type}\r\n\r\n".encode("utf-8")
                + data
                + f"\r\n--{boundary}--\r\n".encode("utf-8")
            )
            request = urllib.request.Request(
                url,
                data=b"".join(parts),
                method="POST",
                headers={"Content-Type": f"multipart/form-data; boundary={boundary}"},
            )
            try:
                with urllib.request.urlopen(request, timeout=120) as response:
                    if response.status not in (200, 201, 204):
                        raise MekoError(f"kb_upload_http_{response.status}", "S3 POST")
            except urllib.error.HTTPError as exc:
                raise MekoError(f"kb_upload_http_{exc.code}", "S3 POST")
            except urllib.error.URLError as exc:
                raise MekoError("kb_upload_unreachable", str(exc.reason))
        if document_key:
            deadline = time.time() + timeout_s
            while time.time() < deadline:
                status = self._tool(
                    "knowledgebase_document_status",
                    {
                        "document_key": document_key,
                        "conversation_id": self.conversation_id,
                        "datapack_id": self.datapack_id,
                        "agent_id": self.agent_id,
                    },
                )
                state = ""
                if isinstance(status, dict):
                    state = str(
                        status.get("document_status") or status.get("state") or ""
                    ).lower()
                if state in ("completed", "failed", "abandoned", "oversized"):
                    info["status"] = {"state": state, "raw": status}
                    break
                time.sleep(3.0)
        return info

    def search_knowledge(self, query: str, *, limit: int = 10) -> object:
        return self._tool(
            "knowledgebase_search",
            {
                "query": query,
                "conversation_id": self.conversation_id,
                "datapack_id": self.datapack_id,
                "agent_id": self.agent_id,
                "limit": limit,
            },
        )

    def put_artifact(
        self, filename: str, data: bytes, content_type: str = "text/markdown"
    ) -> dict:
        result = self._tool(
            "artifact_put",
            {
                "filename": filename,
                "content_base64": base64.b64encode(data).decode("ascii"),
                "content_type": content_type,
                "conversation_id": self.conversation_id,
                "datapack_id": self.datapack_id,
                "agent_id": self.agent_id,
            },
        )
        return result if isinstance(result, dict) else {"result": result}

    def get_artifact(self, content_hash: str) -> bytes:
        result = self._tool(
            "artifact_get",
            {
                "content_hash": content_hash,
                "conversation_id": self.conversation_id,
                "datapack_id": self.datapack_id,
                "agent_id": self.agent_id,
            },
        )
        if isinstance(result, dict):
            encoded = result.get("content_base64") or result.get("content_base64_large")
            if encoded:
                return base64.b64decode(encoded)
        raise MekoError("artifact_read_failed", str(result)[:300])

    def learnings(self) -> list[dict]:
        """Memories waiting for a keep/promote decision (REST scope=learnings).

        Cloud exposes no learnings listing; every unpromoted memory
        counts as a learning there (``learnings_count`` in describe).
        """
        if self.backend == "cloud":
            raise MekoError(
                "not_supported_on_cloud",
                "cloud has no learnings listing; see datapack_describe learnings_count",
            )
        data = self._rest(
            "GET",
            f"/memories?datapack_id={self.datapack_id}&scope=learnings&page=1&page_size=100",
        )
        return data.get("memories", []) if isinstance(data, dict) else []

    def promote_memories(self, memory_uuids: list[str]) -> object:
        return self._tool(
            "memory_promote",
            {
                "memory_ids": memory_uuids,
                "conversation_id": self.conversation_id,
                "datapack_id": self.datapack_id,
                "agent_id": self.agent_id,
            },
        )

    def keep_memories(self, memory_uuids: list[str]) -> object:
        if self.backend == "cloud":
            # No keep-as-memory on cloud. Canonical records stay in
            # memory search unless promoted; LabMemory never promotes
            # them, so this is a documented no-op rather than a failure.
            return {
                "kept": False,
                "reason": "cloud has no keep-as-memory; canonical records "
                          "are protected by the never-promote rule",
                "memory_ids": memory_uuids,
            }
        return self._rest(
            "POST",
            "/keep-as-memory",
            {"datapack_id": self.datapack_id, "memory_ids": memory_uuids},
        )

    def promote_learning_summary(self, text: str, *, metadata: dict | None = None) -> dict:
        """Add a learning summary and promote it to shared knowledge.

        The promoted copy leaves private memory search; canonical
        LabMemory records are never promoted, so version chains stay
        intact while the validated learning becomes team knowledge.
        """
        meta = {"labmemory_namespace": _NAMESPACE, "labmemory_learning": True}
        if metadata:
            meta.update(metadata)
        added = self._tool(
            "memory_add",
            {
                "text": text,
                "metadata": json.dumps(meta),
                "conversation_id": self.conversation_id,
                "datapack_id": self.datapack_id,
                "agent_id": self.agent_id,
            },
        )
        results = added.get("results", []) if isinstance(added, dict) else []
        if not results:
            raise MekoError("learning_add_failed", str(added)[:300])
        memory_uuid = results[0]["id"]
        promoted = self.promote_memories([memory_uuid])
        return {"memory_uuid": memory_uuid, "promote": promoted}

    def log_decision_trace(
        self,
        *,
        task: str,
        decision: str,
        plan: list[str],
        reasoning: str,
        seed: str | None = None,
        event: str | None = None,
        record: str | None = None,
    ) -> object:
        """Record a decision turn (plan + reasoning) in the datapack conversation."""
        metadata = {}
        if event:
            metadata["labmemory_event"] = event
        if record:
            metadata["record"] = record
        return self._tool(
            "conversation_add_message",
            {
                "conversation_id": self.conversation_id,
                "datapack_id": self.datapack_id,
                "agent_id": self.agent_id,
                "input": task,
                "output": decision,
                "plan": plan,
                "reasoning": reasoning,
                "seed": seed or f"labmemory-{uuid.uuid4().hex[:16]}",
                "metadata": json.dumps(
                    {"labmemory_namespace": _NAMESPACE, "labmemory_trace": True,
                     **metadata}
                ),
            },
        )

    def track_token_usage(
        self,
        *,
        name: str,
        input_tokens: int = 0,
        output_tokens: int = 0,
        model: str | None = None,
    ) -> object:
        """Record a token-usage observation on the conversation trace."""
        args: dict = {
            "conversation_id": self.conversation_id,
            "datapack_id": self.datapack_id,
            "name": name,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
        }
        if model:
            args["model"] = model
        return self._tool("track_token_usage", args)

    def conversation(self, *, include_messages: bool = True) -> object:
        return self._tool(
            "conversation_get",
            {
                "conversation_id": self.conversation_id,
                "datapack_id": self.datapack_id,
                "agent_id": self.agent_id,
                "include_messages": include_messages,
            },
        )

    def calls(
        self,
        *,
        agent: str | None = None,
        tool: str | None = None,
        failed: bool | None = None,
    ) -> object:
        """Meko call log (decision-trace substrate): tools, agents, hit ids.

        On cloud the equivalent evidence is the self-learning query
        log (populated by ``context_search``) plus conversation
        messages; there is no per-tool call REST.
        """
        if self.backend == "cloud":
            return self._tool(
                "selflearning_query_log",
                {
                    "conversation_id": self.conversation_id,
                    "datapack_id": self.datapack_id,
                    "band": "all",
                    "page": 1,
                },
            )
        params = {}
        if agent:
            params["agent"] = agent
        if tool:
            params["tool"] = tool
        if failed is not None:
            params["failed"] = str(failed).lower()
        query = ("?" + urllib.parse.urlencode(params)) if params else ""
        return self._rest("GET", f"/calls{query}")

    def call_contents_setting(self) -> object:
        """Whether call contents (query text/scores) are kept in traces."""
        if self.backend == "cloud":
            return {
                "kept": True,
                "source": "selflearning_query_log rows carry query text, "
                          "band, and best score; conversation messages "
                          "carry input/output/plan/reasoning",
            }
        return self._rest("GET", "/settings/call-contents")

    def memory_history(self, record_id: str) -> object:
        if self.backend == "cloud":
            raise MekoError(
                "not_supported_on_cloud",
                "cloud has no per-memory history endpoint; LabMemory "
                "version chains are computed from supersedes links",
            )
        memory_uuid = self.uuid_for(record_id)
        if not memory_uuid:
            raise MekoError("record_not_found", record_id)
        return self._rest(
            "GET", f"/memories/{memory_uuid}/history?datapack_id={self.datapack_id}"
        )

    def open_questions(self) -> object:
        """Weak searches Meko recorded as open context gaps."""
        if self.backend == "cloud":
            # selflearning_shortfalls needs a todo_id from
            # selflearning_status; surface the status todos instead.
            return self._tool(
                "selflearning_status",
                {
                    "conversation_id": self.conversation_id,
                    "datapack_id": self.datapack_id,
                },
            )
        return self._rest("GET", f"/datapacks/{self.datapack_id}/questions?state=open")

    def teach_question(self, key: str, text: str) -> object:
        if self.backend == "cloud":
            raise MekoError(
                "not_supported_on_cloud",
                "cloud shortfalls are read-only via MCP; teach via "
                "knowledge upload or memory_add instead",
            )
        return self._rest(
            "POST",
            f"/datapacks/{self.datapack_id}/questions/teach",
            {"key": key, "text": text},
        )

    def mark_question(self, key: str, state: str) -> object:
        if self.backend == "cloud":
            raise MekoError(
                "not_supported_on_cloud",
                "cloud shortfalls are read-only via MCP",
            )
        return self._rest(
            "POST",
            f"/datapacks/{self.datapack_id}/questions/mark",
            {"key": key, "state": state},
        )

    def promoted_memories(self) -> object:
        if self.backend == "cloud":
            return self._tool(
                "memory_get_all",
                {
                    "conversation_id": self.conversation_id,
                    "datapack_id": self.datapack_id,
                    "agent_id": self.agent_id,
                    "promoted": True,
                    "page": 1,
                    "page_size": 100,
                },
            )
        return self._rest(
            "GET", f"/promoted-memories?datapack_id={self.datapack_id}"
        )

    def put_handover(self, memo: str, filename: str = "handover.md") -> dict:
        """Store a generated handover memo as a content-addressed artifact."""
        import hashlib

        data = memo.encode("utf-8")
        result = self.put_artifact(filename, data, "text/markdown")
        expected = hashlib.sha256(data).hexdigest()
        result["sha256_verified"] = result.get("content_hash") == expected
        return result

    def promote_correction_summary(self, report) -> dict:
        """Promote a correction lesson to shared knowledge (summary copy only)."""
        current = report.current
        impacts = ", ".join(i.record.id for i in report.impacts) or "none"
        chain = " -> ".join(r.id for r in report.chain)
        text = (
            f"[LabMemory correction] {report.fact_id}: {chain}. "
            f"Current version {current.id if current else '?'}: "
            f"{current.title if current else ''}. "
            f"Dependents re-checked: {impacts}."
        )
        return self.promote_learning_summary(
            text,
            metadata={
                "labmemory_fact_id": report.fact_id,
                "labmemory_current_id": current.id if current else "",
                "labmemory_impacts": [i.record.id for i in report.impacts],
            },
        )
