from __future__ import annotations

import argparse
import importlib.metadata
import os
import socket
import subprocess
import sys
import time
import tomllib
import urllib.request
import webbrowser
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def bootstrap() -> None:
    if not (3, 12) <= sys.version_info[:2] < (3, 15):
        raise RuntimeError("Use Python 3.12, 3.13 or 3.14. Python 3.12 is the primary target.")
    dependencies = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"][
        "dependencies"
    ]
    install = False
    for requirement in dependencies:
        name, expected = requirement.split("==")
        try:
            install |= importlib.metadata.version(name) != expected
        except importlib.metadata.PackageNotFoundError:
            install = True
    if not install:
        return
    if sys.prefix == sys.base_prefix:
        environment = ROOT / ".venv"
        interpreter = environment / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        if not interpreter.exists():
            subprocess.run([sys.executable, "-m", "venv", str(environment)], check=True)
    else:
        interpreter = Path(sys.executable)
    print("Installing project dependencies…", flush=True)
    subprocess.run(
        [str(interpreter), "-m", "pip", "install", "-r", str(ROOT / "requirements.lock")],
        check=True,
    )
    raise SystemExit(
        subprocess.call([str(interpreter), str(ROOT / "run.py"), *sys.argv[1:]], cwd=ROOT)
    )


def main() -> int:
    parser = argparse.ArgumentParser(description="Office Climate Monitor")
    parser.add_argument("--check", action="store_true")
    parser.add_argument("--cloud", action="store_true")
    parser.add_argument("--quick", action="store_true")
    parser.add_argument("--credentials", default="")
    parser.add_argument("--workspace", default=str(ROOT / "workspace"))
    parser.add_argument("--port", type=int, default=8501)
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    os.chdir(ROOT)
    bootstrap()
    if args.credentials:
        os.environ["GOOGLE_APPLICATION_CREDENTIALS"] = args.credentials.strip().strip('"')
    os.environ["OFFICE_CLIMATE_WORKSPACE"] = str(Path(args.workspace).resolve())
    if args.check or args.cloud:
        command = [sys.executable, "-m", "office_climate", "check", "--workspace", args.workspace]
        if args.cloud:
            command.append("--cloud")
        if args.quick:
            command.append("--quick")
        return subprocess.call(command, cwd=ROOT)
    if not 1024 <= args.port <= 65535:
        raise ValueError("Choose a port between 1024 and 65535.")
    with socket.socket() as probe:
        try:
            probe.bind(("127.0.0.1", args.port))
        except OSError as error:
            raise ValueError(f"Port {args.port} is in use. Choose another with --port.") from error
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "streamlit",
            "run",
            str(ROOT / "app.py"),
            "--server.port",
            str(args.port),
        ],
        cwd=ROOT,
    )
    try:
        if not args.no_browser:
            url = f"http://127.0.0.1:{args.port}"
            for _ in range(60):
                if process.poll() is not None:
                    break
                try:
                    with urllib.request.urlopen(url + "/_stcore/health", timeout=0.5) as response:
                        if response.status == 200:
                            webbrowser.open(url)
                            break
                except OSError:
                    time.sleep(0.25)
        return process.wait()
    except KeyboardInterrupt:
        return 0
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except (ValueError, RuntimeError, subprocess.CalledProcessError) as error:
        print(str(error))
        raise SystemExit(1) from None
