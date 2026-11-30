import gzip
import itertools
import json
import random
import shutil
import threading
from concurrent.futures import ALL_COMPLETED, wait
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from storage3 import SyncStorageClient
from storage3.exceptions import StorageApiError

from src.rankings.archive_storage import (
    BUCKET,
    INDEX,
    MAX_OBJECT_BYTES,
    PARTS_SUFFIX,
    _shareable_storage,
    download_object,
    publish_archive,
    verify_archive,
)
from src.rankings.input_archive import InputArchive, utc_now

ROOT = Path(__file__).resolve().parents[2]
PART_BYTES = 64 * 1024
SERVER_LIMIT = 1024 * 1024


def capture_ranking_archive(directory, games=()):
    archive = InputArchive(directory, ROOT, {"ml": False})
    for name in ("games", "teams", "team_merge_map", "team_ranking_exclusions"):
        rows = list(games) if name == "games" else []
        archive.query(name, [["select", ["*"], {}]], SimpleNamespace(data=rows), utc_now(), "select")
    archive.engine_configuration({"engine": "glicko", "as_of": "2026-11-11"})
    archive.finish(True)
    return archive.directory


def capture_oversized_archive(directory):
    """A games page that compresses past SERVER_LIMIT, archived beside a manifest larger than PART_BYTES."""
    page = [{"id": random.Random(0).randbytes(1_500_000).hex()}]
    directory = capture_ranking_archive(directory, page)
    assert (directory / "manifest.json").stat().st_size > PART_BYTES
    return directory


@pytest.fixture
def captured(tmp_path):
    return capture_ranking_archive(tmp_path / "capture")


@pytest.fixture
def oversized(tmp_path, monkeypatch):
    monkeypatch.setattr("src.rankings.archive_storage.MAX_OBJECT_BYTES", PART_BYTES)
    return capture_oversized_archive(tmp_path / "oversized")


@pytest.fixture
def serial(monkeypatch):
    # For tests that follow one transfer's attempts in order, which concurrent transfers would interleave with.
    monkeypatch.setattr("src.rankings.archive_storage.UPLOAD_WORKERS", 1)


class FakeServer:
    # Storage refuses any single upload over the project's global file size limit (50 MB by default).
    def __init__(self, recorded_at=None, max_object_bytes=50 * 1024 * 1024):
        self.objects, self.rows, self.calls = {}, {}, []
        self.recorded_at = recorded_at
        self.max_object_bytes = max_object_bytes
        self.storage = SimpleNamespace(from_=lambda bucket: self)

    def upload(self, path, content, options):
        self.calls.append(("upload", path))
        assert options["upsert"] == "false"
        if len(content) > self.max_object_bytes:
            raise StorageApiError("The object exceeded the maximum allowed size", "Payload too large", "413")
        if path in self.objects:
            raise StorageApiError("exists", "Duplicate", 409)
        self.objects[path] = content

    def download(self, path):
        self.calls.append(("download", path))
        if path not in self.objects:
            raise StorageApiError("Object not found", "not_found", "404")
        return self.objects[path]

    def table(self, name):
        assert name == INDEX
        return self.Query(self)

    class Query:
        def __init__(self, server):
            self.server, self.record, self.sha = server, None, None

        def upsert(self, row, *, on_conflict, ignore_duplicates):
            assert on_conflict == "manifest_sha256" and ignore_duplicates is True
            self.record = row.copy()
            return self

        def select(self, columns):
            assert columns == "*"
            return self

        def eq(self, field, value):
            assert field == "manifest_sha256"
            self.sha = value
            return self

        def single(self):
            return self

        def execute(self):
            self.server.calls.append(("index", self.sha))
            if self.record is not None:
                self.server.rows.setdefault(
                    self.record["manifest_sha256"],
                    {
                        **self.record,
                        "recorded_at": self.server.recorded_at or datetime.now(timezone.utc).isoformat(),
                    },
                )
                return SimpleNamespace(data=[])
            return SimpleNamespace(data=self.server.rows[self.sha].copy())


