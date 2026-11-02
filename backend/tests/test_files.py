import io
import time
import zipfile

import pytest

from app.services import files


@pytest.fixture
def local_files(monkeypatch):
    """Every node's files are read through LocalFS, so tests work on real temp folders."""
    monkeypatch.setattr(files, "open_fs", lambda node, as_root=False: files.LocalFS())
    files.clear_pool()
    yield
    files.clear_pool()


def add_node(client, name="nas", hostname="10.0.0.30", **extra):
    body = {"name": name, "hostname": hostname, "ssh_user": "homelab", "os_type": "ubuntu", **extra}
    return client.post("/api/nodes", json=body).json()


def wait_transfer(client, transfer_id):
    for _ in range(200):
        t = next(t for t in client.get("/api/files/transfers").json() if t["id"] == transfer_id)
        if t["status"] not in ("scanning", "running"):
            return t
        time.sleep(0.02)
    raise AssertionError("transfer did not finish")


# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

def test_clean_path_handles_windows_and_posix():
    assert files.clean_path("C:\\Users\\me\\") == "/C:/Users/me"
    assert files.clean_path("c:") == "/C:/"
    assert files.clean_path("/d:/Games/../Media") == "/D:/Media"
    assert files.clean_path("/srv//data/./x/") == "/srv/data/x"
    assert files.clean_path("//") == "/"
    assert files.clean_path("") == "."
    assert files.parent_of("/C:/Users") == "/C:/"
    assert files.parent_of("/C:/") == "/"
    assert files.parent_of("/srv") == "/"
    assert files.parent_of("/") is None
    with pytest.raises(files.FileError):
        files.join("/srv", "../etc")
    assert files.is_inside("/srv/data/x", "/srv/data")
    assert not files.is_inside("/srv/database", "/srv/data")


def test_probe_and_sudoers_rule():
    p = files.parse_probe("UID=1000\nSFTP=/usr/lib/openssh/sftp-server\nROOT=1\n")
    assert p.status == "ready"
    assert files.parse_probe("UID=1000\nSFTP=/usr/lib/openssh/sftp-server\n").status == "setup"
    assert files.parse_probe("UID=0\nSFTP=\n").status == "root"
    assert files.parse_probe("UID=1000\nSFTP=/tmp/evil\n").status == "unsupported"
    rule = files.sudoers_rule("homelab", "/usr/lib/openssh/sftp-server")
    assert "homelab ALL=(root) NOPASSWD: /usr/lib/openssh/sftp-server\n" in rule
    with pytest.raises(files.FileError):
        files.sudoers_rule("bad user", "/usr/lib/openssh/sftp-server")


# ---------------------------------------------------------------------------
# Browsing and single-node operations
# ---------------------------------------------------------------------------

def test_browse_preview_mkdir_rename_delete(client, local_files, tmp_path):
    node = add_node(client)
    (tmp_path / "docs").mkdir()
    (tmp_path / "notes.txt").write_text("hello\n")
    (tmp_path / "blob.bin").write_bytes(b"\x00\x01binary")
    (tmp_path / "link").symlink_to(tmp_path / "docs")

    info = client.get(f"/api/files/nodes/{node['id']}").json()
    assert info["root_access"] in ("root", "unsupported")
    assert any(r["label"] == "Home" for r in info["roots"])

    listing = client.get(f"/api/files/nodes/{node['id']}/list", params={"path": str(tmp_path) + "/"}).json()
    assert listing["path"] == str(tmp_path)
    names = [e["name"] for e in listing["entries"]]
    assert names[:2] == ["docs", "link"]  # folders (and links to folders) first
    link = next(e for e in listing["entries"] if e["name"] == "link")
    assert link["kind"] == "link" and link["target_kind"] == "dir"
    notes = next(e for e in listing["entries"] if e["name"] == "notes.txt")
    assert notes["size"] == 6 and notes["mode"].startswith("-rw")

    res = client.get(f"/api/files/nodes/{node['id']}/list", params={"path": str(tmp_path / "missing")})
    assert res.status_code == 404
    res = client.get(f"/api/files/nodes/{node['id']}/list", params={"path": str(tmp_path / "notes.txt")})
    assert res.status_code == 400

    prev = client.get(f"/api/files/nodes/{node['id']}/preview", params={"path": str(tmp_path / "notes.txt")}).json()
    assert prev["text"] == "hello\n" and not prev["binary"]
    prev = client.get(f"/api/files/nodes/{node['id']}/preview", params={"path": str(tmp_path / "blob.bin")}).json()
    assert prev["binary"] and prev["text"] == ""

    res = client.post(f"/api/files/nodes/{node['id']}/mkdir", json={"path": str(tmp_path / "new")})
    assert res.status_code == 200 and (tmp_path / "new").is_dir()
    assert client.post(f"/api/files/nodes/{node['id']}/mkdir", json={"path": str(tmp_path / "new")}).status_code == 409

    res = client.post(f"/api/files/nodes/{node['id']}/rename",
                      json={"source": str(tmp_path / "notes.txt"), "destination": str(tmp_path / "new" / "n.txt")})
    assert res.status_code == 200 and (tmp_path / "new" / "n.txt").read_text() == "hello\n"
    res = client.post(f"/api/files/nodes/{node['id']}/rename",
                      json={"source": str(tmp_path / "blob.bin"), "destination": str(tmp_path / "docs")})
    assert res.status_code == 409

    # Deleting a link removes the link, not what it points at.
    (tmp_path / "docs" / "keep.txt").write_text("keep")
    res = client.post(f"/api/files/nodes/{node['id']}/delete", json={"paths": [str(tmp_path / "link"), str(tmp_path / "new")]})
    assert res.status_code == 200 and res.json()["removed"] == 3
    assert not (tmp_path / "new").exists() and (tmp_path / "docs" / "keep.txt").exists()
    assert client.post(f"/api/files/nodes/{node['id']}/delete", json={"paths": ["/"]}).status_code == 400
    assert client.post(f"/api/files/nodes/{node['id']}/delete", json={"paths": ["C:\\"]}).status_code == 400


