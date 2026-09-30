"""Command-line entry point: `stocksync <command>`."""

from __future__ import annotations

import argparse
import os
import signal
import smtplib
import sys
import threading
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from types import FrameType

from stocksync import logs
from stocksync.baselinker import BaseLinkerClient, BaseLinkerError, TransportError, fetch_snapshot
from stocksync.catalogues import CatalogueStore
from stocksync.config import SupplierConfig, load_supplier_configs
from stocksync.ingest import IngestReport, build_sources, collect
from stocksync.mailer import SmtpSettings, build_message, send
from stocksync.policy import Policy, load_policy
from stocksync.report import build_report, render
from stocksync.retention import clean
from stocksync.run import RunResult, RunStatus, execute_run, local_now
from stocksync.run_files import text_summary, write_run_files
from stocksync.service import ServiceActions, serve
from stocksync.settings import BaseLinkerSettings, Paths, SettingsError, imap_from_env
from stocksync.sources.base import Source
from stocksync.sources.folder import FolderInbox
from stocksync.sources.imap import ImapMailbox

EXIT_CODES = {RunStatus.COMPLETED: 0, RunStatus.PARTIAL: 3, RunStatus.ABORTED: 4}


@dataclass
class App:
    """Everything a command needs, built once from the environment."""

    paths: Paths
    policy: Policy
    configs: dict[str, SupplierConfig]
    store: CatalogueStore

    @classmethod
    def from_env(cls) -> App:
        paths = Paths.from_env()
        return cls(
            paths=paths,
            policy=load_policy(paths.policy),
            configs=load_supplier_configs(paths.suppliers),
            store=CatalogueStore(paths.data),
        )

    def all_sources(self) -> list[Source]:
        return build_sources(
            self.configs,
            self.store,
            imap=imap_from_env(),
            inbox_settle_seconds=self.policy.ingest.inbox_settle_seconds,
        )

    def push_sources(self) -> list[Source]:
        """Sources that deliver on their own: the mailbox and the inbox."""
        return [s for s in self.all_sources() if isinstance(s, ImapMailbox | FolderInbox)]

    def client(self, settings: BaseLinkerSettings) -> BaseLinkerClient:
        return BaseLinkerClient(settings.token, settings.url, retry=self.policy.api.retry_policy())

    def clean(self) -> None:
        """Delete run artefacts older than the retention policy allows."""
        clean(self.store, self.configs, self.policy.retention, local_now())


def check_api(app: App) -> int:
    """Verify credentials, catalogue and warehouse, and count the products."""
    settings = BaseLinkerSettings.from_env()
    client = app.client(settings)
    inventories = {inv.inventory_id: inv for inv in client.get_inventories()}
    inventory = inventories.get(settings.inventory_id)
    if inventory is None:
        print(f"inventory {settings.inventory_id} not found; available: {sorted(inventories)}")
        return 1
    if settings.warehouse_id not in inventory.warehouses:
        print(f"warehouse {settings.warehouse_id!r} not in inventory: {inventory.warehouses}")
        return 1
    snapshot = fetch_snapshot(client, settings.inventory_id, settings.warehouse_id)
    print(
        f"OK: inventory {inventory.inventory_id} ({inventory.name!r}), "
        f"warehouse {settings.warehouse_id}, {len(snapshot.stock)} products, "
        f"{len(snapshot.index.by_ean)} with an EAN"
    )
    return 0


def print_intake(report: IngestReport, *, verbose: bool = False) -> None:
    """One summary line; details only for what went wrong (all of it with `verbose`)."""
    if verbose:
        for stored in report.accepted:
            print(f"accepted   {stored.supplier_id:<12} {stored.original_name}  ({stored.origin})")
        for supplier_id in report.confirmed:
            print(f"unchanged  {supplier_id}")
    for rejected in report.rejected:
        print(f"rejected   {rejected.original_name}  ({rejected.origin}): {rejected.reason}")
    for source, error in report.source_errors.items():
        print(f"error      {source}: {error}")
    for note in report.notes:
        print(f"note       {note}")
    new = sorted({s.supplier_id for s in report.accepted})
    print(
        f"catalogues: {len(report.accepted)} new ({', '.join(new) or '-'}), "
        f"{len(report.confirmed)} unchanged, {len(report.rejected)} rejected, "
        f"{len(report.source_errors)} source error(s)"
    )


