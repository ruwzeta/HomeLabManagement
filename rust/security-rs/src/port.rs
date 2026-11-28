//! The Rust port of `security.py`.
//!
//! The original leans on Python's `ipaddress.ip_address` and `urllib.parse.urlsplit`, so the
//! parts of those that decide the result are ported here too, as they behave in Python 3.12
//! (the version in HomeOrch's Docker image): `::ffff:127.0.0.1` is loopback, scope ids
//! (`fe80::1%eth0`) are accepted, and malformed brackets in an Origin raise `ValueError`.

#![forbid(unsafe_code)]

use std::net::{Ipv4Addr, Ipv6Addr};

use unicode_general_category::{GeneralCategory as G, get_general_category};
use unicode_normalization::UnicodeNormalization;

const LOCAL_SUFFIXES: [&str; 7] =
    [".local", ".lan", ".home", ".home.arpa", ".internal", ".localdomain", ".localhost"];
const INVALID_IPV6_URL: &str = "ValueError: Invalid IPv6 URL";

/// Python's `str.isspace` (what `str.strip()` strips): Unicode White_Space plus U+001C..U+001F.
fn py_space(c: char) -> bool {
    c.is_whitespace() || ('\x1c'..='\x1f').contains(&c)
}

fn py_strip(s: &str) -> &str {
    s.trim_matches(py_space)
}

/// Python's `repr()` of a `str`.
fn py_repr(s: &str) -> String {
    let quote = if s.contains('\'') && !s.contains('"') { '"' } else { '\'' };
    let printable = |c: char| {
        !matches!(
            get_general_category(c),
            G::Control
                | G::Format
                | G::Surrogate
                | G::PrivateUse
                | G::Unassigned
                | G::LineSeparator
                | G::ParagraphSeparator
                | G::SpaceSeparator
        )
    };
    let mut out = String::from(quote);
    for c in s.chars() {
        match c {
            _ if c == quote || c == '\\' => out.extend(['\\', c]),
            '\t' => out.push_str("\\t"),
            '\n' => out.push_str("\\n"),
            '\r' => out.push_str("\\r"),
            _ if c < ' ' || c == '\x7f' => out.push_str(&format!("\\x{:02x}", c as u32)),
            _ if c.is_ascii() || printable(c) => out.push(c),
            _ if (c as u32) <= 0xff => out.push_str(&format!("\\x{:02x}", c as u32)),
            _ if (c as u32) <= 0xffff => out.push_str(&format!("\\u{:04x}", c as u32)),
            _ => out.push_str(&format!("\\U{:08x}", c as u32)),
        }
    }
    out.push(quote);
    out
}

enum Ip {
    V4(Ipv4Addr),
    V6(Ipv6Addr),
}

/// `ipaddress.ip_address(str)` in Python 3.12, None where it raises `ValueError`. Rust's parsers
/// follow the same grammar (four decimal octets without leading zeros; one `::`; an IPv4 tail);
/// Python also takes an IPv6 scope id (`fe80::1%eth0`) and refuses any `/`.
fn ip_address(s: &str) -> Option<Ip> {
    if let Ok(v4) = s.parse() {
        return Some(Ip::V4(v4));
    }
    let (addr, scope) = s.split_once('%').map_or((s, None), |(a, sc)| (a, Some(sc)));
    if s.contains('/') || scope.is_some_and(|sc| sc.is_empty() || sc.contains('%')) {
        return None;
    }
    addr.parse().ok().map(Ip::V6)
}

fn loopback(name: &str) -> bool {
    if name == "localhost" || name.ends_with(".localhost") {
        return true;
    }
    match ip_address(name) {
        Some(Ip::V4(ip)) => ip.is_loopback(),
        Some(Ip::V6(ip)) => ip.to_ipv4_mapped().map_or(ip.is_loopback(), |v4| v4.is_loopback()),
        None => false,
    }
}

fn host(value: &str) -> String {
    let value = py_strip(value).to_lowercase();
    if let Some(rest) = value.strip_prefix('[') {
        return rest.split(']').next().unwrap_or_default().to_string();
    }
    let value =
        if value.matches(':').count() == 1 { value.split(':').next().unwrap_or_default() } else { &value };
    value.trim_end_matches('.').to_string()
}

