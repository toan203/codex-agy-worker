#!/usr/bin/env python3
import os
import sys


def main() -> int:
    args = sys.argv[1:]
    if args == ["--version"]:
        print(os.environ.get("FAKE_AGY_VERSION", "1.1.1"))
        return 0
    if args == ["--help"]:
        print("--print --print-timeout --model --mode --sandbox --add-dir")
        return 0
    if args == ["models"]:
        print(os.environ.get("FAKE_AGY_MODELS", "Gemini 3.5 Flash (High)"))
        return 0
    print("unsupported fake invocation", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