def test_preview_never_constructs_or_calls_a_remote_client(captured):
    result = publish_archive(None, captured)
    assert result["dry_run"] is True and result["registered"] is False and result["objects"] > 0


def test_publish_is_verified_and_idempotent_without_overwriting_server_time(captured):
    server = FakeServer()
    first = publish_archive(server, captured, dry_run=False)
    before = server.objects.copy()
    second = publish_archive(server, captured, dry_run=False)
    assert first == second and first["registered"] is True
    assert server.objects == before
    assert len(server.rows) == 1
    assert server.calls[-1][0] == "index"


def test_existing_remote_object_corruption_prevents_registration(captured):
    server = FakeServer()
    _, _, files = verify_archive(captured)
    first_key = sorted(files)[0]
    server.objects[first_key] = b"corrupted"
    with pytest.raises(ValueError, match="differs"):
        publish_archive(server, captured, dry_run=False)
    assert not server.rows
    assert not any(name.startswith("runs/") for name in server.objects)


def test_equivalent_gzip_encodings_reuse_raw_content_identity(captured):
    server = FakeServer()
    first = publish_archive(server, captured, dry_run=False)
    name = next(name for name in server.objects if name.endswith(".gz"))
    original = server.objects[name]
    server.objects[name] = gzip.compress(gzip.decompress(original), mtime=123)
    assert server.objects[name] != original
    second = publish_archive(server, captured, dry_run=False)
    assert first == second
    assert len(server.rows) == 1


@pytest.mark.parametrize("change", ["content", "path", "size", "incomplete", "missing_inputs"])
def test_tampered_or_incomplete_archives_are_rejected_before_network_calls(captured, change):
    manifest_path = captured / "manifest.json"
    manifest = json.loads(manifest_path.read_text())
    ref = next(iter(manifest["source_files"].values()))
    if change == "content":
        (captured / ref["object"]).write_bytes(gzip.compress(b"different"))
    elif change == "path":
        ref["object"] = "../outside.gz"
    elif change == "size":
        ref["bytes"] += 1
    elif change == "incomplete":
        manifest["status"] = "recording"
    else:
        manifest["queries"] = []
    manifest_path.write_text(json.dumps(manifest))
    server = FakeServer()
    with pytest.raises(ValueError):
        publish_archive(server, captured, dry_run=False)
    assert not server.calls


def test_storage_outage_does_not_create_a_false_complete_index(captured):
    server = FakeServer()
    server.upload = lambda *args: (_ for _ in ()).throw(StorageApiError("outage", "Unavailable", 503))
    with pytest.raises(StorageApiError):
        publish_archive(server, captured, dry_run=False)
    assert not server.rows


def test_objects_transfer_concurrently_and_the_manifest_waits_for_every_verification(captured):
    server = FakeServer()
    _, _, files = verify_archive(captured)
    upload, download = server.upload, server.download
    arrivals, together = itertools.count(), threading.Barrier(4, timeout=10)
    verified, verified_at_manifest = set(), []

    def upload_together(path, content, options):
        if path.startswith("runs/"):
            verified_at_manifest.append(set(verified))
        elif next(arrivals) < together.parties:
            together.wait()
        upload(path, content, options)

    def recording_download(path):
        stored = download(path)
        verified.add(path)
        return stored

    server.upload, server.download = upload_together, recording_download
    assert publish_archive(server, captured, dry_run=False)["registered"] is True
    assert len(verified_at_manifest) == 1 and set(files) <= verified_at_manifest[0]


