//! Python bindings for `security.py`: generated from the signatures in `port.rs` by rust-anything.
//! Regenerate with `rust-anything refresh` after changing them.

#![allow(clippy::too_many_arguments)]

use pyo3::prelude::*;

pub mod js;
pub mod port;
pub mod pyconv;
pub mod pynum;

#[allow(unused_imports)]
use pynum::Num;

fn error(message: String) -> PyErr {
    use pyo3::exceptions as e;
    /// `Err("Kind: text")` for a `Kind` the match below does not know: a built-in exception's name or
    /// `package.module.Class`, called with the text. None when it names no `Exception` subclass or the
    /// class cannot be made from the text alone (its constructor takes more arguments).
    fn named_error(kind: &str, text: &str) -> Option<PyErr> {
        Python::attach(|py| {
            // Each dotted part must be a Python identifier, by Python's own rules (`str.isidentifier`).
            let identifier = |part: &str| {
                pyo3::types::PyString::new(py, part)
                    .call_method0("isidentifier")
                    .and_then(|ok| ok.extract::<bool>())
                    .unwrap_or(false)
            };
            if !kind.split('.').all(identifier) {
                return None;
            }
            let (module, name) = kind.rsplit_once('.').unwrap_or(("builtins", kind));
            let class = py.import(module).ok()?.getattr(name).ok()?;
            let class = class.cast_into::<pyo3::types::PyType>().ok()?;
            if !class.is_subclass_of::<pyo3::exceptions::PyException>().ok()? {
                return None;
            }
            let value = class.call1((text,)).ok()?;
            if !value.is_instance(&class).ok()? {
                return None;
            }
            Some(PyErr::from_value(value))
        })
    }
    let (kind, text) = message.split_once(": ").unwrap_or(("", message.as_str()));
    let text = text.to_string();
    match kind {
        "TypeError" => e::PyTypeError::new_err(text),
        "KeyError" => e::PyKeyError::new_err(text),
        "IndexError" => e::PyIndexError::new_err(text),
        "OverflowError" => e::PyOverflowError::new_err(text),
        "ZeroDivisionError" => e::PyZeroDivisionError::new_err(text),
        "AttributeError" => e::PyAttributeError::new_err(text),
        "RuntimeError" => e::PyRuntimeError::new_err(text),
        "NotImplementedError" => e::PyNotImplementedError::new_err(text),
        "LookupError" => e::PyLookupError::new_err(text),
        "ArithmeticError" => e::PyArithmeticError::new_err(text),
        "UnicodeError" => e::PyUnicodeError::new_err(text),
        "ValueError" => e::PyValueError::new_err(text),
        _ => named_error(kind, &text).unwrap_or_else(|| e::PyValueError::new_err(message)),
    }
}

fn host_name_inner(value: String) -> Result<String, String> {
    let out = port::host_name(value)?;
    Ok(out)
}

/// `host_name`.
#[pyfunction]
#[pyo3(name = "host_name", signature = (value))]
fn host_name(value: String) -> PyResult<String> {
    host_name_inner(value).map_err(error)
}

fn is_loopback_inner(name: String) -> Result<bool, String> {
    let out = port::is_loopback(name)?;
    Ok(out)
}

/// `is_loopback`.
#[pyfunction]
#[pyo3(name = "is_loopback", signature = (name))]
fn is_loopback(name: String) -> PyResult<bool> {
    is_loopback_inner(name).map_err(error)
}

fn is_trusted_host_inner(host_header: String, extra: Option<Bound<'_, PyAny>>) -> Result<bool, String> {
    let extra: Option<serde_json::Value> = match &extra {
        None => None,
        Some(v) => Some(crate::pyconv::FromPy::from_py(v)?),
    };
    let out = port::is_trusted_host(host_header, extra)?;
    Ok(out)
}

/// `is_trusted_host`.
#[pyfunction]
#[pyo3(name = "is_trusted_host", signature = (host_header, extra=None))]
fn is_trusted_host(host_header: String, extra: Option<Bound<'_, PyAny>>) -> PyResult<bool> {
    is_trusted_host_inner(host_header, extra).map_err(error)
}

fn origin_allowed_inner(
    origin: String,
    host_header: String,
    cors_origins: Vec<String>,
) -> Result<bool, String> {
    let out = port::origin_allowed(origin, host_header, cors_origins)?;
    Ok(out)
}

/// `origin_allowed`.
#[pyfunction]
#[pyo3(name = "origin_allowed", signature = (origin, host_header, cors_origins))]
fn origin_allowed(origin: String, host_header: String, cors_origins: Vec<String>) -> PyResult<bool> {
    origin_allowed_inner(origin, host_header, cors_origins).map_err(error)
}

fn browser_request_error_inner(
    origin: Option<String>,
    host_header: String,
    cors_origins: Vec<String>,
    allowed_hosts: Vec<String>,
    token_required: bool,
    fetch_site: Option<String>,
) -> Result<Option<String>, String> {
    let out = port::browser_request_error(
        origin,
        host_header,
        cors_origins,
        allowed_hosts,
        token_required,
        fetch_site,
    )?;
    Ok(out)
}

/// `browser_request_error`.
#[pyfunction]
#[pyo3(name = "browser_request_error", signature = (origin, host_header, cors_origins, allowed_hosts, token_required, fetch_site=None))]
fn browser_request_error(
    origin: Option<String>,
    host_header: String,
    cors_origins: Vec<String>,
    allowed_hosts: Vec<String>,
    token_required: bool,
    fetch_site: Option<String>,
) -> PyResult<Option<String>> {
    browser_request_error_inner(origin, host_header, cors_origins, allowed_hosts, token_required, fetch_site)
        .map_err(error)
}

#[pymodule]
#[pyo3(name = "_native")]
fn native_module(m: &Bound<'_, PyModule>) -> PyResult<()> {
    m.add_function(wrap_pyfunction!(host_name, m)?)?;
    m.add_function(wrap_pyfunction!(is_loopback, m)?)?;
    m.add_function(wrap_pyfunction!(is_trusted_host, m)?)?;
    m.add_function(wrap_pyfunction!(origin_allowed, m)?)?;
    m.add_function(wrap_pyfunction!(browser_request_error, m)?)?;
    Ok(())
}
