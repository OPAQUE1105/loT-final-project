"""Build the desktop subscriber using an isolated Windows Python environment."""
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent


def main():
    if sys.platform != "win32" or sys.version_info < (3, 10):
        sys.exit("Use Windows Python 3.10+ with Tk.")
    env = ROOT / "build" / "venv"
    python = env / "Scripts" / "python.exe"
    if not python.is_file():
        subprocess.run([sys.executable, "-m", "venv", env], check=True)
    subprocess.run([python, "-c", "import tkinter"], check=True)
    subprocess.run([python, "-m", "pip", "install", "--disable-pip-version-check",
                    "pyinstaller>=6,<7", "paho-mqtt>=2.1,<3"], check=True)
    output = ROOT / "dist" / "IoT-Subscriber.exe"
    subprocess.run([python, "-m", "PyInstaller", "--noconfirm", "--clean",
                    "--onefile", "--windowed", "--noupx", "--name", output.stem,
                    "--specpath", "build", "--workpath", "build/pyinstaller",
                    "--distpath", "dist", "--paths", str(ROOT), "src/subscriber/__main__.py"], cwd=ROOT, check=True)
    subprocess.run([output, "--smoke-test"], cwd=output.parent, timeout=30, check=True)
    print(f"Verified: {output}")


if __name__ == "__main__":
    main()
