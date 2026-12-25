"""Build the optional YubaLANG native acceleration extension on demand."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from lang import native


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description=(
            "Build the optional native acceleration extension for the "
            "current Python interpreter."
        )
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="rebuild even when a matching cached extension exists",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="only report whether the extension is already built",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="emit a machine-readable status object",
    )
    options = parser.parse_args(argv)
    if options.check:
        path = Path(native.extension_path())
        available = path.is_file()
        if options.json:
            print(
                json.dumps(
                    {
                        "available": available,
                        "path": str(path),
                        "status": native.status(),
                    },
                    indent=2,
                )
            )
        else:
            print(
                f"Native extension is available: {path}"
                if available
                else f"Native extension is not built: {path}"
            )
        return 0 if available else 1
    try:
        path = native.build(force=options.force)
    except Exception as error:
        if options.json:
            print(json.dumps({"built": False, "error": str(error)}, indent=2))
        else:
            print(f"build_native: {error}", file=sys.stderr)
        return 1
    if options.json:
        print(json.dumps({"built": True, "path": str(path)}, indent=2))
    else:
        print(f"Built native extension: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