def test_a_failed_object_starts_nothing_more_from_the_queue(captured, monkeypatch):
    monkeypatch.setattr("src.rankings.archive_storage.UPLOAD_WORKERS", 4)

    def whole_window_failure_last(running, return_when):
        finished, _ = wait(running, return_when=ALL_COMPLETED)
        return sorted(finished, key=lambda upload: upload.exception() is not None), set()

    monkeypatch.setattr("src.rankings.archive_storage.wait", whole_window_failure_last)
    server = FakeServer()
    _, _, files = verify_archive(captured)
    upload, arrivals, attempted = server.upload, itertools.count(), []

    def fourteenth_refused(path, content, options):
        attempted.append(path)
        if next(arrivals) == 13:
            raise StorageApiError("outage", "Unavailable", "503")
        upload(path, content, options)

    server.upload = fourteenth_refused
    with pytest.raises(StorageApiError):
        publish_archive(server, captured, dry_run=False)
    assert len(attempted) == 16 < len(files)
    assert not server.rows


def test_storage3_client_is_rebuilt_on_http1_for_threads_to_share():
    original = SyncStorageClient("https://project.supabase.co/storage/v1/", {"Authorization": "Bearer key"})
    rebuilt = _shareable_storage(SimpleNamespace(storage=original))
    assert rebuilt.session is not original.session
    assert rebuilt.session.base_url == original.session.base_url
    assert rebuilt.session.timeout == original.session.timeout
    assert rebuilt.session.headers["Authorization"] == "Bearer key"
    # httpx exposes no public HTTP/2 flag; the pool's is the one that decides.
    assert original.session._transport._pool._http2 and not rebuilt.session._transport._pool._http2


def test_publish_transfers_through_the_storage_rebuilt_for_threads(captured, monkeypatch):
    server = FakeServer()
    shared = SimpleNamespace(from_=lambda bucket: pytest.fail("published over the client's shared connection"))
    client = SimpleNamespace(storage=shared, table=server.table)
    monkeypatch.setattr("src.rankings.archive_storage._shareable_storage", lambda given: server.storage)
    assert publish_archive(client, captured, dry_run=False)["registered"] is True


@pytest.mark.parametrize("error_type", [httpx.RemoteProtocolError, httpx.ReadTimeout, httpx.ConnectError])
def test_interrupted_verification_download_is_retried(captured, serial, monkeypatch, error_type):
    server = FakeServer()
    download = server.download
    delays, attempts = [], []

    def interrupted_once(path):
        attempts.append(path)
        if len(attempts) == 1:
            raise error_type("interrupted transfer")
        return download(path)

    monkeypatch.setattr(server, "download", interrupted_once)
    monkeypatch.setattr("src.rankings.archive_storage.time.sleep", delays.append)
    result = publish_archive(server, captured, dry_run=False)
    assert result["registered"] is True
    assert delays == [0.5] and attempts[0] == attempts[1]
    assert sum(kind == "upload" and path == attempts[0] for kind, path in server.calls) == 1


def storage3_downloads(server, first_reply):
    """Real storage3 downloads that get first_reply once, then the server's stored objects."""
    requests = itertools.count()

    def respond(request):
        if next(requests) == 0:
            return first_reply
        return httpx.Response(200, content=server.objects[request.url.path.split(f"/object/{BUCKET}/", 1)[1]])

    client = httpx.Client(transport=httpx.MockTransport(respond))
    return SyncStorageClient("https://project.supabase.co/storage/v1/", {}, http_client=client).from_(BUCKET).download


@pytest.mark.parametrize(
    "reply",
    [
        httpx.Response(502, content=b""),
        httpx.Response(504, content=b"<html>Gateway Timeout</html>"),
        httpx.Response(502, json={"message": "An invalid response was received from the upstream server"}),
        httpx.Response(503, json={"statusCode": "503", "error": "Unavailable", "message": "busy"}),
        httpx.Response(429, json={"statusCode": "429", "error": "TooManyRequests", "message": "slow down"}),
    ],
    ids=["empty-502", "html-504", "gateway-json-502", "storage-503", "rate-limited-429"],
)
def test_server_error_replies_are_retried_however_storage3_reads_them(captured, monkeypatch, reply):
    server = FakeServer()
    delays = []
    monkeypatch.setattr(server, "download", storage3_downloads(server, reply))
    monkeypatch.setattr("src.rankings.archive_storage.time.sleep", delays.append)
    result = publish_archive(server, captured, dry_run=False)
    assert result["registered"] is True and len(server.rows) == 1
    assert delays == [0.5]