fn trusted(host_header: &str, extra: impl FnOnce() -> Result<Vec<String>, String>) -> Result<bool, String> {
    let name = host(host_header);
    if name.is_empty() {
        return Ok(false);
    }
    if ip_address(&name).is_some() || !name.contains('.') {
        return Ok(true);
    }
    Ok(LOCAL_SUFFIXES.iter().any(|s| name.ends_with(s)) || extra()?.iter().any(|h| host(h) == name))
}

/// Iterating Python's `extra` and passing each item to `host_name`, which takes `value or ""`.
fn names(extra: Option<serde_json::Value>) -> Result<Vec<String>, String> {
    use serde_json::Value;
    let items = match extra {
        None => vec![],
        Some(Value::Array(items)) => items,
        Some(Value::String(s)) => s.chars().map(|c| Value::String(c.into())).collect(),
        // Tuples and sets cross as {"$tuple": [...]} / {"$set": [...]}; a dict iterates its keys.
        Some(Value::Object(mut map)) => match (map.remove("$tuple"), map.remove("$set")) {
            (Some(Value::Array(items)), _) | (_, Some(Value::Array(items))) => items,
            _ => map.into_iter().map(|(k, _)| Value::String(k)).collect(),
        },
        Some(other) => return Err(format!("TypeError: '{other}' object is not iterable")),
    };
    items
        .into_iter()
        .map(|v| match v {
            Value::String(s) => Ok(s),
            Value::Null | Value::Bool(false) => Ok(String::new()),
            Value::Number(n) if n.as_f64() == Some(0.0) => Ok(String::new()),
            other => Err(format!("AttributeError: '{other}' has no attribute 'strip'")),
        })
        .collect()
}

/// The bracketed host checks of `urlsplit` (`_check_bracketed_netloc`).
fn check_bracketed(netloc: &str) -> Result<(), String> {
    let host_port = netloc.rsplit('@').next().unwrap_or(netloc);
    let hostname = match host_port.split_once('[') {
        Some((before, _)) if !before.is_empty() => return Err(INVALID_IPV6_URL.into()),
        Some((_, bracketed)) => {
            let (hostname, port) = bracketed.split_once(']').unwrap_or((bracketed, ""));
            if !port.is_empty() && !port.starts_with(':') {
                return Err(INVALID_IPV6_URL.into());
            }
            hostname
        }
        None => host_port.split(':').next().unwrap_or(host_port),
    };
    if let Some(rest) = hostname.strip_prefix('v') {
        // \Av[a-fA-F0-9]+\..+\Z
        let hex = rest.find(|c: char| !c.is_ascii_hexdigit()).unwrap_or(rest.len());
        if hex == 0 || !rest[hex..].starts_with('.') || rest.len() == hex + 1 {
            return Err("ValueError: IPvFuture address is invalid".into());
        }
        return Ok(());
    }
    match ip_address(hostname) {
        None => {
            Err(format!("ValueError: {} does not appear to be an IPv4 or IPv6 address", py_repr(hostname)))
        }
        Some(Ip::V4(_)) => Err("ValueError: An IPv4 address cannot be in brackets".into()),
        Some(Ip::V6(_)) => Ok(()),
    }
}

/// `urllib.parse.urlsplit(url)`, keeping the scheme and netloc.
fn urlsplit(url: &str) -> Result<(String, String), String> {
    let url: String =
        url.trim_start_matches(|c| c <= ' ').chars().filter(|c| !matches!(c, '\t' | '\r' | '\n')).collect();
    let mut scheme = String::new();
    let mut rest = url.as_str();
    if let Some(i) = url.find(':') {
        let head = &url[..i];
        let scheme_char = |c: char| c.is_ascii_alphanumeric() || "+-.".contains(c);
        if head.starts_with(|c: char| c.is_ascii_alphabetic()) && head.chars().all(scheme_char) {
            scheme = head.to_ascii_lowercase();
            rest = &url[i + 1..];
        }
    }
    let Some(after) = rest.strip_prefix("//") else {
        return Ok((scheme, String::new()));
    };
    let netloc = &after[..after.find(['/', '?', '#']).unwrap_or(after.len())];
    if netloc.contains('[') != netloc.contains(']') {
        return Err(INVALID_IPV6_URL.into());
    }
    if netloc.contains('[') {
        check_bracketed(netloc)?;
    }
    if !netloc.is_ascii() {
        // `_checknetloc`: characters like U+2100 that NFKC expands to "a/c".
        let n: String = netloc.chars().filter(|c| !"@:#?".contains(*c)).collect();
        let normalized: String = n.nfkc().collect();
        if n != normalized && normalized.contains(['/', '?', '#', '@', ':']) {
            return Err(format!(
                "ValueError: netloc '{netloc}' contains invalid characters under NFKC normalization"
            ));
        }
    }
    Ok((scheme, netloc.to_string()))
}

