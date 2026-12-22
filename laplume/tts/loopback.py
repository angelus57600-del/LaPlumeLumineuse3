"""Record what the computer is playing (Windows WASAPI loopback), without extra packages.

sounddevice/PortAudio only offers inputs, so the few COM calls needed are made
through ctypes. On other systems the list of outputs is empty (Linux already
shows its "monitor" sources among the inputs).
"""
from __future__ import annotations

import ctypes
import logging
import sys
import threading
import uuid
from contextlib import contextmanager
from ctypes import POINTER, byref, c_int64, c_uint32, c_uint64, c_void_p, c_wchar_p

import numpy as np

log = logging.getLogger(__name__)

_CLSCTX_ALL = 23
_RENDER, _CONSOLE, _ACTIVE = 0, 0, 1
_LOOPBACK = 0x00020000
_SILENT = 0x2
_FLOAT, _EXTENSIBLE = 3, 0xFFFE


class _GUID(ctypes.Structure):
    _fields_ = [("raw", ctypes.c_ubyte * 16)]

    def __init__(self, text: str) -> None:
        super().__init__()
        self.raw[:] = uuid.UUID(text).bytes_le


class _PropertyKey(ctypes.Structure):
    _fields_ = [("fmtid", _GUID), ("pid", c_uint32)]


class _PropVariant(ctypes.Structure):
    _fields_ = [("vt", ctypes.c_ushort), ("pad", ctypes.c_ushort * 3), ("text", c_wchar_p), ("rest", c_void_p)]


class _WaveFormat(ctypes.Structure):
    _pack_ = 1
    _fields_ = [("tag", ctypes.c_ushort), ("channels", ctypes.c_ushort), ("rate", c_uint32),
                ("bytes_per_second", c_uint32), ("align", ctypes.c_ushort), ("bits", ctypes.c_ushort),
                ("extra", ctypes.c_ushort)]


def _call(obj: c_void_p, slot: int, *args) -> None:
    """Call method number *slot* of a COM object; raises OSError when it fails."""
    table = ctypes.cast(obj, POINTER(POINTER(c_void_p))).contents
    kinds = [type(a) if not hasattr(a, "_obj") else c_void_p for a in args]
    method = ctypes.WINFUNCTYPE(ctypes.c_long, c_void_p, *kinds)(table[slot])
    result = method(obj, *args)
    if result < 0:
        raise OSError(f"erreur audio Windows 0x{result & 0xFFFFFFFF:08X}")


def _release(obj: c_void_p | None) -> None:
    if obj:
        table = ctypes.cast(obj, POINTER(POINTER(c_void_p))).contents
        ctypes.WINFUNCTYPE(c_uint32, c_void_p)(table[2])(obj)


@contextmanager
def _enumerator():
    ole = ctypes.windll.ole32
    initialized = ole.CoInitializeEx(None, 0) >= 0      # fails harmlessly when Qt already chose another mode
    obj = c_void_p()
    try:
        result = ole.CoCreateInstance(byref(_GUID("BCDE0395-E52F-467C-8E3D-C4579291692E")), None, _CLSCTX_ALL,
                                      byref(_GUID("A95664D2-9614-4F35-A746-DE8DB63617E6")), byref(obj))
        if result < 0:
            raise OSError(f"erreur audio Windows 0x{result & 0xFFFFFFFF:08X}")
        yield obj
    finally:
        _release(obj)
        if initialized:
            ole.CoUninitialize()


def _device_name(device: c_void_p) -> str:
    store = c_void_p()
    _call(device, 4, c_uint32(0), byref(store))
    try:
        value = _PropVariant()
        key = _PropertyKey(_GUID("A45C254E-DF1C-4EFD-8020-67D146A850E0"), 14)
        _call(store, 5, byref(key), byref(value))
        name = value.text or "Sortie audio"
        ctypes.windll.ole32.PropVariantClear(byref(value))
        return name
    finally:
        _release(store)


def _device_id(device: c_void_p) -> str:
    text = c_void_p()
    _call(device, 5, byref(text))
    try:
        return ctypes.wstring_at(text)
    finally:
        ctypes.windll.ole32.CoTaskMemFree(text)


def output_sources() -> list[tuple[str, str]]:
    """Outputs whose sound can be recorded, as (name, id); the default one first."""
    if sys.platform != "win32":
        return []
    found: list[tuple[str, str]] = []
    try:
        with _enumerator() as enumerator:
            default = c_void_p()
            default_id = ""
            try:
                _call(enumerator, 4, c_uint32(_RENDER), c_uint32(_CONSOLE), byref(default))
                default_id = _device_id(default)
            except OSError:
                pass
            finally:
                _release(default)
            devices = c_void_p()
            _call(enumerator, 3, c_uint32(_RENDER), c_uint32(_ACTIVE), byref(devices))
            try:
                count = c_uint32()
                _call(devices, 3, byref(count))
                for i in range(count.value):
                    device = c_void_p()
                    _call(devices, 4, c_uint32(i), byref(device))
                    try:
                        found.append((_device_name(device), _device_id(device)))
                    finally:
                        _release(device)
            finally:
                _release(devices)
        found.sort(key=lambda item: item[1] != default_id)
    except OSError as exc:
        log.warning("Liste des sorties à enregistrer indisponible : %s", exc)
    return found


