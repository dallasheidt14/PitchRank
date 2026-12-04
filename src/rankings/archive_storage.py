"""Verify local input archives and publish them to private, immutable storage."""

from __future__ import annotations

import gzip
import hashlib
import io
import itertools
import json
import logging
import re
import time
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from datetime import datetime
from pathlib import Path

import httpx
from storage3 import SyncStorageClient
from storage3.exceptions import StorageApiError

from src.predictions.form_study import validate_study_sources
from src.predictions.form_study_contract import FORM_STUDY_KIND, validate_study_definition
from src.rankings.input_archive import FORECAST_ARCHIVE_KIND, FORECAST_TABLE, encoded

BUCKET = "prediction-input-archives"
INDEX = "prediction_input_archives"
SHA256 = re.compile(r"^[0-9a-f]{64}$")
MAX_RAW_BYTES = 512 * 1024 * 1024
# Uploads must fit the project's global Storage file size limit, a dashboard setting outside this repo.
# Objects at or under this size stay whole, so code pinned to an older revision can still read them.
MAX_OBJECT_BYTES = 15 * 1024 * 1024
PARTS_SUFFIX = ".parts.json"
TRANSPORT_ATTEMPTS = 4
# Transferring a ranking run's objects one at a time outlasts the job's time limit.
UPLOAD_WORKERS = 16
LOGGER = logging.getLogger(__name__)


def _transient(error: BaseException) -> bool:
    if isinstance(error, httpx.TransportError):
        return True
    # storage3 reads every error reply as JSON, so a gateway's reply surfaces as whatever that read raised
    # while handling the HTTPStatusError that carries the reply's status.
    while error is not None:
        if isinstance(error, httpx.HTTPStatusError):
            return error.response.status_code >= 500 or error.response.status_code == 429
        error = error.__context__
    return False


def _retry_transport(action):
    # Callers must be reads or immutable, idempotent writes: a lost response may follow a committed write.
    for attempt in range(TRANSPORT_ATTEMPTS):
        try:
            return action()
        except Exception as error:
            if not _transient(error) or attempt + 1 == TRANSPORT_ATTEMPTS:
                raise
            LOGGER.warning("Archive transfer failed transiently; retrying (%s/%s)", attempt + 2, TRANSPORT_ATTEMPTS)
            time.sleep(0.5 * 2 ** attempt)


def _missing(error: StorageApiError) -> bool:
    return str(error.status) == "404" or error.code in {"NoSuchKey", "not_found"}


def download_object(bucket, name: str) -> bytes:
    """Read an object stored whole, or reassemble one published as parts; callers verify its content."""
    try:
        return bucket.download(name)
    except StorageApiError as error:
        if not _missing(error):
            raise
    parts = json.loads(bucket.download(name + PARTS_SUFFIX))["parts"]
    return b"".join(bucket.download(part) for part in parts)


def _shareable_storage(client):
    storage = client.storage
    if isinstance(storage, SyncStorageClient):
        # storage3 multiplexes every request over one HTTP/2 connection, which httpcore cannot drive from several
        # threads; an HTTP/1.1 client gives each concurrent transfer a connection of its own.
        session = storage.session
        storage = SyncStorageClient(
            str(session.base_url),
            dict(session.headers),
            http_client=httpx.Client(timeout=session.timeout, follow_redirects=True),
        )
    return storage


def references(value):
    if isinstance(value, dict):
        if "object" in value:
            yield value
        for child in value.values():
            yield from references(child)
    elif isinstance(value, list):
        for child in value:
            yield from references(child)


def verify_archive(directory: Path) -> tuple[dict, bytes, dict[str, Path]]:
    root = directory.resolve()
    raw = (root / "manifest.json").read_bytes()
    manifest = json.loads(raw)
    if manifest.get("schema_version") != 1 or manifest.get("status") != "complete" or manifest.get("errors"):
        raise ValueError("Only complete, error-free input archives can be published")
    if not re.fullmatch(r"[0-9a-f]{40}", manifest.get("source_revision", "")):
        raise ValueError("Missing source revision")
    start = datetime.fromisoformat(manifest["started_at"])
    end = datetime.fromisoformat(manifest["finished_at"])
    if start.tzinfo is None or end.tzinfo is None or start > end:
        raise ValueError("Invalid archive chronology")
    reads = {q["table"] for q in manifest.get("queries", []) if q["operation"] == "select"}
    configuration = manifest.get("configuration", {})
    kind = configuration.get("capture_kind")
    if kind == FORM_STUDY_KIND:
        if manifest.get("queries"):
            raise ValueError("Study registration cannot contain fixture or outcome queries")
        validate_study_definition(configuration.get("study_definition", {}))
    elif kind == FORECAST_ARCHIVE_KIND:
        if reads != {FORECAST_TABLE} or any(q["operation"] != "select" for q in manifest["queries"]):
            raise ValueError("Forecast archive must contain only completed-forecast reads")
    else:
        required = {"games", "teams", "team_merge_map", "team_ranking_exclusions"}
        if not required <= reads or not manifest.get("engine_configurations"):
            raise ValueError("Archive is missing required ranking inputs or resolved configuration")
        if configuration.get("ml") and not manifest.get("model_outputs"):
            raise ValueError("Archive is missing ML outputs or explicit passthrough evidence")
    files = {}
    sizes = {}
    for reference in references(manifest):
        sha, size, name = reference.get("sha256"), reference.get("bytes"), reference.get("object")
        if not isinstance(sha, str) or not SHA256.fullmatch(sha) or name != f"objects/{sha}.gz":
            raise ValueError("Invalid archive object identity")
        if not isinstance(size, int) or not 0 <= size <= MAX_RAW_BYTES:
            raise ValueError("Invalid archive object size")
        target = (root / name).resolve()
        if target.parent != root / "objects" or not target.is_file():
            raise ValueError("Archive object escaped its directory or is missing")
        if name not in files:
            with gzip.open(target, "rb") as handle:
                data = handle.read(size + 1)
            if len(data) != size or hashlib.sha256(data).hexdigest() != sha:
                raise ValueError("Archive object failed integrity verification")
            files[name] = target
            sizes[name] = size
        elif sizes[name] != size:
            raise ValueError("Conflicting archive object sizes")
    if not files:
        raise ValueError("Empty input archive")
    if kind == FORM_STUDY_KIND:
        validate_study_sources(root, manifest)
    return manifest, raw, files


