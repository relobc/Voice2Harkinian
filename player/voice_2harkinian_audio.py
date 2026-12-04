"""Play approved local WAV files in sync with the supplied 2Ship 5.0.1 Windows build."""

import argparse
import csv
import ctypes as ct
from ctypes import wintypes as win
from dataclasses import dataclass
import hashlib
import json
import re
from pathlib import Path
import struct
import subprocess
import sys
import time

EXE_HASH = "00823187b4516617a020ac762971203ce038750d6c3cecf67fd479679b555fa9"
PLAY_POINTER_RVA = 0x13D2450
MESSAGE_CONTEXT = 0x5390
PAUSE_CONTEXT = 0x17888
PAUSE_STATE = 0x260
PAUSE_DESCRIPTION = 0x32D
POLL_SECONDS = 0.010
VISIBLE_MODES = {0x06, 0x08, 0x09, 0x41, 0x42}
PAGE_ENDS = {0x10, 0x12, 0x15, 0x19, 0x1A, 0x1B, 0x1C, 0x1D, 0xBF, 0xE0}
# Operands retained in the decoded buffer.
OPERANDS = {0x0A: 1, 0x1E: 2, 0x1F: 2}
BUTTONS = ("A", "B", "C", "L", "R", "Z", "C-Up", "C-Down", "C-Left",
           "C-Right", "Z Target", "Control Pad")


def decode_page(data):
    parts = []
    index = 0
    in_choices = False
    while index < len(data):
        code = data[index]
        index += 1
        if code in PAGE_ENDS:
            return " ".join("".join(parts).split())
        if code in OPERANDS:
            index += OPERANDS[code]
        elif code in (0xC2, 0xC3):
            in_choices = True
        elif in_choices:
            continue
        elif code in (0x11, 0x13):
            parts.append(" ")
        elif 0x20 <= code <= 0x7E:
            parts.append(chr(code))
        elif 0xB0 <= code <= 0xBB:
            parts.append(f" [{BUTTONS[code - 0xB0]}] ")
    return ""


def u16(data, offset):
    return struct.unpack_from("<H", data, offset)[0]


@dataclass(frozen=True)
class Textbox:
    play: int
    paused: bool = False
    pause_item: bool = False
    page: tuple[int, int] | None = None
    text: str = ""

    @property
    def identity(self):
        return (self.play, *self.page) if self.page else None


def read_textbox(read, base):
    play = struct.unpack("<Q", read(base + PLAY_POINTER_RVA, 8))[0]
    if not play:
        return Textbox(0)
    pause_fields = read(play + PAUSE_CONTEXT + PAUSE_STATE, PAUSE_DESCRIPTION - PAUSE_STATE + 1)
    paused = u16(pause_fields, 0) != 0
    fields = read(play + MESSAGE_CONTEXT + 0x11F30, 0x1AA)
    text_id = u16(fields, 0)
    length = struct.unpack_from("<i", fields, 0x0C)[0]
    mode = fields[0x1E]
    if length <= 0 or mode not in VISIBLE_MODES or u16(fields, 0x1A8):
        return Textbox(play, paused)
    end = u16(fields, 0xEC)
    if not 0 < end < 200:
        return Textbox(play, paused)
    pause_item = fields[6] == 9 and bool(pause_fields[-1])
    page_position = u16(fields, 0xE8)
    text = decode_page(fields[0x20:0x21 + end])
    return Textbox(play, paused, pause_item, (text_id, page_position), text)


class Playback:
    def __init__(self, files, play, stop):
        self.files = files
        self.play = play
        self.stop = stop
        self.handled = None
        self.active = None

    def silence(self):
        if self.active is not None:
            self.stop()
            self.active = None

    def update(self, textbox, stable=False):
        identity = textbox.identity
        if textbox.paused or textbox.pause_item or identity != self.active:
            self.silence()
        if textbox.paused or textbox.pause_item:
            return
        if identity is None:
            if stable:
                self.handled = None
            return
        if not stable or identity == self.handled:
            return
        self.handled = identity
        path = self.files.get(textbox.page)
        if path is not None and textbox.text:
            try:
                self.play(path)
            except (OSError, RuntimeError) as error:
                print(f"Could not play {path.name}: {error}", file=sys.stderr)
            else:
                self.active = identity


class ModuleEntry(ct.Structure):
    _fields_ = [
        ("size", win.DWORD), ("module_id", win.DWORD), ("pid", win.DWORD),
        ("global_usage", win.DWORD), ("process_usage", win.DWORD),
        ("base", ct.c_void_p), ("image_size", win.DWORD), ("module", win.HMODULE),
        ("name", win.WCHAR * 256), ("path", win.WCHAR * 260),
    ]


def windows_api():
    kernel = ct.WinDLL("kernel32", use_last_error=True)
    signatures = {
        "CreateToolhelp32Snapshot": ([win.DWORD, win.DWORD], win.HANDLE),
        "Module32FirstW": ([win.HANDLE, ct.POINTER(ModuleEntry)], win.BOOL),
        "OpenProcess": ([win.DWORD, win.BOOL, win.DWORD], win.HANDLE),
        "CloseHandle": ([win.HANDLE], win.BOOL),
        "ReadProcessMemory": ([win.HANDLE, ct.c_void_p, ct.c_void_p, ct.c_size_t,
                               ct.POINTER(ct.c_size_t)], win.BOOL),
        "WaitForSingleObject": ([win.HANDLE, win.DWORD], win.DWORD),
    }
    for name, (arguments, result) in signatures.items():
        function = getattr(kernel, name)
        function.argtypes = arguments
        function.restype = result
    return kernel


