"""hoard_link.atomic on Windows: ``mode=0o600`` writes carry a protected DACL from the first byte."""

from __future__ import annotations

import json
import os
import subprocess

import pytest

from hoard_link import atomic

pytestmark = pytest.mark.skipif(os.name != "nt", reason="Windows file ACL")


def read_acl(path):
    command = r"""$ErrorActionPreference = 'Stop'
        $acl = Get-Acl -LiteralPath $env:HOARD_TEST_ACL_PATH
        $rules = $acl.GetAccessRules($true, $true, [Security.Principal.SecurityIdentifier])
        @{ protected = $acl.AreAccessRulesProtected
           account = [Security.Principal.WindowsIdentity]::GetCurrent().User.Value
           rules = @($rules | ForEach-Object {
               @{ sid = $_.IdentityReference.Value; inherited = $_.IsInherited
                  allow = $_.AccessControlType -eq 'Allow'; rights = [int]$_.FileSystemRights }
           }) } | ConvertTo-Json -Depth 4 -Compress"""
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
        env={**os.environ, "HOARD_TEST_ACL_PATH": str(path)}, creationflags=subprocess.CREATE_NO_WINDOW,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=30,
    )
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def assert_private(acl):
    assert acl["protected"]
    assert {rule["sid"] for rule in acl["rules"]} == {acl["account"], "S-1-5-18", "S-1-5-32-544"}
    assert all(rule["allow"] and not rule["inherited"] and rule["rights"] == 0x1F01FF for rule in acl["rules"])


def test_private_mode_protects_the_temp_file_before_writing_and_after_replace(tmp_path, monkeypatch):
    from hoard_link import _private_file_windows

    ordinary = tmp_path / "ordinary"
    atomic.write_bytes_atomic(ordinary, b"plain")
    assert not read_acl(ordinary)["protected"]  # without mode=0o600 nothing changes

    real_open = _private_file_windows.open_private_file
    staged = []

    def check_before_write(path):
        fd = real_open(path)
        try:
            assert os.fstat(fd).st_size == 0
            assert_private(read_acl(path))
        except BaseException:
            os.close(fd)
            raise
        staged.append(path)
        return fd

    monkeypatch.setattr(_private_file_windows, "open_private_file", check_before_write)
    target = tmp_path / "secret.token"
    for value in (b"first", b"second"):
        atomic.write_bytes_atomic(target, value, mode=0o600)
        assert target.read_bytes() == value
        assert_private(read_acl(target))
    assert len(staged) == 2
    assert not list(tmp_path.glob("*.tmp"))


@pytest.mark.parametrize("existing", [False, True])
def test_a_volume_without_acls_refuses_the_private_write(tmp_path, monkeypatch, existing):
    from hoard_link import _private_file_windows

    target = tmp_path / "secret.token"
    if existing:
        atomic.write_bytes_atomic(target, b"kept", mode=0o600)
    # Simulate a filesystem that cannot enforce the DACL on a newly created file.
    monkeypatch.setattr(_private_file_windows._kernel, "GetVolumeInformationByHandleW", lambda *args: True)
    with pytest.raises(PermissionError):
        atomic.write_bytes_atomic(target, b"new", mode=0o600)
    assert target.exists() == existing
    if existing:
        assert target.read_bytes() == b"kept"
    assert not list(tmp_path.glob("*.tmp"))

@pytest.mark.parametrize("existing", [False, True])
def test_private_fallback_keeps_writing_on_a_volume_without_acls(tmp_path, monkeypatch, caplog, existing):
    from hoard_link import _private_file_windows

    target = tmp_path / "secret.token"
    if existing:
        atomic.write_bytes_atomic(target, b"kept", mode=0o600)
    monkeypatch.setattr(_private_file_windows._kernel, "GetVolumeInformationByHandleW", lambda *args: True)
    with caplog.at_level("WARNING", logger="hoard_link.atomic"):
        atomic.write_bytes_atomic(target, b"new", mode=0o600, private_fallback=True)
    assert target.read_bytes() == b"new"
    assert "private ACL" in caplog.text
    assert not list(tmp_path.glob("*.tmp"))


def test_app_token_creation_does_not_fail_on_a_volume_without_acls(tmp_path, monkeypatch):
    from hoard_link import _private_file_windows, tokens

    monkeypatch.setattr(_private_file_windows._kernel, "GetVolumeInformationByHandleW", lambda *args: True)
    path = tmp_path / "data" / "mcp-token"
    token = tokens.read_or_create_token(path)
    assert len(token) >= 32 and tokens.read_token(path) == token
    assert tokens.read_or_create_token(path) == token
    assert not list(path.parent.glob("*.tmp"))