def decode_frames(raw: bytes, channels: int, bits: int, is_float: bool) -> np.ndarray:
    """Interleaved device samples -> mono float32."""
    if is_float and bits == 32:
        samples = np.frombuffer(raw, dtype="<f4")
    elif bits == 16:
        samples = np.frombuffer(raw, dtype="<i2").astype(np.float32) / 32768.0
    elif bits == 32:
        samples = np.frombuffer(raw, dtype="<i4").astype(np.float32) / 2147483648.0
    else:
        raise OSError(f"format audio non géré ({bits} bits)")
    return samples.reshape(-1, channels).mean(axis=1).astype(np.float32)


class LoopbackStream:
    """Same start/stop/close methods as a sounddevice stream; *callback* receives mono float32 blocks."""

    def __init__(self, device_id: str, callback) -> None:
        self.device_id = device_id
        self.samplerate = 0
        self._callback = callback
        self._stop = threading.Event()
        self._opened = threading.Event()
        self._error: Exception | None = None
        self._thread = threading.Thread(target=self._run, daemon=True)

    def start(self) -> None:
        """Open the device; raises OSError when it cannot be recorded."""
        self._thread.start()
        if not self._opened.wait(5.0):
            self._stop.set()
            raise OSError("la sortie audio ne répond pas")
        if self._error:
            raise OSError(str(self._error))

    def stop(self) -> None:
        """Stop recording."""
        self._stop.set()
        self._thread.join(2.0)

    def close(self) -> None:
        """Kept for symmetry with sounddevice streams."""
        self._stop.set()

    def _run(self) -> None:
        try:
            with _enumerator() as enumerator:
                self._capture(enumerator)
        except Exception as exc:
            self._error = exc
            log.warning("Enregistrement du son du PC interrompu : %s", exc)
        finally:
            self._opened.set()

    def _capture(self, enumerator: c_void_p) -> None:
        device, client, capture, fmt_ptr = c_void_p(), c_void_p(), c_void_p(), c_void_p()
        try:
            _call(enumerator, 5, c_wchar_p(self.device_id), byref(device))
            _call(device, 3, byref(_GUID("1CB9AD4C-DBFA-4C32-B178-C2F568A703B2")), c_uint32(_CLSCTX_ALL),
                  c_void_p(), byref(client))
            _call(client, 8, byref(fmt_ptr))
            fmt = ctypes.cast(fmt_ptr, POINTER(_WaveFormat)).contents
            tag = fmt.tag
            if tag == _EXTENSIBLE:                     # the real format follows the header
                tag = int.from_bytes(ctypes.string_at(fmt_ptr.value + 24, 2), "little")
            channels, bits, align = fmt.channels, fmt.bits, fmt.align
            _call(client, 3, c_uint32(0), c_uint32(_LOOPBACK), c_int64(5_000_000), c_int64(0), fmt_ptr, c_void_p())
            _call(client, 14, byref(_GUID("C8ADBD64-E71E-48A0-A4DE-185C395CD317")), byref(capture))
            self.samplerate = int(fmt.rate)
            _call(client, 10)
            self._opened.set()
            try:
                while not self._stop.wait(0.02):
                    self._drain(capture, channels, bits, align, tag == _FLOAT)
            finally:
                _call(client, 11)
        finally:
            if fmt_ptr:
                ctypes.windll.ole32.CoTaskMemFree(fmt_ptr)
            for obj in (capture, client, device):
                _release(obj)

    def _drain(self, capture: c_void_p, channels: int, bits: int, align: int, is_float: bool) -> None:
        waiting = c_uint32()
        _call(capture, 5, byref(waiting))
        while waiting.value and not self._stop.is_set():
            data, frames, flags = c_void_p(), c_uint32(), c_uint32()
            position, clock = c_uint64(), c_uint64()
            _call(capture, 3, byref(data), byref(frames), byref(flags), byref(position), byref(clock))
            if flags.value & _SILENT:
                block = np.zeros(frames.value, dtype=np.float32)
            else:
                block = decode_frames(ctypes.string_at(data, frames.value * align), channels, bits, is_float)
            _call(capture, 4, frames)
            self._callback(block)
            _call(capture, 5, byref(waiting))
