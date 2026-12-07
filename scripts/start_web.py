"""Windows checkout launcher: reuse a local venv, install only when needed."""
import argparse
import hashlib
import os
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
REQUIRED = ("psyche", "sounddevice", "webrtcvad", "faster_whisper", "piper", "cryptography")


def environment_fingerprint(root, python_version):
    content = (root / "pyproject.toml").read_bytes()
    return hashlib.sha256(content + python_version.encode("utf-8") + b"|voice").hexdigest()


def run(args, root=ROOT, *, check=True):
    return subprocess.run([str(x) for x in args], cwd=root, check=check)


def prepare_environment(root=ROOT, *, repair=False):
    if sys.platform != "win32":
        raise RuntimeError("This launcher requires Windows because Psyche uses DPAPI.")
    if sys.version_info[:2] not in {(3, 12), (3, 13)}:
        raise RuntimeError("Install Python 3.12 or 3.13 for Windows.")
    venv = root / ".venv"
    python = venv / "Scripts" / "python.exe"
    if not python.is_file():
        print("Creating the local Psyche environment...", flush=True)
        run([sys.executable, "-m", "venv", venv], root)
    version = subprocess.check_output(
        [str(python), "-c", "import sys; print('.'.join(map(str, sys.version_info[:2])))"],
        cwd=root, text=True,
    ).strip()
    if version not in {"3.12", "3.13"}:
        raise RuntimeError("Existing .venv must use Python 3.12 or 3.13; it was not overwritten.")
    stamp = venv / ".psyche-web-install"
    expected = environment_fingerprint(root, version)
    probe = "import importlib.util,sys; sys.exit(not all(importlib.util.find_spec(x) for x in " + repr(REQUIRED) + "))"
    # Check distributions/import discovery, not audio devices or models.
    available = run([python, "-c", probe], root, check=False).returncode == 0
    installed = stamp.is_file() and stamp.read_text(encoding="utf-8").strip() == expected
    if repair or not available or not installed:
        print("Installing Psyche and local voice dependencies. This may download packages.", flush=True)
        run([python, "-m", "pip", "install", "-e", ".[voice]"], root)
        run([python, "-c", probe], root)
        stamp.write_text(expected + "\n", encoding="utf-8")
    return python


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repair", action="store_true", help="Re-run dependency installation.")
    parser.add_argument("--check-only", action="store_true", help="Prepare dependencies without opening the workspace.")
    parser.add_argument("--bridge", action="store_true", help="Start the outbound-only private website bridge.")
    parser.add_argument("--configure", action="store_true", help="Replace DPAPI-protected bridge settings.")
    parser.add_argument("--no-browser", action="store_true", help="Do not open the private website after connecting.")
    parser.add_argument("--enable-workspace", action="store_true", help="Enable paired remote data access.")
    parser.add_argument("--show-pairing", action="store_true", help="Display the local workspace pairing key.")
    parser.add_argument("--disable-workspace", action="store_true", help="Disable remote data access.")
    args = parser.parse_args()
    if (args.configure or args.no_browser or args.enable_workspace or args.show_pairing or args.disable_workspace) and not args.bridge:
        parser.error("Bridge-specific options require --bridge")
    try:
        python = prepare_environment(repair=args.repair)
        if args.check_only:
            print("Local Python environment is ready. Hardware and provider connectivity are not tested.")
            return 0
        # The existing .env and config/local.yaml are loaded by Psyche, never
        # copied, replaced, printed or uploaded by this launcher.
        os.chdir(ROOT)
        command = ["bridge"] if args.bridge else ["web"]
        if args.configure:
            command.append("--configure")
        if args.no_browser:
            command.append("--no-browser")
        for flag, selected in (("--enable-workspace", args.enable_workspace),
                               ("--show-pairing", args.show_pairing), ("--disable-workspace", args.disable_workspace)):
            if selected:
                command.append(flag)
        return run([python, "-m", "psyche.cli", *command], check=False).returncode
    except (OSError, RuntimeError, subprocess.SubprocessError):
        print("Psyche setup failed. Check Python 3.12/3.13, network access for packages, and the local environment.",
              file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
