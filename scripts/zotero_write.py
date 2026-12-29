#!/usr/bin/env python3
"""Self-contained CLI for Zotero 10+ local HTTP API write operations.

Uses only the Python standard library. Communicates strictly with the local
Zotero desktop API (default http://127.0.0.1:23119/api) and never touches
zotero.sqlite directly.
"""
from __future__ import annotations

import argparse
import hashlib
import html
import json
import mimetypes
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any

DEFAULT_BASE_URL = "http://127.0.0.1:23119/api"
DEFAULT_APP_NAME = "zotero-write"
DEFAULT_CONFIG_PATH = Path.home() / ".config" / "zotero-write" / "auth.json"
API_VERSION = "3"


class ZoteroError(RuntimeError):
    """Structured error raised for Zotero local API failures."""

    def __init__(self, message: str, status: int | None = None, body: str | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.body = body


def resolve_config_path(cli_path: str | None) -> Path:
    if cli_path:
        return Path(cli_path).expanduser().resolve()
    env_path = os.environ.get("ZOTERO_WRITE_CONFIG")
    if env_path:
        return Path(env_path).expanduser().resolve()
    return DEFAULT_CONFIG_PATH


def load_saved_config(config_path: Path, *, allow_permission_fallback: bool = False) -> dict[str, Any]:
    try:
        if not config_path.is_file():
            return {}
        return json.loads(config_path.read_text(encoding="utf-8"))
    except PermissionError as exc:
        if allow_permission_fallback:
            return {}
        raise ZoteroError(f"Failed to read config file {config_path}: {exc}") from exc
    except (OSError, json.JSONDecodeError) as exc:
        raise ZoteroError(f"Failed to read config file {config_path}: {exc}") from exc


def save_config(config_path: Path, data: dict[str, Any]) -> None:
    config_path.parent.mkdir(parents=True, exist_ok=True)
    content = json.dumps(data, ensure_ascii=False, indent=2) + "\n"
    config_path.write_text(content, encoding="utf-8")
    try:
        os.chmod(config_path, 0o600)
    except OSError:
        pass


def mask_key(key: str | None) -> str | None:
    if not key:
        return None
    if len(key) <= 8:
        return "***"
    return f"{key[:4]}...{key[-4:]}"


def resolve_base_url(cli_url: str | None, saved: dict[str, Any]) -> str:
    raw = cli_url or os.environ.get("ZOTERO_LOCAL_API_URL") or saved.get("base_url") or DEFAULT_BASE_URL
    return raw.rstrip("/")


def resolve_library_prefix(library: str) -> str:
    cleaned = library.strip().strip("/")
    if cleaned in ("", "0", "user", "users/0"):
        return "/users/0"
    if cleaned.startswith("users/") or cleaned.startswith("groups/"):
        return f"/{cleaned}"
    raise ZoteroError(f"Unsupported library selector {library!r}; use 'users/0' or 'groups/<id>'")


def http_request(
    method: str,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    body: bytes | None = None,
    timeout: float = 30.0,
) -> tuple[int, dict[str, str], bytes]:
    req_headers = {"Zotero-API-Version": API_VERSION}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, data=body, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            resp_headers = {k.lower(): v for k, v in resp.headers.items()}
            return resp.status, resp_headers, resp.read()
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace").strip()
        raise ZoteroError(
            f"HTTP {exc.code} on {method} {url}: {err_body or exc.reason}",
            status=exc.code,
            body=err_body,
        ) from exc
    except urllib.error.URLError as exc:
        raise ZoteroError(
            f"Cannot connect to Zotero local API at {url}: {exc.reason}. "
            "Ensure Zotero 10+ is running and Settings -> Advanced -> "
            "'Allow other applications on this computer to communicate with Zotero' is enabled."
        ) from exc


class ZoteroLocalClient:
    def __init__(
        self,
        *,
        base_url: str,
        library_prefix: str,
        config_path: Path,
        saved: dict[str, Any],
        timeout: float = 30.0,
    ) -> None:
        self.base_url = base_url
        self.library_prefix = library_prefix
        self.config_path = config_path
        self.saved = saved
        self.timeout = timeout
        self.api_key: str | None = os.environ.get("ZOTERO_LOCAL_API_KEY") or saved.get("api_key")
        self.server_id: str | None = os.environ.get("ZOTERO_SERVER_ID") or saved.get("server_id")

    def probe_server(self) -> dict[str, Any]:
        url = f"{self.base_url}{self.library_prefix}/items?limit=1"
        status, headers, _ = http_request("GET", url, timeout=self.timeout)
        server_id = headers.get("zotero-server-id")
        if server_id:
            self.server_id = server_id
        return {
            "status": status,
            "zotero_version": headers.get("x-zotero-version"),
            "api_version": headers.get("zotero-api-version"),
            "schema_version": headers.get("zotero-schema-version"),
            "server_id": server_id,
            "last_modified_version": headers.get("last-modified-version"),
        }

    def ensure_server_id(self) -> str:
        if self.server_id:
            return self.server_id
        info = self.probe_server()
        if not info.get("server_id"):
            raise ZoteroError(
                "Zotero local API did not return a Zotero-Server-ID header. "
                "Local API writes require Zotero 10+."
            )
        return str(info["server_id"])

    def require_write_headers(self, *, extra: dict[str, str] | None = None, dry_run: bool = False) -> dict[str, str]:
        server_id = self.server_id or ("<dry-run-server-id>" if dry_run else self.ensure_server_id())
        api_key = self.api_key or ("<missing-api-key>" if dry_run else None)
        if not api_key:
            raise ZoteroError(
                f"No Zotero local API key configured (checked ZOTERO_LOCAL_API_KEY and {self.config_path}). "
                "Run 'auth' subcommand first and approve the Zotero desktop prompt."
            )
        headers = {
            "Zotero-API-Version": API_VERSION,
            "Zotero-API-Key": api_key,
            "Zotero-Server-ID": server_id,
        }
        if extra:
            headers.update(extra)
        return headers

    def authorize(self, app_name: str, wait_timeout: float) -> dict[str, Any]:
        server_id = self.ensure_server_id()
        url = f"{self.base_url}/local/authorize"
        payload = json.dumps({"appName": app_name}).encode("utf-8")
        _, headers, raw = http_request(
            "POST",
            url,
            headers={
                "Content-Type": "application/json",
                "Zotero-Server-ID": server_id,
            },
            body=payload,
            timeout=wait_timeout,
        )
        data = json.loads(raw.decode("utf-8"))
        key = data.get("key")
        if not key:
            raise ZoteroError(f"Unexpected authorization response: {data}")
        self.api_key = key
        self.server_id = headers.get("zotero-server-id") or server_id
        save_config(
            self.config_path,
            {
                "base_url": self.base_url,
                "app_name": app_name,
                "api_key": key,
                "server_id": self.server_id,
                "remember": bool(data.get("remember")),
            },
        )
        return {
            "authorized": True,
            "app_name": app_name,
            "key_masked": mask_key(key),
            "remember": bool(data.get("remember")),
            "server_id": self.server_id,
            "config_path": str(self.config_path),
        }

    def list_collections(self) -> list[dict[str, Any]]:
        url = f"{self.base_url}{self.library_prefix}/collections?limit=500"
        _, _, raw = http_request("GET", url, timeout=self.timeout)
        rows = json.loads(raw.decode("utf-8"))
        return [
            {
                "key": row.get("key") or row.get("data", {}).get("key"),
                "name": row.get("data", {}).get("name"),
                "parentCollection": row.get("data", {}).get("parentCollection", False),
            }
            for row in rows
        ]

    def resolve_collection_key(self, selector: str) -> str:
        collections = self.list_collections()
        by_key = {c["key"]: c for c in collections if c.get("key")}
        if selector in by_key:
            return selector
        matches = [c for c in collections if c.get("name") == selector]
        if len(matches) == 1:
            return str(matches[0]["key"])
        if len(matches) > 1:
            keys = ", ".join(str(m["key"]) for m in matches)
            raise ZoteroError(f"Ambiguous collection name {selector!r}; pass an explicit key instead ({keys})")
        raise ZoteroError(f"Collection not found: {selector!r}")

    def fetch_item(self, item_key: str) -> dict[str, Any]:
        url = f"{self.base_url}{self.library_prefix}/items/{urllib.parse.quote(item_key, safe='')}"
        _, _, raw = http_request("GET", url, timeout=self.timeout)
        return json.loads(raw.decode("utf-8"))

    def post_json(self, path: str, payload: Any, *, dry_run: bool = False) -> dict[str, Any]:
        url = f"{self.base_url}{self.library_prefix}{path}"
        headers = self.require_write_headers(extra={"Content-Type": "application/json"}, dry_run=dry_run)
        if dry_run:
            return format_dry_run("POST", url, headers, payload)
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        status, resp_headers, raw = http_request("POST", url, headers=headers, body=body, timeout=self.timeout)
        parsed = json.loads(raw.decode("utf-8")) if raw else {}
        return {
            "ok": True,
            "status": status,
            "last_modified_version": resp_headers.get("last-modified-version"),
            "response": parsed,
        }

    def patch_item(self, item_key: str, patch_data: dict[str, Any], *, version: int | None = None, dry_run: bool = False) -> dict[str, Any]:
        if version is None:
            current = self.fetch_item(item_key)
            version = current.get("version") or current.get("data", {}).get("version")
        if version is None:
            raise ZoteroError(f"Could not determine current version for item {item_key}")
        url = f"{self.base_url}{self.library_prefix}/items/{urllib.parse.quote(item_key, safe='')}"
        headers = self.require_write_headers(
            extra={
                "Content-Type": "application/json",
                "If-Unmodified-Since-Version": str(version),
            },
            dry_run=dry_run,
        )
        if dry_run:
            return format_dry_run("PATCH", url, headers, patch_data)
        body = json.dumps(patch_data, ensure_ascii=False).encode("utf-8")
        status, resp_headers, raw = http_request("PATCH", url, headers=headers, body=body, timeout=self.timeout)
        return {
            "ok": True,
            "status": status,
            "key": item_key,
            "previous_version": version,
            "last_modified_version": resp_headers.get("last-modified-version"),
            "patched_fields": sorted(patch_data.keys()),
            "response": raw.decode("utf-8", errors="replace") if raw else None,
        }

    def upload_file_attachment(
        self,
        *,
        file_path: Path,
        parent_key: str | None,
        title: str | None,
        content_type: str | None,
        tags: list[str],
        collections: list[str],
        dry_run: bool = False,
    ) -> dict[str, Any]:
        if not file_path.is_file():
            raise ZoteroError(f"Attachment file does not exist: {file_path}")
        guessed_type, _ = mimetypes.guess_type(file_path.name)
        mime = content_type or guessed_type or "application/octet-stream"
        data_bytes = file_path.read_bytes()
        md5_hex = hashlib.md5(data_bytes).hexdigest()
        filesize = len(data_bytes)
        mtime_ms = int(file_path.stat().st_mtime * 1000)

        attachment_item: dict[str, Any] = {
            "itemType": "attachment",
            "linkMode": "imported_file",
            "title": title or file_path.name,
            "filename": file_path.name,
            "contentType": mime,
            "tags": [{"tag": t} for t in tags],
        }
        if parent_key:
            attachment_item["parentItem"] = parent_key
        elif collections:
            attachment_item["collections"] = collections

        if dry_run:
            headers = self.require_write_headers(extra={"Content-Type": "application/json"}, dry_run=True)
            return {
                "dry_run": True,
                "steps": [
                    format_dry_run("POST", f"{self.base_url}{self.library_prefix}/items", headers, [attachment_item]),
                    {
                        "method": "POST",
                        "url": f"{self.base_url}{self.library_prefix}/items/<attachment_key>/file",
                        "params": {
                            "md5": md5_hex,
                            "filename": file_path.name,
                            "filesize": filesize,
                            "mtime": mtime_ms,
                        },
                    },
                    {"method": "POST", "url": "<returned upload url>", "bytes": filesize},
                    {"method": "POST", "url": f"{self.base_url}{self.library_prefix}/items/<attachment_key>/file", "params": {"upload": "<uploadKey>"}},
                ],
            }

        # Step 1: Create attachment metadata item
        created = self.post_json("/items", [attachment_item], dry_run=False)
        success_map = created.get("response", {}).get("success", {})
        attachment_key = success_map.get("0")
        if not attachment_key:
            raise ZoteroError(f"Failed to create attachment item: {created}")

        # Step 2: Request local upload authorization
        file_endpoint = f"{self.base_url}{self.library_prefix}/items/{urllib.parse.quote(attachment_key, safe='')}/file"
        auth_form = urllib.parse.urlencode(
            {
                "md5": md5_hex,
                "filename": file_path.name,
                "filesize": str(filesize),
                "mtime": str(mtime_ms),
            }
        ).encode("utf-8")
        step2_headers = self.require_write_headers(
            extra={
                "Content-Type": "application/x-www-form-urlencoded",
                "If-None-Match": "*",
            }
        )
        _, _, auth_raw = http_request("POST", file_endpoint, headers=step2_headers, body=auth_form, timeout=self.timeout)
        auth_resp = json.loads(auth_raw.decode("utf-8")) if auth_raw else {}

        if auth_resp.get("exists") == 1:
            return {
                "ok": True,
                "attachment_key": attachment_key,
                "parent_key": parent_key,
                "filename": file_path.name,
                "content_type": mime,
                "bytes": filesize,
                "upload_status": "already_exists_by_md5",
            }

        upload_url = auth_resp.get("url")
        upload_key = auth_resp.get("uploadKey")
        if not upload_url or not upload_key:
            raise ZoteroError(f"Unexpected file upload authorization response: {auth_resp}")
        if upload_url.startswith("/"):
            parsed_base = urllib.parse.urlparse(self.base_url)
            upload_url = f"{parsed_base.scheme}://{parsed_base.netloc}{upload_url}"

        # Step 3: Upload binary payload to returned local upload URL
        prefix = auth_resp.get("prefix", "").encode("utf-8")
        suffix = auth_resp.get("suffix", "").encode("utf-8")
        upload_body = prefix + data_bytes + suffix
        upload_headers = {"Content-Type": auth_resp.get("contentType") or "application/octet-stream"}
        http_request("POST", upload_url, headers=upload_headers, body=upload_body, timeout=max(self.timeout, 120.0))

        # Step 4: Finalize attachment registration
        finalize_form = urllib.parse.urlencode({"upload": upload_key}).encode("utf-8")
        step4_headers = self.require_write_headers(
            extra={
                "Content-Type": "application/x-www-form-urlencoded",
                "If-None-Match": "*",
            }
        )
        status, resp_headers, _ = http_request(
            "POST", file_endpoint, headers=step4_headers, body=finalize_form, timeout=self.timeout
        )
        return {
            "ok": True,
            "status": status,
            "attachment_key": attachment_key,
            "parent_key": parent_key,
            "filename": file_path.name,
            "content_type": mime,
            "bytes": filesize,
            "md5": md5_hex,
            "last_modified_version": resp_headers.get("last-modified-version"),
        }


def format_dry_run(method: str, url: str, headers: dict[str, str], payload: Any) -> dict[str, Any]:
    safe_headers = dict(headers)
    if "Zotero-API-Key" in safe_headers:
        safe_headers["Zotero-API-Key"] = mask_key(safe_headers["Zotero-API-Key"]) or "***"
    return {
        "dry_run": True,
        "method": method,
        "url": url,
        "headers": safe_headers,
        "payload": payload,
    }


def parse_author(raw: str) -> dict[str, str]:
    text = raw.strip()
    if "," in text:
        last, first = [part.strip() for part in text.split(",", 1)]
        return {"creatorType": "author", "firstName": first, "lastName": last}
    parts = text.split()
    if len(parts) >= 2:
        return {"creatorType": "author", "firstName": " ".join(parts[:-1]), "lastName": parts[-1]}
    return {"creatorType": "author", "name": text}


def text_to_html(text: str) -> str:
    paragraphs = [block.strip() for block in text.strip().split("\n\n") if block.strip()]
    if not paragraphs:
        return "<p></p>"
    rendered = []
    for block in paragraphs:
        escaped = html.escape(block).replace("\n", "<br/>")
        rendered.append(f"<p>{escaped}</p>")
    return "".join(rendered)


def parse_json_arg(json_str: str | None, json_file: str | None) -> Any:
    if json_str and json_file:
        raise ZoteroError("Pass either --json or --json-file, not both")
    if json_file:
        raw = Path(json_file).expanduser().read_text(encoding="utf-8")
        return json.loads(raw)
    if json_str:
        return json.loads(json_str)
    return None


def parse_set_pairs(pairs: list[str]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for pair in pairs:
        if "=" not in pair:
            raise ZoteroError(f"Invalid --set value {pair!r}; expected field=value")
        key, raw_value = pair.split("=", 1)
        key = key.strip()
        if not key:
            raise ZoteroError(f"Empty field name in --set {pair!r}")
        try:
            result[key] = json.loads(raw_value)
        except json.JSONDecodeError:
            result[key] = raw_value
    return result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Safe, self-contained CLI for Zotero 10+ local HTTP API writes."
    )
    parser.add_argument("--base-url", help=f"Local API base URL (default: {DEFAULT_BASE_URL})")
    parser.add_argument("--library", default="users/0", help="Library prefix: 'users/0' or 'groups/<id>'")
    parser.add_argument("--config", help=f"Auth config JSON path (default: {DEFAULT_CONFIG_PATH})")
    parser.add_argument("--timeout", type=float, default=30.0, help="HTTP timeout in seconds (default: 30)")

    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("status", help="Check Zotero 10 local API status, Server ID, and saved auth state")

    p_auth = sub.add_parser("auth", help="Request local write authorization via Zotero desktop popup")
    p_auth.add_argument("--app-name", default=DEFAULT_APP_NAME, help=f"Name shown in Zotero popup (default: {DEFAULT_APP_NAME})")
    p_auth.add_argument("--wait-timeout", type=float, default=120.0, help="Seconds to wait for popup approval (default: 120)")

    sub.add_parser("list-collections", help="List collection keys/names for targeting writes")

    p_col = sub.add_parser("create-collection", help="Create a new collection (folder)")
    p_col.add_argument("--name", required=True, help="Collection name")
    p_col.add_argument("--parent", help="Optional parent collection key or exact name")
    p_col.add_argument("--dry-run", action="store_true", help="Print request without writing")

    p_item = sub.add_parser("create-item", help="Create one or more bibliographic items")
    p_item.add_argument("--type", dest="item_type", default="journalArticle", help="Zotero itemType (default: journalArticle)")
    p_item.add_argument("--title", help="Item title")
    p_item.add_argument("--author", action="append", default=[], help="Author ('First Last' or 'Last, First'); repeatable")
    p_item.add_argument("--date", help="Publication date or year")
    p_item.add_argument("--doi", help="DOI")
    p_item.add_argument("--url", help="URL")
    p_item.add_argument("--publication", help="publicationTitle (journal/venue)")
    p_item.add_argument("--abstract", help="abstractNote")
    p_item.add_argument("--extra", help="extra field text")
    p_item.add_argument("--tag", action="append", default=[], help="Tag; repeatable")
    p_item.add_argument("--collection", action="append", default=[], help="Collection key or exact name; repeatable")
    p_item.add_argument("--json", dest="json_str", help="Raw JSON item object or list of items (overrides field flags)")
    p_item.add_argument("--json-file", help="Path to JSON file containing item object or list of items")
    p_item.add_argument("--dry-run", action="store_true", help="Print request without writing")

    p_note = sub.add_parser("create-note", help="Create a standalone or child HTML note")
    p_note.add_argument("--parent", help="Optional parent item key to attach this note under")
    p_note.add_argument("--html", help="Raw HTML note content")
    p_note.add_argument("--text", help="Plain text note content (auto-converted to safe HTML paragraphs)")
    p_note.add_argument("--html-file", help="Read raw HTML note content from file")
    p_note.add_argument("--text-file", help="Read plain text note content from file")
    p_note.add_argument("--tag", action="append", default=[], help="Tag; repeatable")
    p_note.add_argument("--collection", action="append", default=[], help="Collection key or exact name (standalone note only); repeatable")
    p_note.add_argument("--dry-run", action="store_true", help="Print request without writing")

    p_upd = sub.add_parser("update-item", help="PATCH specific fields of an existing item safely")
    p_upd.add_argument("--key", required=True, help="Target item key")
    p_upd.add_argument("--set", dest="set_pairs", action="append", default=[], help="Field assignment field=value (JSON or string); repeatable")
    p_upd.add_argument("--json", dest="json_str", help="JSON object of fields to PATCH")
    p_upd.add_argument("--json-file", help="Path to JSON file of fields to PATCH")
    p_upd.add_argument("--dry-run", action="store_true", help="Print request without writing")

    p_atag = sub.add_parser("add-tags", help="Add tags to an item without overwriting existing tags")
    p_atag.add_argument("--key", required=True, help="Target item key")
    p_atag.add_argument("--tag", action="append", required=True, help="Tag to add; repeatable")
    p_atag.add_argument("--dry-run", action="store_true", help="Print request without writing")

    p_rtag = sub.add_parser("remove-tags", help="Remove specific tags from an item")
    p_rtag.add_argument("--key", required=True, help="Target item key")
    p_rtag.add_argument("--tag", action="append", required=True, help="Tag to remove; repeatable")
    p_rtag.add_argument("--dry-run", action="store_true", help="Print request without writing")

    p_scol = sub.add_parser("set-collections", help="Add/remove an item to/from collections without clobbering others")
    p_scol.add_argument("--key", required=True, help="Target item key")
    p_scol.add_argument("--add", action="append", default=[], help="Collection key or exact name to add; repeatable")
    p_scol.add_argument("--remove", action="append", default=[], help="Collection key or exact name to remove; repeatable")
    p_scol.add_argument("--dry-run", action="store_true", help="Print request without writing")

    p_up = sub.add_parser("upload-attachment", help="Create an imported_file attachment and upload local file bytes")
    p_up.add_argument("--file", required=True, help="Local file path to upload (e.g., PDF)")
    p_up.add_argument("--parent", help="Optional parent item key")
    p_up.add_argument("--title", help="Attachment display title (defaults to filename)")
    p_up.add_argument("--content-type", help="Override MIME type (auto-detected by default)")
    p_up.add_argument("--tag", action="append", default=[], help="Tag; repeatable")
    p_up.add_argument("--collection", action="append", default=[], help="Collection key or exact name (standalone attachment only); repeatable")
    p_up.add_argument("--dry-run", action="store_true", help="Print steps without writing")

    p_trash = sub.add_parser("trash-item", help="Move an item to Zotero Trash (recoverable; never permanent DELETE)")
    p_trash.add_argument("--key", required=True, help="Target item key")
    p_trash.add_argument("--confirm-key", required=True, help="Must exactly match --key to confirm moving to Trash")
    p_trash.add_argument("--dry-run", action="store_true", help="Print request without writing")

    return parser


def resolve_collection_selectors(client: ZoteroLocalClient, selectors: list[str], *, dry_run: bool) -> list[str]:
    if not selectors:
        return []
    resolved: list[str] = []
    for selector in selectors:
        if dry_run:
            try:
                resolved.append(client.resolve_collection_key(selector))
            except ZoteroError:
                resolved.append(selector)
        else:
            resolved.append(client.resolve_collection_key(selector))
    return resolved


def run_command(args: argparse.Namespace) -> dict[str, Any]:
    config_path = resolve_config_path(args.config)
    saved = load_saved_config(
        config_path,
        allow_permission_fallback=bool(getattr(args, "dry_run", False)) and not args.config,
    )
    base_url = resolve_base_url(args.base_url, saved)
    library_prefix = resolve_library_prefix(args.library)
    client = ZoteroLocalClient(
        base_url=base_url,
        library_prefix=library_prefix,
        config_path=config_path,
        saved=saved,
        timeout=args.timeout,
    )

    cmd = args.command

    if cmd == "status":
        probe = client.probe_server()
        return {
            "ok": True,
            "base_url": base_url,
            "library": library_prefix,
            "zotero_version": probe["zotero_version"],
            "api_version": probe["api_version"],
            "schema_version": probe["schema_version"],
            "server_id": probe["server_id"],
            "last_modified_version": probe["last_modified_version"],
            "auth_configured": bool(client.api_key),
            "api_key_masked": mask_key(client.api_key),
            "config_path": str(config_path),
            "saved_server_id_matches": (saved.get("server_id") == probe["server_id"]) if saved.get("server_id") else None,
        }

    if cmd == "auth":
        return client.authorize(args.app_name, args.wait_timeout)

    if cmd == "list-collections":
        collections = client.list_collections()
        return {"ok": True, "count": len(collections), "collections": collections}

    if cmd == "create-collection":
        parent_val: Any = False
        if args.parent:
            parent_val = resolve_collection_selectors(client, [args.parent], dry_run=args.dry_run)[0]
        payload = [{"name": args.name, "parentCollection": parent_val}]
        return client.post_json("/collections", payload, dry_run=args.dry_run)

    if cmd == "create-item":
        raw_json = parse_json_arg(args.json_str, args.json_file)
        if raw_json is not None:
            payload = raw_json if isinstance(raw_json, list) else [raw_json]
        else:
            if not args.title:
                raise ZoteroError("Provide --title or --json / --json-file")
            item: dict[str, Any] = {
                "itemType": args.item_type,
                "title": args.title,
            }
            if args.author:
                item["creators"] = [parse_author(a) for a in args.author]
            if args.date:
                item["date"] = args.date
            if args.doi:
                item["DOI"] = args.doi
            if args.url:
                item["url"] = args.url
            if args.publication:
                item["publicationTitle"] = args.publication
            if args.abstract:
                item["abstractNote"] = args.abstract
            if args.extra:
                item["extra"] = args.extra
            if args.tag:
                item["tags"] = [{"tag": t} for t in args.tag]
            if args.collection:
                item["collections"] = resolve_collection_selectors(client, args.collection, dry_run=args.dry_run)
            payload = [item]
        return client.post_json("/items", payload, dry_run=args.dry_run)

    if cmd == "create-note":
        sources = [bool(args.html), bool(args.text), bool(args.html_file), bool(args.text_file)]
        if sum(sources) != 1:
            raise ZoteroError("Specify exactly one of --html, --text, --html-file, or --text-file")
        if args.html:
            note_html = args.html
        elif args.html_file:
            note_html = Path(args.html_file).expanduser().read_text(encoding="utf-8")
        elif args.text:
            note_html = text_to_html(args.text)
        else:
            note_html = text_to_html(Path(args.text_file).expanduser().read_text(encoding="utf-8"))
        note_item: dict[str, Any] = {
            "itemType": "note",
            "note": note_html,
            "tags": [{"tag": t} for t in args.tag],
        }
        if args.parent:
            note_item["parentItem"] = args.parent
        elif args.collection:
            note_item["collections"] = resolve_collection_selectors(client, args.collection, dry_run=args.dry_run)
        return client.post_json("/items", [note_item], dry_run=args.dry_run)

    if cmd == "update-item":
        patch_data: dict[str, Any] = {}
        raw_json = parse_json_arg(args.json_str, args.json_file)
        if raw_json is not None:
            if not isinstance(raw_json, dict):
                raise ZoteroError("PATCH payload must be a JSON object")
            patch_data.update(raw_json)
        if args.set_pairs:
            patch_data.update(parse_set_pairs(args.set_pairs))
        if not patch_data:
            raise ZoteroError("Nothing to update; pass --set field=value or --json / --json-file")
        if "deleted" in patch_data:
            raise ZoteroError("Use the dedicated 'trash-item --confirm-key' subcommand to move items to Trash")
        version = None
        if args.dry_run:
            try:
                version = client.fetch_item(args.key).get("version")
            except ZoteroError:
                version = 0
        return client.patch_item(args.key, patch_data, version=version, dry_run=args.dry_run)

    if cmd in ("add-tags", "remove-tags"):
        current = client.fetch_item(args.key)
        existing_tags: list[dict[str, Any]] = list(current.get("data", {}).get("tags", []))
        if cmd == "add-tags":
            seen = {t.get("tag") for t in existing_tags if isinstance(t, dict)}
            merged = list(existing_tags)
            for tag in args.tag:
                if tag not in seen:
                    merged.append({"tag": tag})
                    seen.add(tag)
            new_tags = merged
        else:
            to_remove = set(args.tag)
            new_tags = [t for t in existing_tags if not (isinstance(t, dict) and t.get("tag") in to_remove)]
        return client.patch_item(
            args.key,
            {"tags": new_tags},
            version=current.get("version"),
            dry_run=args.dry_run,
        )

    if cmd == "set-collections":
        if not args.add and not args.remove:
            raise ZoteroError("Pass at least one --add or --remove collection")
        current = client.fetch_item(args.key)
        existing_cols: list[str] = list(current.get("data", {}).get("collections", []))
        add_keys = resolve_collection_selectors(client, args.add, dry_run=args.dry_run)
        remove_keys = set(resolve_collection_selectors(client, args.remove, dry_run=args.dry_run))
        merged_cols = [c for c in existing_cols if c not in remove_keys]
        for key in add_keys:
            if key not in merged_cols:
                merged_cols.append(key)
        return client.patch_item(
            args.key,
            {"collections": merged_cols},
            version=current.get("version"),
            dry_run=args.dry_run,
        )

    if cmd == "upload-attachment":
        collections = resolve_collection_selectors(client, args.collection, dry_run=args.dry_run)
        return client.upload_file_attachment(
            file_path=Path(args.file).expanduser().resolve(),
            parent_key=args.parent,
            title=args.title,
            content_type=args.content_type,
            tags=args.tag,
            collections=collections,
            dry_run=args.dry_run,
        )

    if cmd == "trash-item":
        if args.key != args.confirm_key:
            raise ZoteroError("--confirm-key must exactly match --key")
        version = None
        if args.dry_run:
            try:
                version = client.fetch_item(args.key).get("version")
            except ZoteroError:
                version = 0
        return client.patch_item(args.key, {"deleted": 1}, version=version, dry_run=args.dry_run)

    raise ZoteroError(f"Unknown command: {cmd}")


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    try:
        result = run_command(args)
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0
    except ZoteroError as exc:
        err = {"ok": False, "error": str(exc)}
        if exc.status is not None:
            err["status"] = exc.status
        print(json.dumps(err, ensure_ascii=False, indent=2), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