def test_refused_storage_request_is_not_retried(captured, monkeypatch):
    server = FakeServer()
    delays, blocked = [], httpx.Response(403, content=b"<html>Blocked</html>")
    monkeypatch.setattr(server, "download", storage3_downloads(server, blocked))
    monkeypatch.setattr("src.rankings.archive_storage.time.sleep", delays.append)
    with pytest.raises(json.JSONDecodeError):
        publish_archive(server, captured, dry_run=False)
    assert delays == [] and not server.rows


def test_corrupt_parts_list_is_an_integrity_failure_and_not_retried(oversized, monkeypatch):
    server = FakeServer(max_object_bytes=SERVER_LIMIT)
    publish_archive(server, oversized, dry_run=False)
    index = next(name for name in server.objects if name.endswith(PARTS_SUFFIX))
    server.objects[index] = b"<html>corrupt</html>"
    delays = []
    monkeypatch.setattr("src.rankings.archive_storage.time.sleep", delays.append)
    with pytest.raises(json.JSONDecodeError):
        publish_archive(server, oversized, dry_run=False)
    assert delays == []


def test_committed_upload_with_lost_response_is_verified_without_overwriting(captured, serial, monkeypatch):
    server = FakeServer()
    upload = server.upload
    calls, delays = [], []

    def lost_acknowledgement(path, content, options):
        calls.append(path)
        upload(path, content, options)
        if len(calls) == 1:
            raise httpx.RemoteProtocolError("response lost after object was stored")

    monkeypatch.setattr(server, "upload", lost_acknowledgement)
    monkeypatch.setattr("src.rankings.archive_storage.time.sleep", delays.append)
    result = publish_archive(server, captured, dry_run=False)
    assert result["registered"] is True and len(server.rows) == 1
    assert calls[0] == calls[1] and delays == [0.5]
    assert len(server.objects) == result["objects"] + 1


def test_committed_registration_with_lost_response_preserves_first_server_timestamp(captured, monkeypatch):
    server = FakeServer()
    execute = FakeServer.Query.execute
    recorded, delays = [], []

    def lost_acknowledgement(query):
        result = execute(query)
        if query.record is not None:
            recorded.append(server.rows[query.record["manifest_sha256"]]["recorded_at"])
            if len(recorded) == 1:
                raise httpx.ReadTimeout("registration committed but response lost")
        return result

    monkeypatch.setattr(FakeServer.Query, "execute", lost_acknowledgement)
    monkeypatch.setattr("src.rankings.archive_storage.time.sleep", delays.append)
    result = publish_archive(server, captured, dry_run=False)
    assert result["registered"] is True and len(server.rows) == 1
    assert len(recorded) == 2 and recorded[0] == recorded[1] == result["recorded_at"]
    assert delays == [0.5]


def test_registration_verification_read_can_recover_independently(captured, monkeypatch):
    server = FakeServer()
    execute = FakeServer.Query.execute
    reads, delays = [], []

    def interrupted_read(query):
        if query.record is None:
            reads.append(query.sha)
            if len(reads) == 1:
                raise httpx.ReadTimeout("read interrupted")
        return execute(query)

    monkeypatch.setattr(FakeServer.Query, "execute", interrupted_read)
    monkeypatch.setattr("src.rankings.archive_storage.time.sleep", delays.append)
    result = publish_archive(server, captured, dry_run=False)
    assert result["registered"] is True and len(server.rows) == 1
    assert reads == [result["manifest_sha256"]] * 2 and delays == [0.5]


