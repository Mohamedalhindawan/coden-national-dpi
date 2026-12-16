"""Check a pinned Codex App Server in a disposable offline sandbox, without a turn."""

import argparse
import hashlib
import json
import os
import re
import selectors
import stat
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path

from . import project
from .review_queue import unique_fields


def _invalid_number(_):
    raise ValueError("nonfinite number")


def replies(source, deadline, limit=524288):
    """Bound both total stdout and the time spent waiting for JSONL frames."""
    buf = b""
    with selectors.DefaultSelector() as selector:
        selector.register(source, selectors.EVENT_READ)
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not selector.select(remaining):
                raise TimeoutError
            data = os.read(source.fileno(), min(limit + 1, 65536))
            if not data or len(data) > limit:
                raise ValueError("incomplete or oversized response")
            limit -= len(data)
            buf += data
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                obj = json.loads(line.decode("utf-8"), object_pairs_hook=unique_fields,
                                 parse_constant=_invalid_number)
                if not isinstance(obj, dict) or not obj:
                    raise ValueError("invalid message")
                yield obj


def _visible_model(row):
    """Require the stable v2 model fields and respect includeHidden=False."""
    if (not isinstance(row, dict) or row.get("hidden") is not False
            or not isinstance(row.get("isDefault"), bool)
            or not isinstance(row.get("description"), str)
            or not isinstance(row.get("displayName"), str)):
        return False
    for field in ("id", "model", "defaultReasoningEffort"):
        if not isinstance(row.get(field), str) or not row[field]:
            return False
    efforts = row.get("supportedReasoningEfforts")
    return isinstance(efforts, list) and all(
        isinstance(option, dict) and isinstance(option.get("description"), str)
        and isinstance(option.get("reasoningEffort"), str) and option["reasoningEffort"]
        for option in efforts
    )


def exchange(sink, messages):
    """Fixed metadata requests only. Never answer a server request for action."""
    def send(packet):
        sink.write(json.dumps(packet).encode() + b"\n")
        sink.flush()

    def request(number, method, params):
        send({"id": number, "method": method, "params": params})
        for _ in range(17):
            msg = next(messages, None)
            if msg is None:
                break
            if "method" in msg and "id" not in msg:
                continue
            if ("method" in msg or "error" in msg or type(msg.get("id")) is not int
                    or msg["id"] != number or not isinstance(msg.get("result"), dict)):
                break
            return msg["result"]
        raise ValueError("invalid response sequence")

    info = request(1, "initialize", {"clientInfo": {"name": "coden_probe", "version": "1.0.0"}})
    if (info.get("platformFamily") != "unix" or info.get("platformOs") != "linux"
            or info.get("codexHome") != "/private/codex" or not isinstance(info.get("userAgent"), str)):
        raise ValueError("unexpected initialization")
    send({"method": "initialized"})
    account = request(2, "account/read", {"refreshToken": False})
    if (account.get("account") is not None or account.get("userId") is not None
            or account.get("requiresOpenaiAuth") is not True):
        raise ValueError("expected unauthenticated home")
    catalog = request(3, "model/list", {"includeHidden": False, "limit": 30})
    rows = catalog.get("data")
    cursor = catalog.get("nextCursor")
    if cursor is not None and not isinstance(cursor, str):
        raise ValueError("invalid page cursor")
    if not isinstance(rows, list) or not 1 <= len(rows) <= 30:
        raise ValueError("missing model metadata")
    ids = set()
    for row in rows:
        if not _visible_model(row) or row["id"] in ids:
            raise ValueError("invalid model metadata")
        ids.add(row["id"])
    return {
        "status": "offline_handshake_verified", "listed_models": len(rows),
        "more_pages": cursor is not None,
        "authenticated": False, "entitlement_verified": False,
        "execution_authorized": False, "release_authorized": False,
    }


def _command(fd):
    # Reuse the project sandbox. The only extra host input is the open, checked binary.
    return [
        *project.sandbox_args(), "--ro-bind-fd", str(fd), "/bin/codex",
        "--proc", "/proc", "--dev", "/dev",
        "--size", "16777216", "--tmpfs", "/tmp",
        "--size", "33554432", "--tmpfs", "/private",
        "--dir", "/private/home", "--dir", "/private/codex", "--dir", "/private/empty",
        "--setenv", "PATH", "/bin", "--setenv", "HOME", "/private/home",
        "--setenv", "CODEX_HOME", "/private/codex", "--chdir", "/private/empty",
        "--remount-ro", "/", "/usr/bin/prlimit", "--cpu=5", "--nofile=128",
        "--fsize=16777216", "--", "/bin/codex", "app-server", "--listen", "stdio://",
    ]


def check(binary, pin):
    """Use a separately trusted SHA-256 pin. No host execution fallback."""
    if not re.fullmatch("[0-9a-f]{64}", pin) or not binary.is_absolute():
        raise ValueError("absolute binary path and SHA-256 required")
    with os.fdopen(os.open(binary, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as source:
        fd = source.fileno()
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or not 0 < info.st_size <= 512 * 1024 * 1024
                or info.st_mode & 0o6022 or not info.st_mode & 0o111):
            raise ValueError("unsupported binary")
        if hashlib.file_digest(source, "sha256").hexdigest() != pin:
            raise ValueError("binary digest mismatch")
        deadline = time.monotonic() + 16
        with subprocess.Popen(
            _command(fd), env={}, pass_fds=(fd,), stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        ) as process:
            try:
                with closing(replies(process.stdout, deadline)) as frames:
                    result = exchange(process.stdin, frames)
                process.stdin.close()
                if process.wait(timeout=max(0, deadline - time.monotonic())) != 0:
                    raise ValueError("unclean server shutdown")
            finally:
                if process.poll() is None:
                    process.kill()
    return {**result, "binary_sha256": pin}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binary", type=Path, required=True)
    parser.add_argument("--sha256", required=True, help="Independently trusted CLI binary digest")
    args = parser.parse_args(argv)
    try:
        result = check(args.binary, args.sha256)
    except (OSError, RuntimeError, ValueError, RecursionError, subprocess.SubprocessError):
        print("Codex offline preflight unavailable", file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