def test_upload_and_download(client, local_files, tmp_path):
    node = add_node(client)
    target = tmp_path / "sub" / "deep" / "a.txt"
    url = f"/api/files/nodes/{node['id']}/upload"

    assert client.put(url, params={"path": str(target)}, content=b"one").status_code == 404  # no parent
    res = client.put(url, params={"path": str(target), "mkdirs": True}, content=b"one")
    assert res.status_code == 200 and res.json()["size"] == 3
    assert target.read_bytes() == b"one"
    assert client.put(url, params={"path": str(target)}, content=b"two").status_code == 409

    target.chmod(0o600)
    assert client.put(url, params={"path": str(target), "overwrite": True}, content=b"two!").status_code == 200
    assert target.read_bytes() == b"two!"
    assert oct(target.stat().st_mode & 0o777) == "0o600"  # an edit keeps the file's permissions
    assert not list(tmp_path.glob("**/*.homeorch-part"))
    assert client.put(url, params={"path": str(tmp_path / "sub")}, content=b"x").status_code == 400

    big = bytes(range(256)) * 9000
    (tmp_path / "sub" / "big.bin").write_bytes(big)
    res = client.get(f"/api/files/nodes/{node['id']}/download", params={"path": str(tmp_path / "sub" / "big.bin")})
    assert res.status_code == 200 and res.content == big
    assert res.headers["content-type"] == "application/octet-stream"
    assert res.headers["content-disposition"].startswith('attachment; filename="big.bin"')

    res = client.get(f"/api/files/nodes/{node['id']}/download", params={"path": str(tmp_path / "sub")})
    assert res.status_code == 200
    assert 'filename="sub.zip"' in res.headers["content-disposition"]
    with zipfile.ZipFile(io.BytesIO(res.content)) as zf:
        assert zf.testzip() is None
        assert zf.read("sub/deep/a.txt") == b"two!"
        assert zf.read("sub/big.bin") == big


def test_download_needs_token_when_set(client, local_files, tmp_path, monkeypatch):
    from app.config import settings
    node = add_node(client)
    (tmp_path / "f.txt").write_text("x")
    monkeypatch.setattr(settings, "api_token", "secret-token")
    url = f"/api/files/nodes/{node['id']}/download"
    assert client.get(url, params={"path": str(tmp_path / "f.txt")}).status_code == 401
    res = client.get(url, params={"path": str(tmp_path / "f.txt"), "token": "secret-token"})
    assert res.status_code == 200 and res.content == b"x"
    res = client.put(f"/api/files/nodes/{node['id']}/upload", params={"path": str(tmp_path / "g.txt")},
                     content=b"x", headers={"Authorization": "Bearer secret-token", "Origin": "https://evil.example"})
    assert res.status_code == 403 and not (tmp_path / "g.txt").exists()


# ---------------------------------------------------------------------------
# Transfers
# ---------------------------------------------------------------------------

