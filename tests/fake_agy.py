#!/usr/bin/env python3
import os
import json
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
        stream = sys.stderr if os.environ.get("FAKE_AGY_HELP_STREAM") == "stderr" else sys.stdout
        flags = "--print --print-timeout --model --mode --sandbox --add-dir"
        if os.environ.get("FAKE_AGY_NO_EFFORT") != "1":
            flags += " --effort"
        print(flags, file=stream)
        return 0
    if args == ["models"]:
        print(os.environ.get("FAKE_AGY_MODELS", "Gemini 3.5 Flash (High)"))
        return 0
    changes = os.environ.get("FAKE_AGY_CHANGES")
    if changes is not None and "--print" in args:
        model = args[args.index("--model") + 1]
        failures = json.loads(os.environ.get("FAKE_AGY_FAILURES", "{}"))
        if model in failures:
            failure = failures[model]
            print(failure.get("stderr", "model unavailable"), file=sys.stderr)
            return int(failure.get("exit_code", 9))
        if model == os.environ.get("FAKE_AGY_FAIL_MODEL"):
            print("model unavailable", file=sys.stderr)
            return 9
        args_file = os.environ.get("FAKE_AGY_ARGS_FILE")
        if args_file:
            with open(args_file, "w", encoding="utf-8") as handle:
                json.dump(args, handle)
        for relative, content in json.loads(changes).items():
            path = os.path.abspath(relative)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(content)
        print(os.environ.get("FAKE_AGY_RESPONSE", "implemented"))
        return int(os.environ.get("FAKE_AGY_EXIT_CODE", "0"))
    print("unsupported fake invocation", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
