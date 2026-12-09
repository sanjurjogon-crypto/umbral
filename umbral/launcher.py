from __future__ import annotations

import os
import re
import shlex
import subprocess
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional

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


def launch_game(game: Game) -> tuple[subprocess.Popen | None, Path]:
    if game.launch_uri and hasattr(os, "startfile"):
        stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        log_path = logs_dir() / f"{stamp}_{slugify(game.title)}.log"
        log_path.parent.mkdir(parents=True, exist_ok=True)
        with log_path.open("a", encoding="utf-8") as handle:
            handle.write(f"Launching URI: {game.launch_uri}\n")
        os.startfile(game.launch_uri)
        return None, log_path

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
        return _dir_has_running_exe(self._working_dir, _running_processes_windows())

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


_IGNORED_EXTERNAL_EXES = {
    "steam.exe",
    "steamwebhelper.exe",
    "epicgameslauncher.exe",
    "galaxyclient.exe",
    "battle.net.exe",
    "itch.exe",
    "explorer.exe",
    "cmd.exe",
    "powershell.exe",
    "unitycrashhandler64.exe",
    "unitycrashhandler32.exe",
    "crashreportclient.exe",
}


def _norm_path(path_str: str) -> str:
    raw = str(path_str or "").strip().strip('"')
    if not raw:
        return ""
    return os.path.normcase(os.path.normpath(raw))


def _running_processes_windows() -> list[tuple[int, str]]:
    """Return [(pid, norm_exe_path)] for running Windows processes using Toolhelp32 + QueryFullProcessImageNameW."""
    if os.name != "nt":
        return []
    try:
        import ctypes
        from ctypes import wintypes

        TH32CS_SNAPPROCESS = 0x00000002
        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

        class PROCESSENTRY32W(ctypes.Structure):
            _fields_ = [
                ("dwSize", wintypes.DWORD),
                ("cntUsage", wintypes.DWORD),
                ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.POINTER(ctypes.c_ulong)),
                ("th32ModuleID", wintypes.DWORD),
                ("cntThreads", wintypes.DWORD),
                ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", wintypes.LONG),
                ("dwFlags", wintypes.DWORD),
                ("szExeFile", wintypes.WCHAR * 260),
            ]

        kernel32 = ctypes.windll.kernel32
        snap = kernel32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
        if snap == wintypes.HANDLE(-1).value:
            return []
        results: list[tuple[int, str]] = []
        try:
            entry = PROCESSENTRY32W()
            entry.dwSize = ctypes.sizeof(PROCESSENTRY32W)
            ok = kernel32.Process32FirstW(snap, ctypes.byref(entry))
            buf = ctypes.create_unicode_buffer(1024)
            while ok:
                pid = int(entry.th32ProcessID)
                if pid > 4:
                    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
                    if handle:
                        try:
                            size = wintypes.DWORD(len(buf))
                            if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)):
                                results.append((pid, _norm_path(buf.value)))
                        finally:
                            kernel32.CloseHandle(handle)
                ok = kernel32.Process32NextW(snap, ctypes.byref(entry))
        finally:
            kernel32.CloseHandle(snap)
        return results
    except Exception:
        return []


def _process_cmdline_windows(pid: int) -> str:
    """Return lowercased/normalized command line for a Windows PID via NtQueryInformationProcess(60)."""
    if os.name != "nt" or pid <= 4:
        return ""
    try:
        import ctypes
        from ctypes import wintypes

        PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

        class UNICODE_STRING(ctypes.Structure):
            _fields_ = [
                ("Length", wintypes.USHORT),
                ("MaximumLength", wintypes.USHORT),
                ("Buffer", wintypes.LPWSTR),
            ]

        kernel32 = ctypes.windll.kernel32
        ntdll = ctypes.windll.ntdll
        handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
        if not handle:
            return ""
        try:
            needed = wintypes.ULONG(0)
            ntdll.NtQueryInformationProcess(handle, 60, None, 0, ctypes.byref(needed))
            buf_size = max(512, int(needed.value) + 64)
            raw_buf = (ctypes.c_byte * buf_size)()
            status = ntdll.NtQueryInformationProcess(handle, 60, raw_buf, buf_size, ctypes.byref(needed))
            if status != 0:
                return ""
            ustr = UNICODE_STRING.from_buffer(raw_buf)
            if not ustr.Buffer:
                return ""
            return str(ustr.Buffer).lower()
        finally:
            kernel32.CloseHandle(handle)
    except Exception:
        return ""


