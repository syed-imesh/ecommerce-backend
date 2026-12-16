"""Verbatim copies of the parsers in the Databricks pipeline (transformations/lakehouse_auto_pipeline.py)
that backend files must satisfy. If the pipeline changes these, update the copies here.

  * ``extract_txt_document``   - silver.unstructured TXT extraction (title + "Key: value" header block)
  * ``parse_json_log_line``    - JSON branch of ``_extra_parse_log_line`` (silver.generic_log_lines_auto)
  * ``like_match``             - source_registry matching: file_name LIKE replace(filename_pattern, '*', '%')
  * ``glob_match``             - Auto Loader pathGlobFilter on the file name
"""

import fnmatch
import json
import re

# ---- TXT extraction (verbatim) ----------------------------------------------------------------
_HEADER_ATTRIBUTE = re.compile(r"^([A-Za-z][A-Za-z0-9 _/-]*):\s*(.*)$")
_UNDERLINE = re.compile(r"^\s*[=\-]{3,}\s*$")


def extract_txt_document(content):
    if content is None:
        return (None, "FAILED", "no content in bronze record", None, None)
    try:
        text = bytes(content).decode("utf-8-sig")
    except UnicodeDecodeError as e:
        return (None, "FAILED", f"invalid UTF-8: {e}"[:500], None, None)
    if not text.strip():
        return (text, "EMPTY_CONTENT", None, None, {})
    lines = text.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    i = 0
    while i < len(lines) and not lines[i].strip():
        i += 1
    title = lines[i].strip()
    i += 1
    if i < len(lines) and _UNDERLINE.match(lines[i]):
        i += 1
    attributes = {}
    while i < len(lines) and lines[i].strip():
        match = _HEADER_ATTRIBUTE.match(lines[i].strip())
        if not match:
            break
        attributes[match.group(1).strip()] = match.group(2).strip()
        i += 1
    return (text, "EXTRACTED", None, title, attributes)


# ---- generic log parser, JSON branch (verbatim) ------------------------------------------------
_LOG_SEVERITY_ALIASES = {
    "WARNING": "WARN", "ERR": "ERROR", "CRIT": "CRITICAL",
    "INFORMATION": "INFO", "DBG": "DEBUG", "EMERGENCY": "EMERG",
    "PANIC": "EMERG",
}
_LOG_TIMESTAMP_KEYS = ["@timestamp", "timestamp", "ts", "time", "datetime", "date", "eventTime", "event_time"]
_LOG_SEVERITY_KEYS = ["level", "severity", "log_level", "loglevel", "lvl", "levelname"]
_LOG_MESSAGE_KEYS = ["message", "msg", "log", "text", "event"]


def _extra_normalize_severity(value):
    if value is None:
        return None
    text = str(value).strip().upper()
    text = _LOG_SEVERITY_ALIASES.get(text, text)
    return text or None


def _extra_first_present(mapping, keys):
    for key in keys:
        if key in mapping and mapping[key] not in (None, ""):
            return mapping[key]
    return None


def parse_json_log_line(line):
    if line is None or not line.strip():
        return ("BLANK", "BLANK_LINE", None, None, None, {})
    stripped = line.rstrip("\r").strip()
    if stripped.startswith("{") and stripped.endswith("}"):
        try:
            obj = json.loads(stripped)
        except (ValueError, TypeError):
            obj = None
        if isinstance(obj, dict):
            attributes = {
                str(k): (v if isinstance(v, str) else json.dumps(v, separators=(",", ":"), default=str))
                for k, v in obj.items()
            }
            timestamp = _extra_first_present(attributes, _LOG_TIMESTAMP_KEYS)
            severity = _extra_first_present(attributes, _LOG_SEVERITY_KEYS)
            message = _extra_first_present(attributes, _LOG_MESSAGE_KEYS)
            return ("JSON", "PARSED", timestamp, _extra_normalize_severity(severity), message, attributes)
    return ("NOT_JSON", "NOT_JSON", None, None, None, {})


# ---- source registry + Auto Loader matching ----------------------------------------------------
# Registry rows as of 2026-11-09 (payment_lakehouse.control.source_registry): (source_prefix, filename_pattern)
EXISTING_REGISTRY = [
    ("automation_test/", "events-test-*.jsonl"),
    ("mal/", "broken-csv-*.csv"),
    ("mal/", "broken-mixed-*.jsonl"),
    ("semi_structured/", "ecommerce-orders-*.jsonl"),
    ("semi_structured/", "*.json"),
    ("semi_structured/", "*.log"),
    ("semi_structured/", "http-access-*.jsonl"),
    ("unstructured/", "*.txt"),
    ("structured/", "server-metrics*.csv"),
    ("unstructured/", "*.pdf"),
    ("unstructured/", "*.doc"),
    ("unstructured/", "*.docx"),
]
# Existing Auto Loader flows: (prefix, pathGlobFilter)
EXISTING_FLOWS = [
    ("structured/", "server-metrics*.csv"),
    ("semi_structured/", "http-access-*.jsonl"),
    ("semi_structured/", "ecommerce-orders-*.jsonl"),
    ("mal/", "broken-csv-*.csv"),
    ("mal/", "broken-mixed-*.jsonl"),
    ("unstructured/", "payment_service_runbook.txt"),
    ("unstructured/", "payment_service_troubleshooting_guide.pdf"),
    ("semi_structured/", "*.json"),
    ("semi_structured/", "*.log"),
    ("unstructured/", "*.doc"),
    ("unstructured/", "*.docx"),
]


def like_match(file_name: str, pattern: str) -> bool:
    """SQL LIKE after replace('*', '%'): % = any run, _ = any single character."""
    regex = "".join(".*" if c == "%" else "." if c == "_" else re.escape(c) for c in pattern.replace("*", "%"))
    return re.fullmatch(regex, file_name, flags=re.DOTALL) is not None


def glob_match(file_name: str, pattern: str) -> bool:
    return fnmatch.fnmatchcase(file_name, pattern)