def game_pid():
    result = subprocess.check_output(
        ["tasklist", "/FI", "IMAGENAME eq 2ship.exe", "/FO", "CSV", "/NH"],
        text=True, errors="replace",
    )
    pids = [int(row[1]) for row in csv.reader(result.splitlines())
            if len(row) >= 2 and row[0].lower() == "2ship.exe"]
    if len(pids) != 1:
        raise RuntimeError("Start one copy of 2ship.exe or supply --pid.")
    return pids[0]


def game_module(kernel, pid):
    snapshot = kernel.CreateToolhelp32Snapshot(0x08, pid)
    if snapshot == ct.c_void_p(-1).value:
        raise ct.WinError(ct.get_last_error())
    try:
        entry = ModuleEntry()
        entry.size = ct.sizeof(entry)
        if not kernel.Module32FirstW(snapshot, ct.byref(entry)):
            raise ct.WinError(ct.get_last_error())
        if hashlib.sha256(Path(entry.path).read_bytes()).hexdigest() != EXE_HASH:
            raise RuntimeError("The running EXE differs from the supplied 5.0.1 build.")
        return entry.base
    finally:
        kernel.CloseHandle(snapshot)


def monitor(pid, playback):
    kernel = windows_api()
    handle = kernel.OpenProcess(0x00100010, False, pid)  # SYNCHRONIZE | VM_READ
    if not handle:
        raise ct.WinError(ct.get_last_error())

    def read(address, length):
        buffer = ct.create_string_buffer(length)
        count = ct.c_size_t()
        if not kernel.ReadProcessMemory(handle, address, buffer, length, ct.byref(count)):
            raise ct.WinError(ct.get_last_error())
        if count.value != length:
            raise OSError("Incomplete process memory read.")
        return buffer.raw

    try:
        base = game_module(kernel, pid)
        print(f"Watching 2ship.exe (PID {pid}). Press Ctrl+C to stop.", file=sys.stderr)
        previous = None
        observed = None
        while kernel.WaitForSingleObject(handle, 0) == 0x102:
            try:
                textbox = read_textbox(read, base)
            except OSError as error:
                if getattr(error, "winerror", None) not in (299, 487, 998):
                    raise
                playback.silence()
                observed = None
                time.sleep(POLL_SECONDS)
                continue

            # Stop on the first transition. Start only after two matching polls.
            stable = textbox == observed
            playback.update(textbox, stable)
            observed = textbox
            if stable and textbox != previous:
                if previous is None or textbox.paused != previous.paused:
                    print(json.dumps({"event": "pause_state", "paused": textbox.paused}), flush=True)
                if textbox.page:
                    text_id, position = textbox.page
                    print(json.dumps({"text_id": f"0x{text_id:04X}", "page_offset": position,
                                      "source": "pause_item" if textbox.pause_item else "textbox",
                                      "text": textbox.text}), flush=True)
                elif previous is not None and previous.page:
                    print(json.dumps({"event": "textbox_closed"}), flush=True)
                previous = textbox
            time.sleep(POLL_SECONDS)
    finally:
        try:
            playback.silence()
        finally:
            kernel.CloseHandle(handle)


def load_audio(directory):
    """Index exported clips by hexadecimal message ID and decimal page offset."""
    files = {}
    for path in sorted(directory.iterdir()) if directory.is_dir() else ():
        match = re.fullmatch(r"([0-9a-f]{4})_(0|[1-9][0-9]{0,9})\.wav", path.name, re.IGNORECASE)
        if match and path.is_file():
            key = (int(match[1], 16), int(match[2]))
            files.setdefault(key, path)
    return files


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--pid", type=int, help="PID of a specific 2ship.exe instance")
    parser.add_argument("--audio-dir", type=Path,
                        default=Path(__file__).resolve().parent / "audio",
                        help="directory containing approved WAV filenames (default: audio beside the script)")
    args = parser.parse_args()
    if sys.platform != "win32" or ct.sizeof(ct.c_void_p) != 8:
        parser.exit(1, "Run with 64-bit Python on Windows.\n")
    import winsound

    def play(path):
        winsound.PlaySound(str(path), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)

    def stop():
        winsound.PlaySound(None, 0)

    try:
        directory = args.audio_dir.resolve()
        files = load_audio(directory)
        print(f"Loaded {len(files)} dialogue WAVs from {directory}", file=sys.stderr, flush=True)
        if not files:
            print("No matching WAVs found. Textbox monitoring is still active.", file=sys.stderr)
        monitor(args.pid if args.pid is not None else game_pid(), Playback(files, play, stop))
    except KeyboardInterrupt:
        pass
    except (OSError, RuntimeError, subprocess.CalledProcessError) as error:
        parser.exit(1, f"{error}\n")


if __name__ == "__main__":
    main()
