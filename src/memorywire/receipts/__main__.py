"""CLI: ``python -m memorywire.receipts verify|keygen``.

Exit codes: 0 ok, 1 findings with errors, 2 usage error.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from memorywire.receipts.signing import (
    default_key_path,
    generate_key,
    key_id,
    public_key_path_for,
    save_private_key,
)
from memorywire.receipts.verifier import verify_chain


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m memorywire.receipts")
    sub = parser.add_subparsers(dest="cmd")
    v = sub.add_parser("verify", help="verify a store against its receipts")
    v.add_argument("--store", required=True)
    v.add_argument("--receipts", required=True)
    v.add_argument("--pubkey", required=True)
    v.add_argument("--strict", action="store_true")
    v.add_argument("--json", action="store_true")
    k = sub.add_parser("keygen", help="generate an Ed25519 receipt signing key")
    k.add_argument("--out", default=None)
    k.add_argument("--force", action="store_true")
    try:
        args = parser.parse_args(argv)
    except SystemExit as exc:
        return 2 if exc.code else 0
    if args.cmd == "verify":
        for p in (args.store, args.receipts, args.pubkey):
            if not Path(p).exists():
                print(f"not found: {p}", file=sys.stderr)
                return 2
        report = verify_chain(args.store, args.receipts, args.pubkey, strict=args.strict)
        if args.json:
            print(json.dumps(report.to_dict(), indent=2))
        else:
            print(
                f"ok={report.ok} receipts={report.receipts_checked} "
                f"audit_rows={report.audit_rows_checked} prefix={report.unchained_prefix}"
            )
            for f in report.findings:
                print(f"{f.severity:7} {f.check} {f.code}: {f.detail}")
        return 0 if report.ok else 1
    if args.cmd == "keygen":
        out = Path(args.out) if args.out else default_key_path()
        key = generate_key()
        try:
            save_private_key(key, out, force=args.force)
        except FileExistsError:
            print(f"refusing to overwrite {out} (use --force)", file=sys.stderr)
            return 2
        print(f"private key: {out}")
        print(f"public key:  {public_key_path_for(out)}")
        print(f"key id:      {key_id(key)}")
        return 0
    parser.print_help(sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