def make_tree(root):
    (root / "proj" / "src").mkdir(parents=True)
    (root / "proj" / "src" / "main.py").write_text("print('hi')\n")
    (root / "proj" / "README.md").write_text("# proj\n")
    (root / "proj" / "empty").mkdir()
    (root / "proj" / "latest").symlink_to("README.md")
    (root / "photo.jpg").write_bytes(b"\xff\xd8" * 5000)


def test_copy_between_nodes(client, local_files, tmp_path):
    a, b = add_node(client, "a", "10.0.0.31"), add_node(client, "b", "10.0.0.32")
    src, dst = tmp_path / "a", tmp_path / "b"
    src.mkdir(); dst.mkdir()
    make_tree(src)
    (src / "photo.jpg").chmod(0o640)

    body = {"src_node_id": a["id"], "sources": [str(src / "proj"), str(src / "photo.jpg")],
            "dst_node_id": b["id"], "destination": str(dst)}
    res = client.post("/api/files/transfers", json=body)
    assert res.status_code == 200, res.text
    t = wait_transfer(client, res.json()["id"])
    assert t["status"] == "done", t
    assert t["files_total"] == 4 and t["files_done"] == 4
    assert t["bytes_done"] == t["bytes_total"] == 12 + 7 + 10000
    assert (dst / "proj" / "src" / "main.py").read_text() == "print('hi')\n"
    assert (dst / "proj" / "empty").is_dir()
    assert (dst / "proj" / "latest").is_symlink() and (dst / "proj" / "latest").read_text() == "# proj\n"
    assert oct((dst / "photo.jpg").stat().st_mode & 0o777) == "0o640"
    assert (src / "proj").exists()

    # Again: existing files are skipped by default, or replaced.
    (dst / "photo.jpg").write_bytes(b"old")
    t = wait_transfer(client, client.post("/api/files/transfers", json=body).json()["id"])
    assert t["status"] == "done" and t["skipped"] == 4 and (dst / "photo.jpg").read_bytes() == b"old"
    t = wait_transfer(client, client.post("/api/files/transfers", json={**body, "on_conflict": "overwrite"}).json()["id"])
    assert t["status"] == "done" and t["skipped"] == 0 and (dst / "photo.jpg").read_bytes() == b"\xff\xd8" * 5000
    assert not list(dst.glob("**/*.homeorch-part"))


def test_move_and_copy_within_a_node(client, local_files, tmp_path):
    node = add_node(client)
    make_tree(tmp_path)
    (tmp_path / "into").mkdir()

    # Copying into the same folder makes "name (copy)".
    body = {"src_node_id": node["id"], "sources": [str(tmp_path / "photo.jpg")], "dst_node_id": node["id"],
            "destination": str(tmp_path)}
    t = wait_transfer(client, client.post("/api/files/transfers", json=body).json()["id"])
    assert t["status"] == "done" and (tmp_path / "photo (copy).jpg").exists()
    t = wait_transfer(client, client.post("/api/files/transfers", json=body).json()["id"])
    assert (tmp_path / "photo (copy 2).jpg").exists()

    res = client.post("/api/files/transfers", json={**body, "sources": [str(tmp_path / "proj")],
                                                    "destination": str(tmp_path / "proj" / "src")})
    assert res.status_code == 400 and "into itself" in res.json()["detail"]

    move = {**body, "mode": "move", "sources": [str(tmp_path / "proj")], "destination": str(tmp_path / "into")}
    t = wait_transfer(client, client.post("/api/files/transfers", json=move).json()["id"])
    assert t["status"] == "done"
    assert not (tmp_path / "proj").exists() and (tmp_path / "into" / "proj" / "src" / "main.py").exists()


def test_move_between_nodes_keeps_sources_that_failed(client, local_files, tmp_path):
    a, b = add_node(client, "a", "10.0.0.31"), add_node(client, "b", "10.0.0.32")
    src, dst = tmp_path / "a", tmp_path / "b"
    src.mkdir(); dst.mkdir()
    make_tree(src)
    (dst / "proj").write_text("a file in the way")

    body = {"src_node_id": a["id"], "sources": [str(src / "proj"), str(src / "photo.jpg")],
            "dst_node_id": b["id"], "destination": str(dst), "mode": "move"}
    t = wait_transfer(client, client.post("/api/files/transfers", json=body).json()["id"])
    assert t["status"] == "done_with_errors"
    assert any("in the way" in e for e in t["errors"])
    assert (src / "proj").exists()  # not removed: it wasn't copied
    assert not (src / "photo.jpg").exists() and (dst / "photo.jpg").exists()


