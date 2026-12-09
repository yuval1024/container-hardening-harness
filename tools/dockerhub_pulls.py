#!/usr/bin/env python3
"""Print Docker Hub pull counts for repositories.

Live mode asks the public Docker Hub API, one repository per request:

    https://hub.docker.com/v2/repositories/<namespace>/<name>/

Requests are sequential, at most one per second, with one retry on a transient error.
The standard ``HTTPS_PROXY`` environment variable is honoured (urllib default).

Snapshot mode (``--snapshot data/dockerhub-pulls-2026-01.csv``) answers offline from a
``rank,repository,pull_count`` CSV and makes no network request.

Repositories are given as arguments (``nginx``, ``library/nginx``, ``prom/prometheus:v3.13.0``)
or read from the upstream references in ``catalog.yaml`` with ``--catalog``. References to
other registries (for example ``gcr.io/...``) are reported and skipped.
"""

from __future__ import annotations

import argparse
import csv
import json
import re
import sys
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CATALOG = REPO_ROOT / "catalog.yaml"
API_URL = "https://hub.docker.com/v2/repositories/{repository}/"
USER_AGENT = "safecontainers-tools/1.0 (dockerhub_pulls.py)"
MIN_INTERVAL = 1.0   # seconds between requests
RETRY_PAUSE = 5.0    # seconds before the single retry
TIMEOUT = 20         # seconds per request
DOCKER_HUB_HOSTS = ("docker.io", "index.docker.io", "registry-1.docker.io")


class LookupFailed(Exception):
    """The repository could not be looked up; the message says why."""


def normalise(ref: str) -> str | None:
    """Turn an image reference into ``namespace/name``; None when it is not on Docker Hub."""
    ref = ref.strip().split("@")[0]
    head, sep, tail = ref.rpartition(":")
    if sep and "/" not in tail:
        ref = head
    parts = ref.split("/")
    first = parts[0]
    if len(parts) > 1 and ("." in first or ":" in first or first == "localhost"):
        if first not in DOCKER_HUB_HOSTS:
            return None
        parts = parts[1:]
    if len(parts) == 1:
        parts = ["library", parts[0]]
    if len(parts) != 2 or not all(re.fullmatch(r"[A-Za-z0-9._-]+", p) for p in parts):
        return None
    return "/".join(parts)


def catalog_refs(path: Path) -> list[str]:
    """Upstream image references listed in a catalog.yaml written by tools/catalog.py."""
    refs: list[str] = []
    for line in path.read_text().splitlines():
        m = re.match(r"\s*(?:- )?upstream_image:\s*(\S.*)$", line)
        if not m or m.group(1) == "null":
            continue
        value = m.group(1).strip()
        refs.append(json.loads(value) if value.startswith('"') else value)
    return refs


def load_snapshot(path: Path) -> dict[str, tuple[int, int]]:
    """Read a ``rank,repository,pull_count`` CSV into {repository: (rank, pull_count)}."""
    with path.open(newline="", encoding="utf-8") as fh:
        return {row["repository"]: (int(row["rank"]), int(row["pull_count"]))
                for row in csv.DictReader(fh)}


def fetch_pull_count(repository: str, *, opener: Callable | None = None,
                     sleep: Callable[[float], None] | None = None) -> int:
    """Return the current pull count of one repository. Retries once on a transient error.

    ``opener`` defaults to ``urllib.request.urlopen`` and ``sleep`` to ``time.sleep``.
    """
    opener = opener or urllib.request.urlopen
    sleep = sleep or time.sleep
    request = urllib.request.Request(
        API_URL.format(repository=repository),
        headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    last_error = ""
    for attempt in (1, 2):
        try:
            with opener(request, timeout=TIMEOUT) as response:
                return int(json.load(response)["pull_count"])
        except urllib.error.HTTPError as exc:
            if exc.code == 404:
                raise LookupFailed("not found on Docker Hub") from exc
            last_error = f"HTTP {exc.code}"
            if exc.code != 429 and exc.code < 500:
                break
        except (urllib.error.URLError, TimeoutError) as exc:
            last_error = f"network error: {getattr(exc, 'reason', exc)}"
        except (KeyError, TypeError, ValueError) as exc:
            raise LookupFailed("unexpected API response") from exc
        if attempt == 1:
            sleep(RETRY_PAUSE)
    raise LookupFailed(last_error)


def live_rows(repositories: list[str], *, opener: Callable | None = None,
              sleep: Callable[[float], None] | None = None) -> tuple[list[tuple[str, str]], bool]:
    """Look up each repository in turn. Returns (rows, all_ok)."""
    sleep = sleep or time.sleep
    rows: list[tuple[str, str]] = []
    ok = True
    for index, repository in enumerate(repositories):
        if index:
            sleep(MIN_INTERVAL)
        try:
            rows.append((repository, str(fetch_pull_count(repository, opener=opener,
                                                          sleep=sleep))))
        except LookupFailed as exc:
            ok = False
            rows.append((repository, f"error: {exc}"))
    return rows, ok


def snapshot_rows(repositories: list[str], snapshot: dict[str, tuple[int, int]]
                  ) -> list[tuple[str, str, str]]:
    rows = []
    for repository in repositories:
        if repository in snapshot:
            rank, pulls = snapshot[repository]
            rows.append((repository, str(rank), str(pulls)))
        else:
            rows.append((repository, "-", "not in snapshot"))
    return rows


def format_rows(header: tuple[str, ...], rows: list[tuple[str, ...]]) -> str:
    table = [header, *rows]
    widths = [max(len(row[i]) for row in table) for i in range(len(header))]
    lines = ["  ".join(cell.ljust(width) for cell, width in zip(row, widths, strict=True))
             for row in table]
    return "\n".join(line.rstrip() for line in lines) + "\n"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    parser.add_argument("repositories", nargs="*", metavar="repository",
                        help="Docker Hub repository or image reference")
    parser.add_argument("--catalog", nargs="?", const=DEFAULT_CATALOG, type=Path,
                        metavar="PATH", help="also read upstream references from catalog.yaml "
                                             "(default path: <repo>/catalog.yaml)")
    parser.add_argument("--snapshot", type=Path, metavar="CSV",
                        help="answer offline from a rank,repository,pull_count CSV")
    args = parser.parse_args(argv)

    refs = list(args.repositories)
    if args.catalog:
        refs += catalog_refs(args.catalog)
    if not refs:
        parser.error("give at least one repository, or --catalog")

    repositories: list[str] = []
    for ref in refs:
        repository = normalise(ref)
        if repository is None:
            print(f"skipped {ref}: not a Docker Hub repository", file=sys.stderr)
        elif repository not in repositories:
            repositories.append(repository)

    if args.snapshot:
        rows = snapshot_rows(repositories, load_snapshot(args.snapshot))
        sys.stdout.write(format_rows(("repository", "rank", "pull_count"), rows))
        return 0

    live, ok = live_rows(repositories)
    sys.stdout.write(format_rows(("repository", "pull_count"), live))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
