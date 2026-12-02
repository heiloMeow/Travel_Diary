"""Platform system auth: Windows Hello (PIN / biometric) and macOS Touch ID / PIN."""

import sys
import threading
import subprocess


def is_supported() -> bool:
    return sys.platform in ("win32", "darwin")


def request_auth(message: str) -> bool:
    """Block until system authentication completes. Must be called from a background thread."""
    if sys.platform == "win32":
        return _windows_hello(message)
    if sys.platform == "darwin":
        return _macos_auth(message)
    return False


def _windows_hello(message: str) -> bool:
    assert sys.platform == "win32", "_windows_hello is Windows-only"
    import base64
    import subprocess

    safe = message.replace("'", "''")
    # Poll $op.Status via COM interop — works in PS 5.1 without any async helper.
    # AsyncStatus: 0=Started, 1=Completed, 2=Canceled, 3=Error
    # UserConsentVerificationResult: 0=Verified
    script = f"""
try {{
    $rtDir = [System.Runtime.InteropServices.RuntimeEnvironment]::GetRuntimeDirectory()
    [void][System.Reflection.Assembly]::LoadFrom(([System.IO.Path]::Combine($rtDir, 'System.Runtime.WindowsRuntime.dll')))
    $null = [Windows.Security.Credentials.UI.UserConsentVerifier,Windows.Security.Credentials.UI,ContentType=WindowsRuntime]
    $null = [Windows.Security.Credentials.UI.UserConsentVerificationResult,Windows.Security.Credentials.UI,ContentType=WindowsRuntime]
    $op = [Windows.Security.Credentials.UI.UserConsentVerifier]::RequestVerificationAsync('{safe}')
    $m  = [System.WindowsRuntimeSystemExtensions].GetMethods() |
          Where-Object {{ $_.Name -eq 'AsTask' -and $_.IsGenericMethodDefinition -and $_.GetParameters().Count -eq 1 -and $_.GetGenericArguments().Count -eq 1 }} |
          Select-Object -First 1
    if ($m -eq $null) {{ exit 1 }}
    $t = $m.MakeGenericMethod([Windows.Security.Credentials.UI.UserConsentVerificationResult]).Invoke($null, @($op))
    [void]$t.Wait(58000)
    if (-not $t.IsFaulted -and -not $t.IsCanceled -and [int]$t.Result -eq 0) {{ exit 0 }}
}} catch {{}}
exit 1
"""
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    try:
        r = subprocess.run(
            ["powershell.exe", "-EncodedCommand", encoded],
            timeout=60,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=0x08000000,  # CREATE_NO_WINDOW
        )
        return r.returncode == 0
    except Exception:
        return False


def _macos_auth(message: str) -> bool:
    # Preferred path: LocalAuthentication (Touch ID / device passcode).
    try:
        from LocalAuthentication import LAContext, LAPolicyDeviceOwnerAuthentication  # type: ignore
        ctx = LAContext()
        done = threading.Event()
        result = [False]

        def reply(ok, _err):
            result[0] = bool(ok)
            done.set()

        ctx.evaluatePolicy_localizedReason_reply_(
            LAPolicyDeviceOwnerAuthentication, message, reply
        )
        done.wait(timeout=30)
        if result[0]:
            return True
    except Exception:
        pass

    # Fallback path: AppleScript admin-privileged prompt.
    # This ensures macOS still shows a system verification dialog instead of failing silently
    # when LocalAuthentication is unavailable in some runtime/packaging environments.
    try:
        safe_prompt = message.replace('"', '\\"')
        script = (
            f'do shell script "/usr/bin/true" with administrator privileges '
            f'with prompt "{safe_prompt}"'
        )
        r = subprocess.run(
            ["osascript", "-e", script],
            timeout=45,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        return r.returncode == 0
    except Exception:
        return False