def test_cancel_transfer(client, local_files, tmp_path, monkeypatch):
    a, b = add_node(client, "a", "10.0.0.31"), add_node(client, "b", "10.0.0.32")
    (tmp_path / "a").mkdir(); (tmp_path / "b").mkdir()
    (tmp_path / "a" / "big").write_bytes(b"x" * (files.CHUNK * 3))
    monkeypatch.setattr(files, "CHUNK", 1024)

    real_open = files.LocalFS.open_read

    def slow_open(self, path):
        f = real_open(self, path)
        real_read = f.read

        class Slow:
            def read(self, n):
                time.sleep(0.01)
                return real_read(n)

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                f.close()
        return Slow()

    monkeypatch.setattr(files.LocalFS, "open_read", slow_open)
    body = {"src_node_id": a["id"], "sources": [str(tmp_path / "a" / "big")], "dst_node_id": b["id"],
            "destination": str(tmp_path / "b")}
    tid = client.post("/api/files/transfers", json=body).json()["id"]
    time.sleep(0.1)
    assert client.post(f"/api/files/transfers/{tid}/cancel").json()["cancelled"]
    t = wait_transfer(client, tid)
    assert t["status"] == "cancelled"
    assert list((tmp_path / "b").iterdir()) == []  # the partial file was removed
    assert client.delete("/api/files/transfers").status_code == 200
    assert all(x["id"] != tid for x in client.get("/api/files/transfers").json())


def test_root_access_refused_for_local_node(client, local_files):
    nodes = client.get("/api/nodes").json()
    local = next(n for n in nodes if n["connection_type"] == "local")
    res = client.post(f"/api/files/nodes/{local['id']}/root-access", json={})
    assert res.status_code == 400


def test_windows_nodes_are_left_out_of_metrics_and_updates(client, monkeypatch):
    import asyncio
    from app.services import insights
    win = add_node(client, "gaming-pc", "10.0.0.40", os_type="windows", ssh_user="ruwin")
    lin = add_node(client, "nas", "10.0.0.30")
    sampled = []
    monkeypatch.setattr(insights, "sample_node", lambda node: sampled.append(node.id) or insights.NodeSample(
        insights.HostMetrics(node_id=node.id, reachable=False, error="x")))
    asyncio.run(insights.collect())
    assert lin["id"] in sampled and win["id"] not in sampled
    rows = {r["node_id"]: r for r in client.get("/api/updates").json()}
    assert rows[win["id"]]["eligible"] is False


# ---------------------------------------------------------------------------
# Consistency between Linux and Windows nodes, and easier copying
# ---------------------------------------------------------------------------

def test_windows_paths_compare_case_insensitively():
    assert files.same_path("/C:/Users/Me/", "/C:/users/me")
    assert not files.same_path("/srv/Data", "/srv/data")
    assert files.is_inside("/C:/USERS/me/x", "/C:/Users/me")
    assert not files.is_inside("/srv/Data/x", "/srv/data")


def test_hidden_names_and_windows_name_rules():
    assert files.is_hidden(".bashrc", windows=False)
    assert not files.is_hidden("desktop.ini", windows=False)
    assert files.is_hidden("desktop.ini", windows=True)
    assert files.is_hidden("NTUSER.DAT{abc}.TM.blf", windows=True)
    assert files.is_hidden("$Recycle.Bin", windows=True)
    assert not files.is_hidden("Documents", windows=True)
    assert files.windows_name_problem("report.pdf") is None
    for bad in ("a:b.txt", "what?.txt", "back\\slash", "trailing.", "trailing ", "CON", "nul.txt", "com1"):
        assert files.windows_name_problem(bad), bad


def test_listing_marks_hidden_entries(client, local_files, tmp_path):
    node = add_node(client)
    folder = tmp_path / "h"
    folder.mkdir()
    (folder / ".secret").write_text("x")
    (folder / "visible").write_text("x")
    entries = client.get(f"/api/files/nodes/{node['id']}/list", params={"path": str(folder)}).json()["entries"]
    assert {e["name"]: e["hidden"] for e in entries} == {".secret": True, "visible": False}