fn origin_ok(origin: &str, host_header: &str, cors_origins: &[String]) -> Result<bool, String> {
    let cors: Vec<&str> = cors_origins.iter().map(|o| o.trim_end_matches('/')).collect();
    if cors.contains(&"*") {
        return Ok(true);
    }
    let origin = py_strip(origin).trim_end_matches('/');
    if cors.contains(&origin) {
        return Ok(true);
    }
    let (scheme, netloc) = urlsplit(origin)?;
    if !(scheme == "http" || scheme == "https") || netloc.is_empty() {
        return Ok(false); // includes the opaque "null" origin of sandboxed frames and file:// pages
    }
    if netloc.to_lowercase() == py_strip(host_header).to_lowercase() {
        return Ok(true); // same origin
    }
    Ok(loopback(&host(&netloc)))
}

/// Port of `host_name` (`security.py:25`).
pub fn host_name(value: String) -> Result<String, String> {
    Ok(host(&value))
}

/// Port of `is_loopback` (`security.py:43`).
pub fn is_loopback(name: String) -> Result<bool, String> {
    Ok(loopback(&name))
}

/// Port of `is_trusted_host` (`security.py:52`).
///
/// `extra` defaults to `()` in the source.
pub fn is_trusted_host(host_header: String, extra: Option<serde_json::Value>) -> Result<bool, String> {
    trusted(&host_header, || names(extra))
}

/// Port of `origin_allowed` (`security.py:63`).
pub fn origin_allowed(
    origin: String,
    host_header: String,
    cors_origins: Vec<String>,
) -> Result<bool, String> {
    origin_ok(&origin, &host_header, &cors_origins)
}

/// Port of `browser_request_error` (`security.py:78`).
///
/// `fetch_site` defaults to `None` in the source.
pub fn browser_request_error(
    origin: Option<String>,
    host_header: String,
    cors_origins: Vec<String>,
    allowed_hosts: Vec<String>,
    token_required: bool,
    fetch_site: Option<String>,
) -> Result<Option<String>, String> {
    if let Some(origin) = &origin
        && !origin_ok(origin, &host_header, &cors_origins)?
    {
        return Ok(Some(format!(
            "Cross-site request from {origin} refused. Add it to HOMEORCH_CORS_ORIGINS if you trust it."
        )));
    }
    let fetch_site = fetch_site.unwrap_or_default().to_lowercase();
    if origin.is_none() && (fetch_site == "cross-site" || fetch_site == "same-site") {
        return Ok(Some("Cross-site request refused. Open HomeOrch directly instead of following a link from another site.".into()));
    }
    if !token_required && !trusted(&host_header, || Ok(allowed_hosts))? {
        return Ok(Some(format!(
            "Host {} is not trusted. Add it to HOMEORCH_ALLOWED_HOSTS, or set HOMEORCH_API_TOKEN.",
            py_repr(&host(&host_header))
        )));
    }
    Ok(None)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn addresses_parse_like_python_312() {
        assert!(loopback("::1") && loopback("127.9.9.9") && loopback("::1%eth0"));
        assert!(loopback("::ffff:127.0.0.1") && !loopback("01.2.3.4") && !loopback("::1%"));
        assert!(ip_address("1:2:3:4:5:6:7::").is_some() && ip_address("::").is_some());
        assert!(ip_address("1::2::3").is_none() && ip_address("fe80::1%a/b").is_none());
    }

    #[test]
    fn hosts_and_origins() {
        assert_eq!(host("  Example.LAN:8000 "), "example.lan");
        assert_eq!(host("[::1]:8000"), "::1");
        assert_eq!(trusted("donnas-pc:8000", || Ok(vec![])), Ok(true));
        assert_eq!(trusted("evil.example.com", || Ok(vec![])), Ok(false));
        assert_eq!(origin_ok("http://localhost:5173", "10.0.0.93:8000", &[]), Ok(true));
        assert!(origin_ok("http://[1.2.3.4]", "x", &[]).is_err());
        assert_eq!(py_repr("ev'il\u{7}"), "\"ev'il\\x07\"");
    }
}
