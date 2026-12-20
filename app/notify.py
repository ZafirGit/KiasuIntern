"""Windows notifications. They show even when no browser tab is open, as long as the app is running."""
from __future__ import annotations

import os
import subprocess
import sys

from .config import HOST, PORT

# The text comes from emails, so it is passed in environment variables and set as plain text nodes:
# it is never part of the script or of the XML markup.
_PS = r"""
$null = [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]
$x = [Windows.UI.Notifications.ToastNotificationManager]::GetTemplateContent([Windows.UI.Notifications.ToastTemplateType]::ToastText02)
$t = $x.GetElementsByTagName('text')
$null = $t.Item(0).AppendChild($x.CreateTextNode($env:IHUB_TOAST_TITLE))
$null = $t.Item(1).AppendChild($x.CreateTextNode($env:IHUB_TOAST_BODY))
$r = $x.DocumentElement
$r.SetAttribute('activationType', 'protocol')
$r.SetAttribute('launch', $env:IHUB_TOAST_URL)
$app = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe'
$n = New-Object Windows.UI.Notifications.ToastNotification $x
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($app).Show($n)
"""


def toast(title: str, body: str, path: str = "/applications") -> bool:
    """Show a Windows notification. Returns False if it could not be shown (the app's own badge still appears)."""
    if sys.platform != "win32":
        return False
    clean = lambda s, n: "".join(c for c in s if c.isprintable())[:n]  # noqa: E731
    env = {**os.environ, "IHUB_TOAST_TITLE": clean(title, 120), "IHUB_TOAST_BODY": clean(body, 240),
           "IHUB_TOAST_URL": f"http://{HOST}:{PORT}{path}"}
    try:
        r = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", _PS], env=env, timeout=30,
                           capture_output=True, creationflags=subprocess.CREATE_NO_WINDOW)
        return r.returncode == 0 and not r.stderr
    except (OSError, subprocess.SubprocessError):
        return False
