# Rust ports of HomeOrch

HomeOrch is being moved to Rust one unit at a time with
[rust-anything](https://github.com/erkamyaman/rust-anything). Each unit gets a crate here that
is checked against the Python original's recorded behaviour. The Python code stays the one that
runs until a unit is switched on.

| Crate | Original | Status |
| --- | --- | --- |
| [`security-rs`](security-rs) | `backend/app/security.py` (Host / Origin checks) | gate passes, 6041/6041 cases; **not switched on** |

## Tools

- The CLI: `cargo install rust-anything` (5.0.1 was used here), then `rust-anything setup` to
  add its MCP server and skill to Claude Code and other agents.
- The skill is also checked in at `.claude/skills/rust-anything/`, so Claude Code picks it up in
  this repo without a user-level install. It was copied from upstream commit `a1e9509`.
- Record and diff with **Python 3.12**, the version in HomeOrch's Docker image. `ipaddress`
  answers differently between 3.12 patch releases, so use a current 3.12 (3.12.13 was used).
  rust-anything runs whatever `python3` is first on `PATH`.

## Working on `security-rs`

```sh
cd rust/security-rs
python3 tools/gen_inputs.py > inputs.jsonl && python3 tools/gen_ip.py >> inputs.jsonl
rust-anything record . --inputs inputs.jsonl --from-tests -- \
  sh -c "cd .. && python -m pytest -q tests/test_security.py"   # runs in backend/app
rust-anything build . && rust-anything diff . && rust-anything gate .
```

`cases.jsonl` is the characterization suite: what the Python code returned or raised for every
input. `is_trusted_host` stays in Python (it accepts any iterable and only iterates it when needed, which
the generated bindings can't do); its rule is ported and checked through `browser_request_error`.
Don't edit `cases.jsonl`; record again when `security.py` changes.

The port follows Python's behaviour exactly, including one bug it keeps on purpose: a malformed
`Origin` header (e.g. `http://[::1`) makes `urlsplit` raise `ValueError`, so the request fails
with a 500 instead of a 403. Fixing that is a separate change, listed in `known-diffs.jsonl` when
it's made.