def fetch(app: App) -> int:
    """Collect catalogues from every source into the archive and print what happened."""
    report = collect(app.all_sources(), app.configs, app.store)
    app.clean()
    print_intake(report, verbose=True)
    return 1 if report.source_errors else 0


def run_once(app: App, *, apply: bool, sources: list[Source] | None) -> RunResult:
    settings = BaseLinkerSettings.from_env()
    result = execute_run(
        configs=app.configs,
        store=app.store,
        client=app.client(settings),
        settings=settings,
        policy=app.policy,
        sources=sources,
        apply=apply,
    )
    folder = write_run_files(result, app.paths.data / "reports")
    app.clean()
    if result.ingest:
        print_intake(result.ingest)
    print(text_summary(result))
    print(f"report files: {folder}")
    deliver_report(app, result, folder)
    return result


def deliver_report(app: App, result: RunResult, folder: Path) -> None:
    """Write the report next to the run files and e-mail it if configured."""
    names = {sid: config.name or sid for sid, config in app.configs.items()}
    report = build_report(result, app.policy.report, names)
    text, html = render(report)
    (folder / "report.txt").write_text(text, encoding="utf-8")
    (folder / "report.html").write_text(html, encoding="utf-8")
    problems = folder / "sprawy.xlsx"
    if report.problem_count:
        report.write_problems_xlsx(problems)

    policy = app.policy.report
    if result.dry_run and not policy.email_dry_runs:
        return
    if policy.email_on == "attention" and not report.problem_count:
        return
    smtp = SmtpSettings.from_env()
    if smtp is None:
        print("report e-mail: SMTP_HOST not set, report saved to files only")
        return
    attachments = [problems] if report.problem_count else []
    message = build_message(smtp, report.subject, text, html, attachments)
    try:
        send(smtp, message)
    except (OSError, smtplib.SMTPException) as exc:
        logs.get_logger().error("report.email_failed", error=f"{type(exc).__name__}: {exc}")
        print(f"report e-mail FAILED: {type(exc).__name__} (report saved in {folder})")
        return
    print(f"report e-mailed to {', '.join(smtp.recipients)}")


def serve_forever(app: App, *, apply: bool) -> int:
    stop = threading.Event()

    def request_stop(signum: int, frame: FrameType | None) -> None:
        stop.set()

    signal.signal(signal.SIGTERM, request_stop)
    signal.signal(signal.SIGINT, request_stop)

    def poll() -> int:
        report = collect(app.push_sources(), app.configs, app.store)
        if report.accepted or report.rejected:
            print_intake(report)
        return len(report.accepted)

    actions = ServiceActions(
        full_run=lambda: run_once(app, apply=apply, sources=app.all_sources()),
        poll=poll,
        run_archive=lambda: run_once(app, apply=apply, sources=None),
    )
    mode = "APPLY" if apply else "DRY RUN (nothing is sent; use --apply)"
    print(f"stocksync serve: {mode}; full run at {', '.join(app.policy.service.run_at)}, "
          f"mailbox/inbox every {app.policy.service.poll_minutes:g} min")  # fmt: skip
    serve(actions, app.policy.service, stop=stop)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="stocksync", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check-api", help="verify BaseLinker access and the configured catalogue")
    commands.add_parser("fetch", help="collect supplier catalogues into the archive")
    run = commands.add_parser("run", help="collect, plan and (with --apply) send stock")
    run.add_argument("--apply", action="store_true", help="send the changes (default: dry run)")
    run.add_argument("--no-fetch", action="store_true", help="use the archive as it is")
    service = commands.add_parser("serve", help="run on schedule and react to new files")
    service.add_argument("--apply", action="store_true", help="send changes (default: dry run)")
    args = parser.parse_args(argv)

    try:
        app = App.from_env()
        logs.configure(
            logs.secrets_from_env(os.environ),
            console=not sys.stderr.isatty(),
            log_dir=app.paths.data / "logs",
            keep_days=app.policy.retention.logs_days,
        )
        if args.command == "check-api":
            return check_api(app)
        if args.command == "fetch":
            return fetch(app)
        if args.command == "run":
            sources = None if args.no_fetch else app.all_sources()
            return EXIT_CODES[run_once(app, apply=args.apply, sources=sources).status]
        if args.command == "serve":
            return serve_forever(app, apply=args.apply)
    except SettingsError as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return 2
    except (BaseLinkerError, TransportError) as exc:
        print(f"BaseLinker API error: {exc}", file=sys.stderr)
        return 1
    return 2


if __name__ == "__main__":
    sys.exit(main())
