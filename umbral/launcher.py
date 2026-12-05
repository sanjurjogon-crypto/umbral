from __future__ import annotations

import os
import re
import shlex
import subprocess
import threading
import time
from datetime import datetime
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QThread, Signal

from .job import create_job_for_process, wait_for_job
from .models import Game, slugify
from .paths import logs_dir

MAX_LOG_FILES = 50


class LaunchError(Exception):
    def __init__(self, summary: str, details: str = "") -> None:
        super().__init__(summary)
        self.summary = summary
        self.details = details


def _is_macos_app_bundle(path: Path) -> bool:
    return path.suffix.lower() == ".app" and path.is_dir()


def validate(game: Game) -> list[str]:
    issues: list[str] = []
    if not game.executable:
        issues.append("Falta la ruta del ejecutable del emulador o del port.")
    else:
        exe_path = Path(game.executable)
        if not exe_path.is_file() and not _is_macos_app_bundle(exe_path):
            issues.append(f"No existe el ejecutable: {game.executable}")
    if game.rom_path and not Path(game.rom_path).exists():
        issues.append(f"No existe el archivo o la carpeta del juego: {game.rom_path}")
    if game.working_dir and not Path(game.working_dir).is_dir():
        issues.append(f"No existe la carpeta de trabajo: {game.working_dir}")
    return issues


def build_command(game: Game) -> list[str]:
    args = game.resolved_arguments()
    exe_path = Path(game.executable)
    if _is_macos_app_bundle(exe_path):
        cmd = ["open", "-W", "-a", str(exe_path)]
        if args:
            cmd.extend(["--args", *args])
        return cmd
    return [game.executable, *args]


def diagnostic_text(game: Game, log_path: Path | None = None) -> str:
    lines = [
        f"Juego: {game.title}",
        f"Subtítulo: {game.subtitle}",
        f"Sistema: {game.system}",
        f"Emulador o port: {game.emulator}",
        "",
        f"Ejecutable: {game.executable}",
        f"Carpeta de trabajo: {game.working_dir}",
        f"Archivo o carpeta: {game.rom_path or '(no usa archivo)'}",
        f"Comando: {game.command_preview}",
    ]
    if log_path:
        lines += ["", f"Registro: {log_path}"]
    return "\n".join(lines)


def _prune_logs(keep: int = MAX_LOG_FILES) -> None:
    try:
        files = sorted(
            (item for item in logs_dir().glob("*.log") if item.is_file()),
            key=lambda item: item.stat().st_mtime,
            reverse=True,
        )
        for old in files[keep:]:
            old.unlink(missing_ok=True)
    except OSError:
        pass


def launch_game(game: Game) -> tuple[subprocess.Popen, Path]:
    issues = validate(game)
    if issues:
        raise LaunchError("El juego no se puede lanzar todavía.", "\n".join(issues))

    command = build_command(game)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    log_path = logs_dir() / f"{stamp}_{slugify(game.title)}.log"
    _prune_logs()

    cmd_text = (
        subprocess.list2cmdline(command)
        if os.name == "nt"
        else shlex.join(command)
    )

    log_handle = None
    try:
        log_handle = log_path.open("w", encoding="utf-8")
        log_handle.write("Umbral · registro de lanzamiento\n")
        log_handle.write(f"Fecha: {datetime.now().isoformat(timespec='seconds')}\n")
        log_handle.write(f"Juego: {game.title} · {game.subtitle}\n")
        log_handle.write(f"Comando: {cmd_text}\n")
        log_handle.write(f"Carpeta: {game.working_dir}\n")
        log_handle.write("-" * 60 + "\n")
        log_handle.flush()
    except OSError:
        log_handle = None

    try:
        process = subprocess.Popen(
            command,
            cwd=game.working_dir or None,
            stdin=subprocess.DEVNULL,
            stdout=log_handle or subprocess.DEVNULL,
            stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0,
        )
    except OSError as error:
        if log_handle:
            try:
                log_handle.write(f"\nERROR: {error}\n")
                log_handle.close()
            except OSError:
                pass
        raise LaunchError(
            "No se pudo iniciar el proceso.",
            f"Comando: {cmd_text}\nError: {error}",
        ) from error
    finally:
        if log_handle:
            try:
                log_handle.close()
            except OSError:
                pass

    return process, log_path


_XINPUT_PACKETS: dict[int, int] = {}
_XINPUT_LAST_ACTIVE: float = 0.0
_XINPUT_DLL = None


