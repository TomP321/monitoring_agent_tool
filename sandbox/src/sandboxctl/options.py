"""Typed command-line namespaces."""

from __future__ import annotations

import argparse


class SnapshotOptions(argparse.Namespace):
    """Arguments for the snapshot commands."""

    dry_run: bool


class BuildOptions(argparse.Namespace):
    """Arguments for the build commands."""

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
    """Arguments for the audit commands."""

    image: str
    platform: str | None
    deny: list[str] | None


class DirectoryOptions(argparse.Namespace):
    """Arguments for the directory commands."""

    dir: str


class InitOptions(argparse.Namespace):
    """Arguments for the init commands."""

    dir: str
    domain: str | None
    local: bool
    email: str | None
    image: str | None
    cuda: bool
    headless: bool
    name: str | None
    gpu: bool
    local_ca: bool
    staging: bool
    resolution: str | None
    tz: str | None
    http_port: int | None
    https_port: int | None
    bind: str | None
    claude: str | None
    codex: str | None
    start: bool
    no_start: bool
    force: bool


class LoginOptions(argparse.Namespace):
    """Arguments for the login commands."""

    dir: str
    agent: str | None
    method: str | None
    status: bool


class KeyOptions(argparse.Namespace):
    """Arguments for the key commands."""

    dir: str
    action: str
    name: str | None
    value: str | None
    rotate: bool
    show: bool


class ConnectOptions(argparse.Namespace):
    """Arguments for the connect commands."""

    dir: str
    key: str | None
    show: bool


class UpgradeOptions(argparse.Namespace):
    """Arguments for the upgrade commands."""

    dir: str
    image: str | None


class RemoveOptions(argparse.Namespace):
    """Arguments for the remove commands."""

    dir: str
    yes: bool


class LogsOptions(argparse.Namespace):
    """Arguments for the logs commands."""

    dir: str
    service: list[str]
    follow: bool
    tail: int


class TestOptions(argparse.Namespace):
    """Arguments for the test commands."""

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
