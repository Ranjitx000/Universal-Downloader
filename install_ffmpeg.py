"""Download static ffmpeg/ffprobe binaries into the project directory (Windows/Linux)."""

from __future__ import annotations

import os
import platform
import tarfile
import tempfile
import zipfile
from pathlib import Path

import requests

PROJECT_ROOT = Path(__file__).resolve().parent


def install_ffmpeg(target_dir: Path = PROJECT_ROOT) -> bool:
    system = platform.system().lower()
    arch = platform.machine().lower()

    print(f"Detected System: {system}, Arch: {arch}")

    if system == "windows":
        urls = [
            "https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip",
            "https://github.com/BtbN/FFmpeg-Builds/releases/download/latest/ffmpeg-master-latest-win64-gpl.zip",
        ]
        suffix = ".zip"
    elif system == "linux":
        if "arm" in arch or "aarch64" in arch:
            urls = ["https://johnvansickle.com/ffmpeg/builds/ffmpeg-git-arm64-static.tar.xz"]
        else:
            urls = ["https://johnvansickle.com/ffmpeg/builds/ffmpeg-git-amd64-static.tar.xz"]
        suffix = ".tar.xz"
    else:
        print("This script supports Windows and Linux auto-install.")
        print("For macOS, please run: brew install ffmpeg")
        return False

    tmp_path: Path | None = None
    extracted: list[str] = []

    try:
        downloaded_ok = False
        last_err: Exception | None = None
        for url in urls:
            print(f"Downloading FFmpeg from {url}...", flush=True)
            try:
                with requests.get(url, stream=True, timeout=(15, 600)) as response:
                    response.raise_for_status()
                    total = int(response.headers.get("Content-Length") or 0)
                    downloaded = 0
                    last_pct = -10

                    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix) as tmp_file:
                        tmp_path = Path(tmp_file.name)
                        for chunk in response.iter_content(chunk_size=1024 * 256):
                            if not chunk:
                                continue
                            tmp_file.write(chunk)
                            downloaded += len(chunk)
                            if total > 0:
                                pct = int(downloaded * 100 / total)
                                if pct >= last_pct + 10:
                                    last_pct = pct
                                    print(
                                        f"  Progress: {pct}% ({downloaded // (1024 * 1024)} MB / {total // (1024 * 1024)} MB)",
                                        flush=True,
                                    )
                downloaded_ok = True
                break
            except Exception as exc:
                last_err = exc
                print(f"  Mirror failed ({exc}); trying next mirror...", flush=True)
                if tmp_path is not None and tmp_path.exists():
                    try:
                        tmp_path.unlink()
                    except OSError:
                        pass
                    tmp_path = None

        if not downloaded_ok or tmp_path is None:
            raise RuntimeError(f"All mirrors failed: {last_err}")

        print("Download complete. Extracting ffmpeg and ffprobe...")
        if suffix == ".zip":
            with zipfile.ZipFile(tmp_path) as archive:
                for member in archive.namelist():
                    basename = os.path.basename(member)
                    if basename.lower() in {"ffmpeg.exe", "ffprobe.exe"}:
                        dest = target_dir / basename.lower()
                        print(f"  Extracting {dest.name}...")
                        with archive.open(member) as src, dest.open("wb") as dst:
                            while True:
                                buf = src.read(1024 * 1024)
                                if not buf:
                                    break
                                dst.write(buf)
                        extracted.append(dest.name)
        else:
            with tarfile.open(tmp_path, mode="r:xz") as archive:
                for member in archive.getmembers():
                    basename = os.path.basename(member.name)
                    if basename in {"ffmpeg", "ffprobe"}:
                        src = archive.extractfile(member)
                        if src is None:
                            continue
                        dest = target_dir / basename
                        print(f"  Extracting {dest.name}...")
                        with src, dest.open("wb") as dst:
                            while True:
                                buf = src.read(1024 * 1024)
                                if not buf:
                                    break
                                dst.write(buf)
                        os.chmod(dest, 0o755)
                        extracted.append(dest.name)

        if not extracted:
            print("Error: archive did not contain ffmpeg/ffprobe binaries.")
            return False

        print(f"FFmpeg installation successful! Extracted {', '.join(extracted)} to {target_dir}")
        return True

    except Exception as exc:
        print(f"Failed to install FFmpeg: {exc}")
        return False
    finally:
        if tmp_path is not None and tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass


if __name__ == "__main__":
    raise SystemExit(0 if install_ffmpeg() else 1)