def _poll_xinput_activity() -> float:
    global _XINPUT_DLL, _XINPUT_LAST_ACTIVE
    if os.name != "nt":
        return 0.0
    try:
        import ctypes

        if _XINPUT_DLL is None:
            for dll_name in ("xinput1_4", "xinput9_1_0", "xinput1_3"):
                try:
                    _XINPUT_DLL = ctypes.WinDLL(dll_name)
                    break
                except OSError:
                    continue
            if _XINPUT_DLL is None:
                _XINPUT_DLL = False
        if not _XINPUT_DLL:
            return _XINPUT_LAST_ACTIVE

        class _XINPUT_STATE(ctypes.Structure):
            _fields_ = [("dwPacketNumber", ctypes.c_uint32), ("Gamepad", ctypes.c_byte * 12)]

        state = _XINPUT_STATE()
        now = time.monotonic()
        for idx in range(4):
            if _XINPUT_DLL.XInputGetState(idx, ctypes.byref(state)) == 0:
                prev = _XINPUT_PACKETS.get(idx)
                pkt = int(state.dwPacketNumber)
                if prev is None:
                    _XINPUT_PACKETS[idx] = pkt
                elif pkt != prev:
                    _XINPUT_PACKETS[idx] = pkt
                    _XINPUT_LAST_ACTIVE = now
        return _XINPUT_LAST_ACTIVE
    except Exception:
        return _XINPUT_LAST_ACTIVE


def windows_idle_seconds() -> float:
    """Return seconds since last keyboard/mouse/XInput-gamepad input on Windows (0.0 elsewhere)."""
    if os.name != "nt":
        return 0.0
    try:
        import ctypes

        class LASTINPUTINFO(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]

        lii = LASTINPUTINFO()
        lii.cbSize = ctypes.sizeof(LASTINPUTINFO)
        if not ctypes.windll.user32.GetLastInputInfo(ctypes.byref(lii)):
            return 0.0
        tick = ctypes.windll.kernel32.GetTickCount() & 0xFFFFFFFF
        elapsed_ms = (tick - lii.dwTime) & 0xFFFFFFFF
        km_idle = float(elapsed_ms) / 1000.0
        last_pad = _poll_xinput_activity()
        if last_pad > 0.0:
            pad_idle = max(0.0, time.monotonic() - last_pad)
            return min(km_idle, pad_idle)
        return km_idle
    except Exception:
        return 0.0


class ProcessWatcher(QThread):
    finished_ok = Signal(int, int, str)

    def __init__(self, process: subprocess.Popen, log_path: Path, game_id: str = "") -> None:
        super().__init__()
        self._process = process
        self._log_path = str(log_path)
        self.game_id = game_id
        self.started_at = time.monotonic()
        self._active_seconds = 0.0
        self._last_sample = self.started_at
        self._job = create_job_for_process(self._process)
        self._stop = threading.Event()

    def _sample_active(self) -> None:
        now = time.monotonic()
        dt = max(0.0, now - self._last_sample)
        self._last_sample = now
        if windows_idle_seconds() < 300.0:
            self._active_seconds += dt

    def _close_job(self) -> None:
        job = self._job
        self._job = None
        if job is not None:
            job.close()

    def stop(self) -> None:
        self._stop.set()

    def elapsed_seconds(self) -> int:
        self._sample_active()
        return max(1, int(round(self._active_seconds)))

    def run(self) -> None:
        try:
            while not self._stop.is_set():
                self._sample_active()
                code = self._process.poll()
                if code is not None:
                    wait_for_job(self._job, stop_event=self._stop)
                    if not self._stop.is_set():
                        self.finished_ok.emit(int(code), self.elapsed_seconds(), self._log_path)
                    return
                self._stop.wait(0.5)
        finally:
            self._close_job()


def steam_app_id(game: Game) -> str:
    args = list(game.arguments or [])
    for index, arg in enumerate(args):
        if arg == "-applaunch" and index + 1 < len(args):
            candidate = str(args[index + 1]).strip()
            if candidate.isdigit():
                return candidate
    match = re.search(r"AppID de Steam:\s*(\d+)", game.notes or "")
    return match.group(1) if match else ""