def test_copying_to_windows_reports_names_windows_refuses(local_files, tmp_path, monkeypatch):
    class WinFS(files.LocalFS):
        def __init__(self):
            super().__init__()
            self.windows = True

    src_fs, dst_fs = files.LocalFS(), WinFS()
    (tmp_path / "a").mkdir(); (tmp_path / "b").mkdir()
    (tmp_path / "a" / "notes: today.txt").write_text("x")
    t = files.FileTransfer(id="t", mode="copy", status="running", src_node_id="a", src_node_name="a",
                           dst_node_id="b", dst_node_name="b", sources=[], destination=str(tmp_path / "b"),
                           on_conflict="skip", started_at="now")
    item = files._Item(str(tmp_path / "a" / "notes: today.txt"), "notes: today.txt", "file", 1, None, None)
    with pytest.raises(files.FileError, match="Windows"):
        files._copy_item(src_fs, dst_fs, item, str(tmp_path / "b" / "notes: today.txt"), t, files.threading.Event())
    assert list((tmp_path / "b").iterdir()) == []


def test_move_keeps_files_it_skipped(client, local_files, tmp_path):
    a, b = add_node(client, "a", "10.0.0.31"), add_node(client, "b", "10.0.0.32")
    src, dst = tmp_path / "a", tmp_path / "b"
    src.mkdir(); dst.mkdir()
    make_tree(src)
    (dst / "proj").mkdir()
    (dst / "proj" / "README.md").write_text("theirs")

    body = {"src_node_id": a["id"], "sources": [str(src / "proj"), str(src / "photo.jpg")],
            "dst_node_id": b["id"], "destination": str(dst), "mode": "move"}
    t = wait_transfer(client, client.post("/api/files/transfers", json=body).json()["id"])
    assert t["status"] == "done_with_errors" and t["skipped"] == 1
    assert any("Kept" in e and "proj" in e for e in t["errors"])
    # The skipped file is still at the source, everything else moved.
    assert (src / "proj" / "README.md").read_text() == "# proj\n"
    assert (dst / "proj" / "README.md").read_text() == "theirs"
    assert not (src / "proj" / "src").exists() and (dst / "proj" / "src" / "main.py").exists()
    assert not (src / "photo.jpg").exists() and (dst / "photo.jpg").exists()


def test_keep_both_and_retry(client, local_files, tmp_path):
    a, b = add_node(client, "a", "10.0.0.31"), add_node(client, "b", "10.0.0.32")
    src, dst = tmp_path / "a", tmp_path / "b"
    src.mkdir(); dst.mkdir()
    make_tree(src)
    (dst / "photo.jpg").write_bytes(b"old")

    body = {"src_node_id": a["id"], "sources": [str(src / "photo.jpg"), str(src / "proj")],
            "dst_node_id": b["id"], "destination": str(dst), "on_conflict": "rename"}
    t = wait_transfer(client, client.post("/api/files/transfers", json=body).json()["id"])
    assert t["status"] == "done", t
    assert (dst / "photo.jpg").read_bytes() == b"old"
    assert (dst / "photo (copy).jpg").read_bytes() == b"\xff\xd8" * 5000
    assert (dst / "proj" / "README.md").exists()

    # A retry runs the same transfer again, skipping what's already there.
    res = client.post(f"/api/files/transfers/{t['id']}/retry")
    assert res.status_code == 200, res.text
    again = wait_transfer(client, res.json()["id"])
    assert again["status"] == "done" and again["on_conflict"] == "skip" and again["skipped"] == again["files_total"]
    assert client.post("/api/files/transfers/nope/retry").status_code == 404


def test_transfer_reports_missing_sources_and_copies_the_rest(client, local_files, tmp_path):
    a, b = add_node(client, "a", "10.0.0.31"), add_node(client, "b", "10.0.0.32")
    (tmp_path / "a").mkdir(); (tmp_path / "b").mkdir()
    (tmp_path / "a" / "here.txt").write_text("x")
    body = {"src_node_id": a["id"], "sources": [str(tmp_path / "a" / "gone.txt"), str(tmp_path / "a" / "here.txt")],
            "dst_node_id": b["id"], "destination": str(tmp_path / "b")}
    t = wait_transfer(client, client.post("/api/files/transfers", json=body).json()["id"])
    assert t["status"] == "done_with_errors" and any("gone.txt" in e for e in t["errors"])
    assert (tmp_path / "b" / "here.txt").exists()