def _dir_has_running_exe(working_dir: str, procs: list[tuple[int, str]]) -> bool:
    norm_dir = _norm_path(working_dir)
    if not norm_dir:
        return False
    prefix = norm_dir.rstrip(os.sep) + os.sep
    for _pid, exe_path in procs:
        if not exe_path.startswith(prefix):
            continue
        if Path(exe_path).name.lower() in _IGNORED_EXTERNAL_EXES:
            continue
        return True
    return False


def is_game_process_running(
    game: Game,
    procs: list[tuple[int, str]],
    cmdline_reader: Callable[[int], str] = _process_cmdline_windows,
    steam_state_reader: Callable[[str], tuple[bool, bool]] = _steam_app_state,
) -> bool:
    """Confirm whether the exact executable/ROM/Steam App corresponding to `game` is running."""
    if game.source == "steam":
        app_id = steam_app_id(game)
        if app_id:
            running, _updating = steam_state_reader(app_id)
            if running:
                return True
        if game.working_dir and _dir_has_running_exe(game.working_dir, procs):
            return True
        return False

    target_exe = _norm_path(game.executable)
    if not target_exe or Path(target_exe).name.lower() in _IGNORED_EXTERNAL_EXES:
        return False

    matching_pids = [pid for pid, exe_path in procs if exe_path == target_exe]
    if not matching_pids:
        return False

    if game.rom_path:
        norm_rom = _norm_path(game.rom_path)
        rom_name = Path(game.rom_path).name.lower()
        for pid in matching_pids:
            cmd = (cmdline_reader(pid) or "").lower()
            cmd_norm = cmd.replace("/", os.sep)
            if (norm_rom and norm_rom in cmd_norm) or (rom_name and rom_name in cmd_norm):
                return True
        return False

    return True


class _TrackedExternal:
    def __init__(self, started_mono: float, started_iso: str) -> None:
        self.started_mono = started_mono
        self.last_mono = started_mono
        self.started_iso = started_iso
        self.active_seconds = 0.0
        self.flushed_seconds = 0
        self.session_created = False


class ExternalSessionTracker:
    """Tracks playtime for library games even when launched outside Umbral."""

    def __init__(
        self,
        process_lister: Callable[[], list[tuple[int, str]]] = _running_processes_windows,
        cmdline_reader: Callable[[int], str] = _process_cmdline_windows,
        steam_state_reader: Callable[[str], tuple[bool, bool]] = _steam_app_state,
        idle_reader: Callable[[], float] = windows_idle_seconds,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._process_lister = process_lister
        self._cmdline_reader = cmdline_reader
        self._steam_state_reader = steam_state_reader
        self._idle_reader = idle_reader
        self._clock = clock
        self._active: dict[str, _TrackedExternal] = {}

    def poll(
        self,
        games: list[Game],
        active_watcher_ids: set[str] | None = None,
    ) -> list[tuple[Game, int, bool, str, str]]:
        """Poll running processes and return [(game, delta_seconds, finished, started_iso, ended_iso)]."""
        now = self._clock()
        now_iso_str = datetime.now(timezone.utc).astimezone().isoformat(timespec="seconds")
        watched = active_watcher_ids or set()
        procs = self._process_lister()
        idle = self._idle_reader()
        is_active = idle < 300.0
        events: list[tuple[Game, int, bool, str, str]] = []
        by_id = {g.id: g for g in games}

        for game in games:
            if game.id in watched:
                self._active.pop(game.id, None)
                continue
            running = is_game_process_running(
                game,
                procs,
                cmdline_reader=self._cmdline_reader,
                steam_state_reader=self._steam_state_reader,
            )
            tracker = self._active.get(game.id)
            if running:
                if tracker is None:
                    self._active[game.id] = _TrackedExternal(now, now_iso_str)
                else:
                    dt = max(0.0, now - tracker.last_mono)
                    tracker.last_mono = now
                    if is_active:
                        tracker.active_seconds += dt
                    total = int(round(tracker.active_seconds))
                    delta = total - tracker.flushed_seconds
                    if delta >= 15:
                        tracker.flushed_seconds = total
                        events.append((game, delta, False, tracker.started_iso, now_iso_str))
            elif tracker is not None:
                dt = max(0.0, now - tracker.last_mono)
                if is_active:
                    tracker.active_seconds += dt
                total = int(round(tracker.active_seconds))
                delta = total - tracker.flushed_seconds
                self._active.pop(game.id, None)
                if total >= 1 or delta > 0:
                    events.append((game, max(0, delta), True, tracker.started_iso, now_iso_str))

        for gid in list(self._active.keys()):
            if gid not in by_id or gid in watched:
                self._active.pop(gid, None)

        return events
