"""Remove only the dedicated local profile bound to the manifest's account SID."""

from __future__ import annotations

import os
from pathlib import Path
import re

from .protocol import ProtocolError
from .runtime import checked_path

PROFILE_KEY = r"SOFTWARE\Microsoft\Windows NT\CurrentVersion\ProfileList"
LOCAL_SID = re.compile(r"S-1-5-21-(?:[0-9]+-){3}[0-9]+\Z")


def registered_profile(sid):
    import winreg

    if not isinstance(sid, str) or not LOCAL_SID.fullmatch(sid):
        raise ProtocolError("pilot_profile_sid_invalid")
    try:
        key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, PROFILE_KEY + "\\" + sid, 0,
                             winreg.KEY_READ | winreg.KEY_WOW64_64KEY)
    except FileNotFoundError:
        return None
    try:
        with key:
            path, kind = winreg.QueryValueEx(key, "ProfileImagePath")
    except FileNotFoundError:
        raise ProtocolError("pilot_profile_registration_invalid") from None
    if kind not in (winreg.REG_SZ, winreg.REG_EXPAND_SZ) or not isinstance(path, str):
        raise ProtocolError("pilot_profile_registration_invalid")
    return Path(os.path.expandvars(path))


def profiles_directory():
    import ctypes as c
    from ctypes import wintypes as w

    dll = c.WinDLL("userenv", use_last_error=True)
    get_folder = dll.GetProfilesDirectoryW
    get_folder.argtypes = (w.LPWSTR, c.POINTER(w.DWORD))
    get_folder.restype = w.BOOL
    buffer = c.create_unicode_buffer(32768)
    size = w.DWORD(len(buffer))
    if not get_folder(buffer, c.byref(size)):
        raise c.WinError(c.get_last_error())
    return checked_path(buffer.value, directory=True)


def validate_profile_path(found, approved):
    if found != approved:
        raise ProtocolError("pilot_profile_path_not_owned")
    return checked_path(found, directory=True)


def delete_profile(sid, account_name):
    import ctypes as c
    from ctypes import wintypes as w
    import winreg

    approved = profiles_directory() / account_name
    found = registered_profile(sid)
    if found is None:
        if os.path.lexists(approved):
            raise ProtocolError("pilot_profile_directory_has_no_sid")
        return
    validate_profile_path(found, approved)
    try:
        with winreg.OpenKey(winreg.HKEY_USERS, sid):
            raise ProtocolError("pilot_profile_still_loaded")
    except FileNotFoundError:
        pass
    if registered_profile(sid) != found:
        raise ProtocolError("pilot_profile_registration_changed")
    dll = c.WinDLL("userenv", use_last_error=True)
    delete = dll.DeleteProfileW
    delete.argtypes = (w.LPCWSTR, w.LPCWSTR, w.LPCWSTR)
    delete.restype = w.BOOL
    if not delete(sid, str(found), None):
        raise c.WinError(c.get_last_error())
    if registered_profile(sid) is not None or os.path.lexists(approved):
        raise ProtocolError("pilot_profile_removal_unconfirmed")
