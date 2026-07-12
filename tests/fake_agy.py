#!/usr/bin/env python3
import os
import subprocess
import sys
import time


def main() -> int:
    args = sys.argv[1:]
    if args[:1] == ["__test__"]:
        mode = args[1]
        if mode == "split-output":
            print("answer", flush=True)
            print("diagnostic", file=sys.stderr, flush=True)
            return 0
        if mode == "empty-success":
            return 0
        if mode == "echo-args":
            print("\n".join(args[2:]))
            return 0
        if mode == "spawn-and-hang":
            subprocess.Popen([
                sys.executable,
                "-c",
                "import signal,time; signal.signal(signal.SIGTERM, signal.SIG_IGN); time.sleep(60)",
            ])
            print("started", flush=True)
            time.sleep(60)
            return 0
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