def test_keep_both_never_gives_two_sources_one_name(client, local_files, tmp_path):
    a, b = add_node(client, "a", "10.0.0.31"), add_node(client, "b", "10.0.0.32")
    src, dst = tmp_path / "a", tmp_path / "b"
    src.mkdir(); dst.mkdir()
    (src / "a.txt").write_text("first")
    (src / "a (copy).txt").write_text("second")
    (dst / "a.txt").write_text("theirs")
    body = {"src_node_id": a["id"], "sources": [str(src / "a.txt"), str(src / "a (copy).txt")],
            "dst_node_id": b["id"], "destination": str(dst), "mode": "move", "on_conflict": "rename"}
    t = wait_transfer(client, client.post("/api/files/transfers", json=body).json()["id"])
    assert t["status"] == "done", t
    assert sorted(p.read_text() for p in dst.iterdir()) == ["first", "second", "theirs"]
    assert list(src.iterdir()) == []


def test_retry_resumes_into_the_renamed_copy(client, local_files, tmp_path, monkeypatch):
    a, b = add_node(client, "a", "10.0.0.31"), add_node(client, "b", "10.0.0.32")
    src, dst = tmp_path / "a", tmp_path / "b"
    src.mkdir(); dst.mkdir()
    make_tree(src)
    (dst / "proj").mkdir()
    (dst / "proj" / "README.md").write_text("theirs")
    real_open, failing = files.LocalFS.open_read, {str(src / "proj" / "README.md")}

    def flaky_open(self, path):
        if path in failing:
            raise PermissionError(13, "Permission denied", path)
        return real_open(self, path)

    monkeypatch.setattr(files.LocalFS, "open_read", flaky_open)
    body = {"src_node_id": a["id"], "sources": [str(src / "proj")], "dst_node_id": b["id"],
            "destination": str(dst), "on_conflict": "rename"}
    t = wait_transfer(client, client.post("/api/files/transfers", json=body).json()["id"])
    assert t["status"] == "done_with_errors"
    assert t["targets"] == {str(src / "proj"): "proj (copy)"}
    failing.clear()
    again = wait_transfer(client, client.post(f"/api/files/transfers/{t['id']}/retry").json()["id"])
    assert again["status"] == "done", again
    assert (dst / "proj (copy)" / "README.md").read_text() == "# proj\n"
    assert (dst / "proj" / "README.md").read_text() == "theirs"
    assert not (dst / "proj (copy) (copy)").exists()


def test_keep_both_folds_case_for_windows_destinations(local_files, tmp_path, monkeypatch):
    class WinFS(files.LocalFS):
        def __init__(self):
            super().__init__()
            self.windows = True

    nodes = {"a": files.LocalFS, "b": WinFS}
    monkeypatch.setattr(files, "open_fs", lambda node, as_root=False: nodes[node.id]())
    src, dst = tmp_path / "a", tmp_path / "b"
    src.mkdir(); dst.mkdir()
    (src / "A.txt").write_text("upper")
    (src / "a.txt").write_text("lower")
    (dst / "a.txt").write_text("theirs")

    class N:
        def __init__(self, id):
            self.id, self.name = id, id

    req = files.FileTransferRequest(src_node_id="a", sources=[str(src / "A.txt"), str(src / "a.txt")],
                                    dst_node_id="b", destination=str(dst), on_conflict="rename")
    t = files.start_transfer(req, N("a"), N("b"))
    for _ in range(200):
        if t.status not in ("scanning", "running"):
            break
        t = files.get_transfer(t.id).transfer
        time.sleep(0.01)
    # (This fake Windows folder is really case-sensitive, so "A.txt" itself looks free.)
    assert len({v.lower() for v in t.targets.values()}) == 2, t.targets


def test_keep_both_inside_a_copied_folder(local_files, tmp_path):
    src, dst = tmp_path / "a", tmp_path / "b"
    (src / "proj").mkdir(parents=True); dst.mkdir()
    (src / "proj" / "notes.txt").write_text("mine")
    (dst / "proj").mkdir()
    (dst / "proj" / "notes.txt").write_text("clash")  # as if another source name folded onto it
    fs = files.LocalFS()
    t = files.FileTransfer(id="t", mode="copy", status="running", src_node_id="a", src_node_name="a",
                           dst_node_id="b", dst_node_name="b", sources=[], destination=str(dst),
                           on_conflict="rename", started_at="now")
    item = files._Item(str(src / "proj" / "notes.txt"), "proj/notes.txt", "file", 4, None, None)
    assert files._copy_item(fs, fs, item, str(dst / "proj" / "notes.txt"), t, files.threading.Event())
    assert (dst / "proj" / "notes.txt").read_text() == "clash"
    assert (dst / "proj" / "notes (copy).txt").read_text() == "mine"
    assert t.skipped == 0
