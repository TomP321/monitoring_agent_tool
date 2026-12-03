"""Types of the argparse namespaces at the dispatch boundary.

Argparse supplies these attributes according to the selected subcommand.
The parser in cli.py is the sole producer.
"""

from __future__ import annotations

import argparse


class SnapshotOptions(argparse.Namespace):
    dry_run: bool


class BuildOptions(argparse.Namespace):
    tag: str
    push: bool
    tag_exact: bool
    only: str
    flavor: str
    platform: str | None
    no_3d: bool
    no_cache: bool
    no_audit: bool


class AuditOptions(argparse.Namespace):
    image: str
    platform: str | None
    deny: list[str] | None


class DirectoryOptions(argparse.Namespace):
    dir: str


class InitOptions(DirectoryOptions):
    domain: str | None
    local: bool
    email: str | None
    image: str
    cuda: bool
    headless: bool
    name: str | None
    gpu: bool
    local_ca: bool
    staging: bool
    resolution: str
    tz: str | None
    http_port: int | None
    https_port: int | None
    bind: str | None
    claude: str | None
    codex: str | None
    start: bool
    no_start: bool
    force: bool


class LoginOptions(DirectoryOptions):
    agent: str | None
    method: str | None
    status: bool


class KeyOptions(DirectoryOptions):
    action: str
    name: str | None
    value: str | None
    rotate: bool
    show: bool


class ConnectOptions(DirectoryOptions):
    key: str | None
    show: bool


class UpgradeOptions(DirectoryOptions):
    image: str | None


class RemoveOptions(DirectoryOptions):
    yes: bool


class LogsOptions(DirectoryOptions):
    service: list[str]
    follow: bool
    tail: int


class TestOptions(argparse.Namespace):
    dir: str | None
    url: str | None
    cacert: str | None
    agent: str | None
    model: str | None
    only: str | None
    jobs: int
    timeout: int
    quick: bool
    list: bool