def _linux_steam_app_running(app_id: str) -> bool:
    proc_root = Path("/proc")
    if not proc_root.is_dir():
        return False
    marker = f"AppId={app_id}"
    try:
        entries = list(proc_root.iterdir())
    except OSError:
        return False
    for entry in entries:
        if not entry.name.isdigit():
            continue
        try:
            raw = (entry / "cmdline").read_bytes()
        except OSError:
            continue
        if not raw:
            continue
        text = raw.replace(b"\x00", b" ").decode("utf-8", "ignore")
        if marker in text:
            return True
    return False


def _steam_app_state(app_id: str) -> tuple[bool, bool]:
    if not app_id:
        return False, False
    if os.name != "nt":
        return _linux_steam_app_running(app_id), False
    try:
        import winreg

        with winreg.OpenKey(
            winreg.HKEY_CURRENT_USER, rf"Software\Valve\Steam\Apps\{app_id}"
        ) as handle:
            running = False
            updating = False
            try:
                value, _ = winreg.QueryValueEx(handle, "Running")
                running = bool(int(value))
            except (OSError, ValueError, TypeError):
                pass
            try:
                value, _ = winreg.QueryValueEx(handle, "Updating")
                updating = bool(int(value))
            except (OSError, ValueError, TypeError):
                pass
            return running, updating
    except OSError:
        return False, False


class SteamWatcher(QThread):
    finished_ok = Signal(int, int, str)

    def __init__(
        self,
        app_id: str,
        log_path: Path,
        game_id: str = "",
        launch_timeout: float = 120.0,
        poll_interval: float = 1.0,
        working_dir: str = "",
    ) -> None:
        super().__init__()
        self.app_id = str(app_id)
        self._log_path = str(log_path)
        self.game_id = game_id
        self._launch_timeout = launch_timeout
        self._poll_interval = poll_interval
        self._working_dir = str(working_dir or "").strip()
        self._cached_exe_names: Optional[set[str]] = None
        self._started_at: Optional[float] = None
        self._active_seconds = 0.0
        self._last_sample: Optional[float] = None
        self._stop_event = threading.Event()

    def _dir_process_running(self) -> bool:
        if os.name != "nt" or not self._working_dir:
            return False
        if self._cached_exe_names is None:
            folder = Path(self._working_dir)
            if not folder.is_dir():
                self._cached_exe_names = set()
            else:
                skip = {"unitycrashhandler64.exe", "unitycrashhandler32.exe", "crashreportclient.exe"}
                self._cached_exe_names = {
                    p.name.lower()
                    for p in folder.rglob("*.exe")
                    if p.is_file() and p.name.lower() not in skip
                }
        exe_names = self._cached_exe_names
        if not exe_names:
            return False
        try:
            out = subprocess.check_output(
                ["tasklist", "/NH", "/FO", "CSV"],
                text=True,
                errors="ignore",
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                timeout=3,
            )
            for line in out.splitlines():
                parts = line.split('","')
                if parts:
                    proc_name = parts[0].strip('"').lower()
                    if proc_name in exe_names:
                        return True
        except (OSError, subprocess.SubprocessError):
            pass
        return False

    def stop(self) -> None:
        self._stop_event.set()

    def _sample_active(self) -> None:
        if self._started_at is None:
            return
        now = time.monotonic()
        if self._last_sample is None:
            self._last_sample = now
            return
        dt = max(0.0, now - self._last_sample)
        self._last_sample = now
        if windows_idle_seconds() < 300.0:
            self._active_seconds += dt

    def elapsed_seconds(self) -> int:
        if self._started_at is None:
            return 0
        self._sample_active()
        return max(1, int(round(self._active_seconds)))

    def run(self) -> None:
        deadline = time.monotonic() + self._launch_timeout
        while not self._stop_event.is_set():
            running, updating = _steam_app_state(self.app_id)
            if running or self._dir_process_running():
                self._started_at = time.monotonic()
                self._last_sample = self._started_at
                break
            if updating:
                deadline = max(deadline, time.monotonic() + 30.0)
            if time.monotonic() >= deadline:
                self.finished_ok.emit(0, 0, self._log_path)
                return
            self._stop_event.wait(min(0.5, self._poll_interval))

        if self._stop_event.is_set() or self._started_at is None:
            return

        while not self._stop_event.is_set():
            self._sample_active()
            running, _updating = _steam_app_state(self.app_id)
            if not running and not self._dir_process_running():
                self.finished_ok.emit(0, self.elapsed_seconds(), self._log_path)
                return
            self._stop_event.wait(self._poll_interval)