def test_persistent_transfer_failures_are_bounded_and_never_register(captured, serial, monkeypatch):
    server = FakeServer()
    attempts, delays = [], []

    def interrupted(path, content, options):
        attempts.append(path)
        raise httpx.RemoteProtocolError("persistent interruption")

    monkeypatch.setattr(server, "upload", interrupted)
    monkeypatch.setattr("src.rankings.archive_storage.time.sleep", delays.append)
    with pytest.raises(httpx.RemoteProtocolError):
        publish_archive(server, captured, dry_run=False)
    assert len(attempts) == 4 and len(set(attempts)) == 1
    assert delays == [0.5, 1.0, 2.0]
    assert not server.rows and not server.objects


def test_integrity_failure_after_transport_recovery_is_not_retried(captured, serial, monkeypatch):
    server = FakeServer()
    attempts, delays = [], []

    def interrupted_then_corrupt(path):
        attempts.append(path)
        if len(attempts) == 1:
            raise httpx.RemoteProtocolError("interrupted")
        return b"corrupted"

    monkeypatch.setattr(server, "download", interrupted_then_corrupt)
    monkeypatch.setattr("src.rankings.archive_storage.time.sleep", delays.append)
    with pytest.raises(ValueError, match="differs"):
        publish_archive(server, captured, dry_run=False)
    assert len(attempts) == 2 and delays == [0.5]
    assert not server.rows


def test_object_over_the_storage_upload_limit_is_published_in_parts(oversized):
    server = FakeServer(max_object_bytes=SERVER_LIMIT)
    _, _, files = verify_archive(oversized)
    split = sorted(name for name, path in files.items() if path.stat().st_size > SERVER_LIMIT)
    assert split
    first = publish_archive(server, oversized, dry_run=False)
    assert first["registered"] is True and len(server.rows) == 1
    assert not any(name in server.objects for name in split)
    assert all(download_object(server, name) == files[name].read_bytes() for name in split)
    before = server.objects.copy()
    assert publish_archive(server, oversized, dry_run=False) == first
    assert server.objects == before


def test_interrupted_parts_of_another_gzip_encoding_do_not_corrupt_a_later_publish(oversized, tmp_path):
    server = FakeServer(max_object_bytes=SERVER_LIMIT)
    _, _, files = verify_archive(oversized)
    name = next(name for name, path in files.items() if path.stat().st_size > SERVER_LIMIT)
    other = shutil.copytree(oversized, tmp_path / "other-encoding")
    raw = gzip.decompress((other / name).read_bytes())
    (other / name).write_bytes(gzip.compress(raw, compresslevel=1, mtime=0))
    assert (other / name).read_bytes() != files[name].read_bytes()
    upload = server.upload

    def interrupted_after_one_part(path, content, options):
        if ".part-" in path and any(".part-" in stored for stored in server.objects):
            raise StorageApiError("outage", "Unavailable", "503")
        upload(path, content, options)

    server.upload = interrupted_after_one_part
    with pytest.raises(StorageApiError):
        publish_archive(server, other, dry_run=False)
    server.upload = upload
    assert publish_archive(server, oversized, dry_run=False)["registered"] is True
    assert download_object(server, name) == files[name].read_bytes()


def test_object_read_failure_other_than_missing_is_not_read_as_parts(captured):
    server = FakeServer()
    publish_archive(server, captured, dry_run=False)
    name = next(name for name in server.objects if name.startswith("objects/"))

    def unavailable(path):
        server.calls.append(("download", path))
        raise StorageApiError("outage", "Unavailable", "503")

    server.download = unavailable
    server.calls.clear()
    with pytest.raises(StorageApiError) as error:
        download_object(server, name)
    assert error.value.code == "Unavailable"
    assert server.calls == [("download", name)]


def test_shipped_part_size_stays_below_the_largest_object_storage_accepted_whole():
    # 16,695,965 bytes is the largest archive object the project's Storage has accepted in one upload.
    assert MAX_OBJECT_BYTES == 15 * 1024 * 1024
    assert MAX_OBJECT_BYTES < 16_695_965
