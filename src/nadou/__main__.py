import sys

from nadou.admin.create_admin import CreateAdminCommand
from nadou.admin.indexing import IndexRunCommand
from nadou.review import ReviewExportCommand


class DemoCommand:
    @staticmethod
    def run() -> int:
        from alembic import command
        from alembic.config import Config

        from nadou.config import get_settings
        from nadou.db import Database
        from nadou.text import RecordAge

        settings = get_settings()
        if not settings.allow_dev_seed or settings.app_env not in {"local", "test"}:
            print("Refusing to seed demo data. Set NADOU_ALLOW_DEV_SEED=1 for a local database.")
            return 2
        command.upgrade(Config("alembic.ini"), "head")
        from datetime import datetime

        from nadou.admin.demo_data import DemoData

        database = Database(settings.database_url)
        session = database.session()
        now = datetime.now(RecordAge.TZ)
        try:
            if not settings.demo_data:
                DemoData.ensure_admin(session, now)
                session.commit()
                print("Demo business rows were not loaded for this data source")
                return 0
            if DemoData.already_loaded(session):
                print("demo data already present")
                return 0
            DemoData.load(session, now)
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()
            database.engine.dispose()
        print("demo admin ready")
        return 0


class NadouCommand:
    @staticmethod
    def main(argv: list[str] | None = None) -> None:
        args = list(sys.argv[1:] if argv is None else argv)
        if args[:1] == ["query-retention"]:
            from nadou.query_retention import run

            raise SystemExit(run(args[1:]))
        if args[:1] == ["xpay-reconcile"]:
            from nadou.payments.xpay_reconcile import run

            raise SystemExit(run(args[1:]))
        if args[:1] == ["public-example-permit"]:
            from nadou.public_example_permit import run

            raise SystemExit(run(args[1:]))
        if args[:1] == ["publish-reviewed-summary"]:
            from nadou.summary_source import run

            raise SystemExit(run(args[1:]))
        if args[:1] == ["backup-upload"]:
            from nadou.v3.backup_upload import run as backup_upload

            raise SystemExit(backup_upload(args[1:]))
        if args[:1] == ["v3-w3-import"]:
            from nadou.v3.w3_import import run_import

            raise SystemExit(run_import(args[1:]))
        if args[:1] == ["v3-fill-empty-frames"]:
            from nadou.v3.fill_frames import run_fill

            raise SystemExit(run_fill(args[1:]))
        if args[:1] == ["v3-copy-frames"]:
            from nadou.v3.w3_import import run_copy

            raise SystemExit(run_copy(args[1:]))
        if args[:1] == ["v3-import-rights"]:
            from nadou.v3.w3_import import run_rights

            raise SystemExit(run_rights(args[1:]))
        if args[:1] == ["v3-convert-legacy"]:
            from nadou.v3.legacy_convert import run as convert_legacy

            raise SystemExit(convert_legacy(args[1:]))
        if args[:1] == ["v3-evidence-timeout"]:
            from nadou.v3.evidence_timeout import run as evidence_timeout

            raise SystemExit(evidence_timeout(args[1:]))
        if args[:1] == ["v3-close-unpaid"]:
            from nadou.v3.orders import run_close_unpaid

            raise SystemExit(run_close_unpaid(args[1:]))
        if args[:1] == ["v3-biz-notify"]:
            from nadou.v3.biz_notify import run as biz_notify

            raise SystemExit(biz_notify(args[1:]))
        if args[:1] == ["v3-recognize-cleanup"]:
            from nadou.v3.recognize_cleanup import run as recognize_cleanup

            raise SystemExit(recognize_cleanup(args[1:]))
        if args[:1] == ["v3-auto-verify"]:
            from nadou.v3.auto_verify import run as auto_verify

            raise SystemExit(auto_verify(args[1:]))
        if args[:1] == ["v3-scan-suspect"]:
            from nadou.v3.scan_suspect import run as scan_suspect

            raise SystemExit(scan_suspect(args[1:]))
        if args[:1] == ["w2-import"]:
            from nadou.w2_import import run

            raise SystemExit(run(args[1:]))
        if args[:1] == ["import-approved-hitlist"]:
            from nadou.hitlist import import_approved

            raise SystemExit(import_approved(args[1:]))
        if args == ["index-run"]:
            raise SystemExit(IndexRunCommand.run())
        if args == ["seed-demo"]:
            raise SystemExit(DemoCommand.run())
        if args == ["seed-acceptance"]:
            from nadou.acceptance_seed import run as seed_acceptance

            raise SystemExit(seed_acceptance())
        if args == ["export-review"]:
            raise SystemExit(ReviewExportCommand.run())
        if args[:1] == ["create-admin"]:
            raise SystemExit(CreateAdminCommand.run(args[1:]))
        raise SystemExit(
            "usage: python -m nadou index-run | python -m nadou seed-demo | "
            "python -m nadou export-review | python -m nadou query-retention [--apply] [--daily] | "
            "python -m nadou import-approved-hitlist --manifest CSV --workbook XLSX --task-id ID "
            "| python -m nadou w2-import [--source DIR] [--force] [--status] "
            "| python -m nadou v3-w3-import [--source DIR] [--full] "
            "| python -m nadou v3-w3-import --fill-empty-frames [--dry-run] "
            "| python -m nadou v3-w3-import --rewrite-frame-paths [--dry-run] "
            "[--limit N] [--log PATH] "
            "| python -m nadou v3-w3-import --rollback-frame-paths --log PATH "
            "| python -m nadou v3-fill-empty-frames [--source DIR] [--dry-run] "
            "| python -m nadou v3-copy-frames | python -m nadou v3-import-rights --titles FILE "
            "| python -m nadou v3-convert-legacy [--apply] "
            "| python -m nadou v3-evidence-timeout [--apply] "
            "| python -m nadou v3-close-unpaid [--limit N] [--json] "
            "| python -m nadou v3-biz-notify drain | python -m nadou v3-biz-notify daily "
            "| python -m nadou v3-recognize-cleanup [--apply] "
            "| python -m nadou v3-auto-verify [--limit N] [--dry-run] [--program NAME] "
            "[--concurrency N] [--source DIR] "
            "| python -m nadou v3-scan-suspect [--dry-run] [--scope kangxi|single-char|all] "
            "[--batch-size N] "
            "| python -m nadou create-admin USERNAME"
        )


if __name__ == "__main__":
    NadouCommand.main()
