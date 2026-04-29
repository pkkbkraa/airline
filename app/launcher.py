"""airline.exe 啟動器（取代 run.bat）。

職責：
  1. 用內嵌（加密）的 deploy_key 自動 git pull
  2. requirements.txt 變動 → silent 跑 install.bat
  3. 啟動 venv 內的 `python -m app.cli web`
  4. 3 秒後開瀏覽器

執行型態：
  - 開發時：`python -m app.launcher`（用 source code 跑）
  - 部署時：被 PyInstaller 打包成單檔 `airline.exe`，使用者只看到一支執行檔。

打包流程見 tools/build_launcher.py。
"""
from __future__ import annotations

import os
import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path
from typing import Optional


# ---------- 路徑 ----------

def project_root() -> Path:
    """打包後 .exe 所在資料夾；開發模式回原始 repo 根。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


# ---------- 內嵌 deploy_key ----------

def _load_encrypted_deploy_key() -> Optional[str]:
    """打包時 tools/build_launcher.py 會生成 app._deploy_key_data 模組；
    開發時模組不存在 → 回 None，後面 fallback 找專案根的 deploy_key 檔。"""
    try:
        from app._deploy_key_data import ENC  # type: ignore
        return ENC
    except Exception:
        return None


def _write_temp_deploy_key(root: Path) -> Optional[Path]:
    """把 deploy_key 寫到 %TEMP%。優先用內嵌加密 blob；否則找專案根的明文檔。"""
    enc = _load_encrypted_deploy_key()
    pem: Optional[str] = None

    if enc:
        try:
            from app.secret import decrypt
            pem = decrypt(enc)
        except Exception as e:
            print(f"[Update] 解密內嵌 deploy_key 失敗：{e}")

    if pem is None:
        plain = root / "deploy_key"
        if plain.exists():
            pem = plain.read_text(encoding="utf-8")

    if not pem:
        return None

    import tempfile
    fd, path = tempfile.mkstemp(prefix="airline_dk_")
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
        f.write(pem)
        if not pem.endswith("\n"):
            f.write("\n")
    p = Path(path)
    if os.name == "nt":
        # Windows OpenSSH 對權限太鬆的 key 會拒用
        try:
            subprocess.run(["icacls", str(p), "/inheritance:r"],
                           capture_output=True, timeout=5)
            user = os.environ.get("USERNAME", "")
            if user:
                subprocess.run(["icacls", str(p), "/grant:r", f"{user}:F"],
                               capture_output=True, timeout=5)
        except Exception:
            pass
    return p


# ---------- git 自動更新 ----------

def _run(cmd, cwd, env=None, timeout=30) -> subprocess.CompletedProcess:
    return subprocess.run(
        cmd, cwd=str(cwd), env=env,
        capture_output=True, text=True, timeout=timeout,
    )


def auto_update(root: Path) -> bool:
    """嘗試 git pull。回傳是否需要重跑 install（requirements 變了）。"""
    git_exe = "git"
    try:
        r = _run([git_exe, "--version"], cwd=root, timeout=5)
        if r.returncode != 0:
            print("[Update] git not installed, skip.")
            return False
    except Exception:
        print("[Update] git not installed, skip.")
        return False

    if not (root / ".git").exists():
        print("[Update] not a git repo, skip.")
        return False

    env = os.environ.copy()
    # 沒網路時 8 秒中斷，不要讓使用者乾等
    env["GIT_HTTP_LOW_SPEED_LIMIT"] = "1000"
    env["GIT_HTTP_LOW_SPEED_TIME"] = "8"

    key_path = _write_temp_deploy_key(root)
    try:
        if key_path:
            env["GIT_SSH_COMMAND"] = (
                f'ssh -i "{key_path}" -o IdentitiesOnly=yes '
                f'-o StrictHostKeyChecking=accept-new'
            )

        print("[Update] checking remote ...")
        r = _run([git_exe, "fetch", "--quiet"], cwd=root, env=env, timeout=30)
        if r.returncode != 0:
            print(f"[Update] fetch failed: {r.stderr.strip()[:200]}")
            return False

        local = _run([git_exe, "rev-parse", "HEAD"],
                     cwd=root, env=env).stdout.strip()
        upstream = _run([git_exe, "rev-parse", "@{u}"],
                        cwd=root, env=env)
        remote = upstream.stdout.strip() if upstream.returncode == 0 else ""
        if not local:
            return False
        if not remote:
            print("[Update] no upstream branch, skip.")
            return False
        if local == remote:
            print("[Update] already up to date.")
            return False

        print("[Update] new version found, pulling ...")
        r = _run([git_exe, "pull", "--ff-only"],
                 cwd=root, env=env, timeout=60)
        if r.returncode != 0:
            print(f"[Update] pull failed: {r.stderr.strip()[:200]}")
            print("        Continuing with current local version.")
            return False

        diff = _run([git_exe, "diff", "--name-only", local, "HEAD"],
                    cwd=root, env=env).stdout.splitlines()
        if "requirements.txt" in diff:
            print("[Update] requirements.txt changed → re-run install.")
            return True
        print("[Update] code updated, no dependency change.")
        return False
    finally:
        if key_path and key_path.exists():
            try:
                key_path.unlink()
            except Exception:
                pass


def run_install_silent(root: Path) -> int:
    """call install.bat /silent。"""
    bat = root / "install.bat"
    if not bat.exists():
        print(f"[Update] install.bat not found at {bat}, skip dep install.")
        return 0
    try:
        return subprocess.call([str(bat), "/silent"], cwd=str(root))
    except Exception as e:
        print(f"[Update] 執行 install.bat 失敗：{e}")
        return 1


# ---------- 啟動 ----------

def _open_browser_later(url: str, delay: float = 3.0) -> None:
    def _go():
        time.sleep(delay)
        try:
            webbrowser.open(url)
        except Exception:
            pass
    threading.Thread(target=_go, daemon=True).start()


def _resolve_python(root: Path) -> Optional[Path]:
    """venv 裡的 python；找不到回 None。"""
    if os.name == "nt":
        p = root / ".venv" / "Scripts" / "python.exe"
    else:
        p = root / ".venv" / "bin" / "python"
    return p if p.exists() else None


def main() -> int:
    root = project_root()
    os.chdir(root)

    py = _resolve_python(root)
    if py is None:
        print(f"[ERROR] .venv 沒找到（{root}\\.venv）。")
        print("        請先執行 install.bat 完成第一次安裝。")
        try:
            input("按 Enter 結束 ...")
        except EOFError:
            pass
        return 1

    if auto_update(root):
        rc = run_install_silent(root)
        if rc != 0:
            print(f"[Update] install.bat 結束代碼 {rc}，但仍嘗試啟動。")

    print("=" * 44)
    print(" Alrline starting ... (Ctrl+C to stop)")
    print("=" * 44)
    print()

    _open_browser_later("http://127.0.0.1:8000")

    env = os.environ.copy()
    env["PYTHONIOENCODING"] = "utf-8"
    cmd = [str(py), "-m", "app.cli", "web"]
    try:
        return subprocess.call(cmd, cwd=str(root), env=env)
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())
