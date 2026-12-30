"""Close an organization whose contract ended: count, hand everything over, delete everything.

    cd backend && python scripts/close_organization.py --organization-id <uuid>
    cd backend && python scripts/close_organization.py --organization-id <uuid> --export <file.zip>
    cd backend && python scripts/close_organization.py --organization-id <uuid> --delete \\
        --confirm-name "<exact name>" (--export-file <file.zip> | --skip-export)

Without ``--export`` or ``--delete`` it is a simulation: it prints the rows per table, the files, their
size and what would stop the deletion, and writes nothing. ``--export`` writes the zip for the client.
``--delete`` cannot be undone: it needs the organization's exact name and an export whose hashes match and
that covers every current document, or an explicit ``--skip-export``. If storage or Qdrant fails it stops
before deleting any row; run the same command again to go on.

It works through the system database session (no row-level security), so it is for an operator to run by
hand, with the environment of the worker (DATABASE_URL or DATABASE_SYSTEM_URL, the storage and QDRANT_URL),
never from the API or a scheduled job. Prints one JSON line; exit status 1 when it stopped, with the code
and what to do. The zip holds the client's data: keep it encrypted and out of the repository.
Guide: docs/CIERRE_DE_CLIENTE.md.
"""

import argparse
import json
import sys
import uuid
from pathlib import Path

from sqlalchemy.exc import SQLAlchemyError

from app import offboarding


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--organization-id", type=uuid.UUID, required=True)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--export", type=Path, metavar="FILE.zip", help="write everything to this new zip")
    mode.add_argument("--delete", action="store_true", help="delete the organization for good")
    parser.add_argument("--confirm-name", help="with --delete: the organization's exact name")
    proof = parser.add_mutually_exclusive_group()
    proof.add_argument("--export-file", type=Path, help="with --delete: the export already handed over")
    proof.add_argument("--skip-export", action="store_true", help="with --delete: go on without an export")
    args = parser.parse_args(argv)
    if args.delete and args.confirm_name is None:
        parser.error("--delete needs --confirm-name")
    if not args.delete and (args.confirm_name is not None or args.export_file or args.skip_export):
        parser.error("--confirm-name, --export-file and --skip-export go with --delete")
    try:
        if args.export:
            report = offboarding.export_organization(args.organization_id, args.export)
        elif args.delete:
            report = offboarding.close_organization(
                args.organization_id, confirm_name=args.confirm_name, export_file=args.export_file,
                skip_export=args.skip_export,
            )
        else:
            report = offboarding.describe(args.organization_id)
    except offboarding.CloseError as exc:
        print(json.dumps({"error": exc.code, "message": exc.message, **exc.details}, ensure_ascii=False))
        return 1
    except SQLAlchemyError as exc:  # its text can carry values from a row: only the class is printed
        print(json.dumps({"error": "DATABASE_ERROR", "type": type(exc).__name__,
                          "message": "La base de datos falló y la transacción en curso se revirtió: repita el comando."},
                         ensure_ascii=False))
        return 1
    print(json.dumps(report, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    sys.exit(main())