def publish_archive(client, directory: Path, *, dry_run: bool = True) -> dict:
    manifest, raw, files = verify_archive(directory)
    sha = hashlib.sha256(raw).hexdigest()
    key = f"runs/{sha}/manifest.json"
    summary = {"dry_run": dry_run, "manifest_sha256": sha, "objects": len(files), "registered": False}
    if dry_run:
        return summary
    bucket = _shareable_storage(client).from_(BUCKET)

    def immutable_upload(name: str, data: bytes, content_type: str):
        def attempt():
            try:
                bucket.upload(name, data, {"content-type": content_type, "upsert": "false"})
            except StorageApiError as error:
                if error.code not in {"Duplicate", "ResourceAlreadyExists"}:
                    raise

        _retry_transport(attempt)

    def upload_once(name: str, data: bytes, content_type: str, reference=None):
        if reference is not None and len(data) > MAX_OBJECT_BYTES:
            parts = []
            for start in range(0, len(data), MAX_OBJECT_BYTES):
                chunk = data[start:start + MAX_OBJECT_BYTES]
                # Content-addressed parts keep an interrupted upload from mixing two gzip encodings.
                parts.append(f"{name}.part-{hashlib.sha256(chunk).hexdigest()}")
                immutable_upload(parts[-1], chunk, "application/octet-stream")
            immutable_upload(name + PARTS_SUFFIX, encoded({"parts": parts}), "application/json")
        else:
            immutable_upload(name, data, content_type)
        stored = _retry_transport(lambda: download_object(bucket, name))
        # Raw-SHA object identity is independent of a runtime's gzip encoding.
        valid = stored == data
        if reference is not None:
            try:
                with gzip.GzipFile(fileobj=io.BytesIO(stored)) as handle:
                    raw_object = handle.read(reference["bytes"] + 1)
                valid = (
                    len(raw_object) == reference["bytes"]
                    and hashlib.sha256(raw_object).hexdigest() == reference["sha256"]
                )
            except (OSError, EOFError):
                valid = False
        if not valid:
            raise ValueError("Stored archive differs from its verified local object")

    def upload_object(name: str, path: Path):
        upload_once(name, path.read_bytes(), "application/gzip", by_name[name])

    by_name = {ref["object"]: ref for ref in references(manifest)}
    queued = iter(sorted(files.items()))
    with ThreadPoolExecutor(max_workers=UPLOAD_WORKERS) as pool:
        # Submitting one object per finished one keeps a failure from starting the objects still queued.
        running = {pool.submit(upload_object, *item) for item in itertools.islice(queued, UPLOAD_WORKERS)}
        while running:
            finished, running = wait(running, return_when=FIRST_COMPLETED)
            for upload in finished:
                upload.result()
            running.update(pool.submit(upload_object, *item) for item in itertools.islice(queued, len(finished)))
    upload_once(key, raw, "application/json")
    record = {
        "manifest_sha256": sha,
        "source_revision": manifest["source_revision"],
        "manifest_path": key,
        "capture_started_at": manifest["started_at"],
        "capture_finished_at": manifest["finished_at"],
        "object_count": len(files),
    }
    _retry_transport(lambda: client.table(INDEX).upsert(
        record, on_conflict="manifest_sha256", ignore_duplicates=True
    ).execute())
    result = _retry_transport(lambda: client.table(INDEX).select("*")
                              .eq("manifest_sha256", sha).single().execute()).data
    if any(result.get(k) != v for k, v in record.items() if k not in {"capture_started_at", "capture_finished_at"}):
        raise ValueError("Registered archive metadata changed")
    for field in ("capture_started_at", "capture_finished_at"):
        if datetime.fromisoformat(result[field]) != datetime.fromisoformat(record[field]):
            raise ValueError("Registered archive chronology changed")
    if manifest.get("configuration", {}).get("capture_kind") == FORM_STUDY_KIND:
        validate_study_definition(manifest["configuration"]["study_definition"], registered_at=result["recorded_at"])
    summary.update({"registered": True, "recorded_at": result["recorded_at"]})
    return summary
