## `security-rs` in Rust

![security-rs report card](card.svg)

| | |
| --- | --- |
| Unit | `security.py` (Python) |
| Recorded cases matched | 6271 / 6271 |
| Speedup, call included | 4.4x (geometric mean) |
| Fallback to the original | 0.0% (0 of 6271 cases) |
| Switched on | off |
| End state | scaffold: delete the bindings at cut-over |

| Function | Cases | Original per call | Rust per call | Speedup |
| --- | ---: | ---: | ---: | ---: |
| `host_name` | 301 | 331 ns | 344 ns | 1.0x slower |
| `is_loopback` | 1322 | 3.8 µs | 221 ns | 17x |
| `is_trusted_host` | 1575 | 4.0 µs | 465 ns | 8.7x |
| `origin_allowed` | 2187 | 5.2 µs | 844 ns | 6.2x |
| `browser_request_error` | 886 | 1.8 µs | 938 ns | 1.9x |

Measured with `rust-anything report` on Intel(R) Xeon(R) Processor @ 2.10GHz, 4 cores, Linux: `diff` replays every recorded case, `bench` times them on both sides as callers call them. Reproduce: `rust-anything diff` and `rust-anything bench` in the crate folder.
