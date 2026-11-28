## `security-rs` in Rust

![security-rs report card](card.svg)

| | |
| --- | --- |
| Unit | `security.py` (Python) |
| Recorded cases matched | 6041 / 6041 |
| Speedup, call included | 4.3x (geometric mean) |
| Fallback to the original | 0.0% (0 of 6041 cases) |
| Switched on | off |
| End state | scaffold: delete the bindings at cut-over |

| Function | Cases | Original per call | Rust per call | Speedup |
| --- | ---: | ---: | ---: | ---: |
| `host_name` | 301 | 333 ns | 334 ns | 1.0x slower |
| `is_loopback` | 1322 | 3.7 µs | 244 ns | 15x |
| `origin_allowed` | 2187 | 4.9 µs | 869 ns | 5.7x |
| `browser_request_error` | 2231 | 3.3 µs | 832 ns | 3.9x |

### Kept in Python

| Export | Where | Reason |
| --- | --- | --- |
| `is_trusted_host` | `security.py:52` | takes any Iterable[str] and only iterates it when needed; the PyO3 bindings take only concrete containers |

Measured with `rust-anything report` on Intel(R) Xeon(R) Processor @ 2.10GHz, 4 cores, Linux: `diff` replays every recorded case, `bench` times them on both sides as callers call them. Reproduce: `rust-anything diff` and `rust-anything bench` in the crate folder.
