"""Meetings Digest для Windows: значок в трее + окно (Microsoft Edge в режиме приложения).

Сама логика — тот же сервер проекта (server.py), он работает в этом же процессе в отдельном потоке.
Только stdlib + ctypes, ничего ставить не надо. Запуск: pythonw.exe -X utf8 winapp.py [--background]

Раскладка установленного приложения (%LOCALAPPDATA%\\Programs\\Meetings Digest):
  python\\pythonw.exe   — встроенный Python
  app\\                 — код проекта, этот файл, icon.ico
Данные пользователя: %APPDATA%\\Meetings Digest (config.json, cache\\, лог, профиль окна).
"""
from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import threading
import time
import traceback
import urllib.error
import urllib.parse
import urllib.request
from ctypes import wintypes as W

HERE = os.path.dirname(os.path.abspath(__file__))
INSTALL_DIR = os.path.dirname(HERE)
DATA_DIR = os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "Meetings Digest")
LOG_PATH = os.path.join(DATA_DIR, "MeetingsDigest.log")
ICON_PATH = os.path.join(HERE, "icon.ico")
BACKGROUND = "--background" in sys.argv
APP_NAME = "Meetings Digest"
TRAY_CLASS = "MeetingsDigestTray"  # по этому классу окно ищет установщик, чтобы закрыть приложение

os.makedirs(DATA_DIR, exist_ok=True)
os.environ.setdefault("MD_DATA_DIR", DATA_DIR)
os.environ["MD_APP_BUNDLE"] = INSTALL_DIR
os.environ["MD_LOGIN_CMD"] = f'"{sys.executable}" -X utf8 "{os.path.abspath(__file__)}" --background'
os.environ["PYTHONDONTWRITEBYTECODE"] = "1"
sys.dont_write_bytecode = True
sys.path.insert(0, HERE)

# pythonw: stdout/stderr нет — пишем в лог
_log = open(LOG_PATH, "a", encoding="utf-8", buffering=1)
sys.stdout = sys.stderr = _log
print(f"\n=== {time.strftime('%Y-%m-%d %H:%M:%S')} запуск, python {sys.version.split()[0]}")

# ---------- Win32 ----------
user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
shell32 = ctypes.WinDLL("shell32", use_last_error=True)

LRESULT = ctypes.c_ssize_t
WNDPROC = ctypes.WINFUNCTYPE(LRESULT, W.HWND, W.UINT, W.WPARAM, W.LPARAM)
WNDENUMPROC = ctypes.WINFUNCTYPE(W.BOOL, W.HWND, W.LPARAM)

WM_DESTROY, WM_CLOSE, WM_COMMAND, WM_TIMER = 0x0002, 0x0010, 0x0111, 0x0113
WM_LBUTTONUP, WM_RBUTTONUP, WM_CONTEXTMENU, WM_USER, WM_APP = 0x0202, 0x0205, 0x007B, 0x0400, 0x8000
WM_TRAY = WM_APP + 1        # события значка
WM_SHOW = WM_APP + 2        # второй экземпляр просит показать окно
WM_WAKE = WM_APP + 3        # фоновые потоки: «обнови подсказку / покажи уведомление»
NIN_BALLOONUSERCLICK = WM_USER + 5
NIM_ADD, NIM_MODIFY, NIM_DELETE = 0, 1, 2
NIF_MESSAGE, NIF_ICON, NIF_TIP, NIF_INFO = 0x1, 0x2, 0x4, 0x10
NIIF_USER, NIIF_LARGE_ICON = 0x4, 0x20
MF_STRING, MF_GRAYED, MF_SEPARATOR = 0x0, 0x1, 0x800
TPM_RIGHTBUTTON, TPM_RETURNCMD, TPM_NONOTIFY = 0x2, 0x100, 0x80
IMAGE_ICON, LR_LOADFROMFILE, LR_DEFAULTSIZE = 1, 0x10, 0x40
SW_RESTORE, SW_SHOW = 9, 5


class GUID(ctypes.Structure):
    _fields_ = [("Data1", W.DWORD), ("Data2", W.WORD), ("Data3", W.WORD), ("Data4", ctypes.c_ubyte * 8)]


class NOTIFYICONDATAW(ctypes.Structure):
    _fields_ = [("cbSize", W.DWORD), ("hWnd", W.HWND), ("uID", W.UINT), ("uFlags", W.UINT),
                ("uCallbackMessage", W.UINT), ("hIcon", W.HICON), ("szTip", W.WCHAR * 128),
                ("dwState", W.DWORD), ("dwStateMask", W.DWORD), ("szInfo", W.WCHAR * 256),
                ("uVersion", W.UINT), ("szInfoTitle", W.WCHAR * 64), ("dwInfoFlags", W.DWORD),
                ("guidItem", GUID), ("hBalloonIcon", W.HICON)]


class WNDCLASSW(ctypes.Structure):
    _fields_ = [("style", W.UINT), ("lpfnWndProc", WNDPROC), ("cbClsExtra", ctypes.c_int),
                ("cbWndExtra", ctypes.c_int), ("hInstance", W.HINSTANCE), ("hIcon", W.HICON),
                ("hCursor", W.HANDLE), ("hbrBackground", W.HBRUSH), ("lpszMenuName", W.LPCWSTR),
                ("lpszClassName", W.LPCWSTR)]


class POINT(ctypes.Structure):
    _fields_ = [("x", W.LONG), ("y", W.LONG)]


user32.DefWindowProcW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM]
user32.DefWindowProcW.restype = LRESULT
user32.RegisterClassW.argtypes = [ctypes.POINTER(WNDCLASSW)]
user32.CreateWindowExW.argtypes = [W.DWORD, W.LPCWSTR, W.LPCWSTR, W.DWORD, ctypes.c_int, ctypes.c_int,
                                   ctypes.c_int, ctypes.c_int, W.HWND, W.HMENU, W.HINSTANCE, W.LPVOID]
user32.CreateWindowExW.restype = W.HWND
user32.PostMessageW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM]
user32.FindWindowW.argtypes = [W.LPCWSTR, W.LPCWSTR]
user32.FindWindowW.restype = W.HWND
user32.LoadImageW.argtypes = [W.HINSTANCE, W.LPCWSTR, W.UINT, ctypes.c_int, ctypes.c_int, W.UINT]
user32.LoadImageW.restype = W.HANDLE
user32.CreatePopupMenu.restype = W.HMENU
user32.AppendMenuW.argtypes = [W.HMENU, W.UINT, ctypes.c_size_t, W.LPCWSTR]
user32.TrackPopupMenu.argtypes = [W.HMENU, W.UINT, ctypes.c_int, ctypes.c_int, ctypes.c_int, W.HWND, W.LPVOID]
user32.DestroyMenu.argtypes = [W.HMENU]
user32.SetForegroundWindow.argtypes = [W.HWND]
user32.ShowWindow.argtypes = [W.HWND, ctypes.c_int]
user32.IsIconic.argtypes = [W.HWND]
user32.IsWindowVisible.argtypes = [W.HWND]
user32.GetWindowThreadProcessId.argtypes = [W.HWND, ctypes.POINTER(W.DWORD)]
user32.EnumWindows.argtypes = [WNDENUMPROC, W.LPARAM]
user32.SetTimer.argtypes = [W.HWND, ctypes.c_size_t, W.UINT, W.LPVOID]
user32.GetCursorPos.argtypes = [ctypes.POINTER(POINT)]
user32.RegisterWindowMessageW.argtypes = [W.LPCWSTR]
user32.GetMessageW.argtypes = [ctypes.POINTER(W.MSG), W.HWND, W.UINT, W.UINT]
user32.TranslateMessage.argtypes = [ctypes.POINTER(W.MSG)]
user32.DispatchMessageW.argtypes = [ctypes.POINTER(W.MSG)]
user32.DestroyWindow.argtypes = [W.HWND]
user32.PostQuitMessage.argtypes = [ctypes.c_int]
user32.MessageBoxW.argtypes = [W.HWND, W.LPCWSTR, W.LPCWSTR, W.UINT]
user32.GetSystemMetrics.argtypes = [ctypes.c_int]
kernel32.CreateMutexW.argtypes = [W.LPVOID, W.BOOL, W.LPCWSTR]
kernel32.CreateMutexW.restype = W.HANDLE
kernel32.GetModuleHandleW.argtypes = [W.LPCWSTR]
kernel32.GetModuleHandleW.restype = W.HMODULE
shell32.Shell_NotifyIconW.argtypes = [W.DWORD, ctypes.POINTER(NOTIFYICONDATAW)]

try:  # чёткое меню и значок на экранах с масштабированием
    ctypes.windll.shcore.SetProcessDpiAwareness(2)
except Exception:
    pass


def message_box(text: str) -> None:
    user32.MessageBoxW(None, text, APP_NAME, 0x10)


# ---------- один экземпляр ----------
_mutex = kernel32.CreateMutexW(None, False, "Local\\MeetingsDigest")
if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
    hwnd = user32.FindWindowW(TRAY_CLASS, None)
    if hwnd and not BACKGROUND:
        user32.PostMessageW(hwnd, WM_SHOW, 0, 0)
    sys.exit(0)

# ---------- сервер в этом же процессе ----------
try:
    import server  # noqa: E402  (после настройки окружения)
    from digest import appsupport  # noqa: E402
except Exception:
    traceback.print_exc()
    message_box("Не удалось загрузить код приложения.\n\nЛог: " + LOG_PATH)
    sys.exit(1)


class _Server(server.ThreadingHTTPServer):
    allow_reuse_address = False  # на Windows SO_REUSEADDR позволяет занять уже занятый порт
    daemon_threads = True


def start_server():
    for port in range(8765, 8800):
        try:
            httpd = _Server(("127.0.0.1", port), server.Handler)
            break
        except OSError:
            continue
    else:
        raise RuntimeError("нет свободного порта 8765–8799")
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    if not os.environ.get("MD_NO_AUTO"):
        threading.Thread(target=server._auto_loop, daemon=True).start()
    print(f"сервер: http://127.0.0.1:{port}")
    return httpd, port


def api(path, body=None, timeout=60):
    import json
    req = urllib.request.Request(f"http://127.0.0.1:{PORT}{path}",
                                 data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        return json.loads(e.read() or b"{}")


# ---------- окно: Edge в режиме приложения ----------

def find_browser():
    import winreg
    for exe in ("msedge.exe", "chrome.exe"):
        for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                with winreg.OpenKey(root, rf"Software\Microsoft\Windows\CurrentVersion\App Paths\{exe}") as k:
                    p = winreg.QueryValue(k, None)
                    if p and os.path.isfile(p.strip('"')):
                        return p.strip('"')
            except OSError:
                pass
    for base in (os.environ.get("ProgramFiles(x86)"), os.environ.get("ProgramFiles"), os.environ.get("LOCALAPPDATA")):
        if base:
            for rel in (r"Microsoft\Edge\Application\msedge.exe", r"Google\Chrome\Application\chrome.exe"):
                p = os.path.join(base, rel)
                if os.path.isfile(p):
                    return p
    return None


class Window:
    def __init__(self):
        self.proc = None

    def alive(self):
        return self.proc is not None and self.proc.poll() is None

    def _hwnds(self):
        found = []
        pid = self.proc.pid

        def cb(h, _):
            p = W.DWORD()
            user32.GetWindowThreadProcessId(h, ctypes.byref(p))
            if p.value == pid and user32.IsWindowVisible(h):
                found.append(h)
            return True
        user32.EnumWindows(WNDENUMPROC(cb), 0)
        return found

    def show(self, command="", arg=""):
        """Показать окно; command — meeting / settings / help для страницы."""
        if self.alive():
            hs = self._hwnds()
            if hs:
                for h in hs[:1]:
                    if user32.IsIconic(h):
                        user32.ShowWindow(h, SW_RESTORE)
                    user32.ShowWindow(h, SW_SHOW)
                    user32.SetForegroundWindow(h)
                if command:
                    appsupport.UI.push(command, arg)
                return
        url = f"http://127.0.0.1:{PORT}/"
        if command:
            url += f"#{command}" + (f"={urllib.parse.quote(arg)}" if arg else "")
        browser = find_browser()
        if not browser:
            import webbrowser
            webbrowser.open(url)
            return
        self.proc = subprocess.Popen([
            browser, f"--app={url}", f"--user-data-dir={os.path.join(DATA_DIR, 'window')}",
            "--window-size=1320,880", "--no-first-run", "--no-default-browser-check",
            "--disable-features=Translate", "--disable-sync",
        ])

    def close(self):
        if self.alive():
            self.proc.terminate()


# ---------- значок в трее ----------
ID_OPEN, ID_EXTRACT, ID_SETTINGS, ID_HELP, ID_DATA, ID_LOG, ID_QUIT = range(100, 107)


class Tray:
    def __init__(self):
        self.window = Window()
        self.today = {}
        self.pending_notes = []   # (title, body, meeting) от фоновых потоков
        self.lock = threading.Lock()
        self.last_event = 0
        self.balloon_meeting = ""
        self.tip = APP_NAME
        hinst = kernel32.GetModuleHandleW(None)
        self._proc = WNDPROC(self.wndproc)  # держим ссылку, иначе сборщик мусора уберёт колбэк
        wc = WNDCLASSW(lpfnWndProc=self._proc, hInstance=hinst, lpszClassName=TRAY_CLASS)
        user32.RegisterClassW(ctypes.byref(wc))
        self.hwnd = user32.CreateWindowExW(0, TRAY_CLASS, APP_NAME, 0, 0, 0, 0, 0, None, None, hinst, None)
        self.taskbar_created = user32.RegisterWindowMessageW("TaskbarCreated")
        cx, cy = user32.GetSystemMetrics(49), user32.GetSystemMetrics(50)  # SM_CXSMICON, SM_CYSMICON
        self.icon = user32.LoadImageW(None, ICON_PATH, IMAGE_ICON, cx, cy, LR_LOADFROMFILE)
        self.big_icon = user32.LoadImageW(None, ICON_PATH, IMAGE_ICON, 64, 64, LR_LOADFROMFILE)
        self.add_icon()
        user32.SetTimer(self.hwnd, 1, 60_000, None)   # «сегодня» в подсказке
        user32.SetTimer(self.hwnd, 2, 20_000, None)   # события для уведомлений
        self.refresh_today()

    # --- значок ---
    def _nid(self, flags):
        nid = NOTIFYICONDATAW()
        nid.cbSize = ctypes.sizeof(NOTIFYICONDATAW)
        nid.hWnd = self.hwnd
        nid.uID = 1
        nid.uFlags = flags
        nid.uCallbackMessage = WM_TRAY
        nid.hIcon = self.icon
        nid.szTip = self.tip[:127]
        return nid

    def add_icon(self):
        shell32.Shell_NotifyIconW(NIM_ADD, ctypes.byref(self._nid(NIF_MESSAGE | NIF_ICON | NIF_TIP)))

    def set_tip(self, tip):
        self.tip = tip
        shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(self._nid(NIF_TIP)))

    def balloon(self, title, body, meeting=""):
        self.balloon_meeting = meeting
        nid = self._nid(NIF_INFO)
        nid.szInfoTitle = title[:63]
        nid.szInfo = body[:255]
        nid.dwInfoFlags = NIIF_USER | NIIF_LARGE_ICON
        nid.hBalloonIcon = self.big_icon
        shell32.Shell_NotifyIconW(NIM_MODIFY, ctypes.byref(nid))

    def notify_later(self, title, body, meeting=""):
        """Из фонового потока: уведомление покажет поток окна."""
        with self.lock:
            self.pending_notes.append((title, body, meeting))
        user32.PostMessageW(self.hwnd, WM_WAKE, 0, 0)

    # --- данные ---
    def refresh_today(self):
        def work():
            try:
                self.today = api("/api/today") or {}
            except Exception as e:
                print("today:", e)
            user32.PostMessageW(self.hwnd, WM_WAKE, 0, 0)
        threading.Thread(target=work, daemon=True).start()

    def today_line(self):
        d = self.today
        if not d:
            return "Сервер запускается…"
        if not d.get("me"):
            return "Выбери себя в окне приложения"
        line = f"Сегодня: {d.get('total', '—')} · встреч: {d.get('meetings', 0)}"
        if d.get("pending"):
            line += f" · без договорённостей: {d['pending']}"
        return line

    def job_line(self):
        job = (self.today or {}).get("job") or {}
        if not job.get("running"):
            return ""
        return f"{'Автоизвлечение' if job.get('auto') else 'Извлечение'}: {job.get('done', 0)}/{job.get('total', 0)}"

    def poll_events(self):
        for e in appsupport.EVENTS.after(self.last_event):
            self.last_event = max(self.last_event, e["id"])
            self.balloon(e["title"], e["body"], e.get("meeting", ""))
        self.refresh_today()

    def extract_now(self):
        def work():
            try:
                r = api("/api/run", {"me": (self.today or {}).get("me", "")})
                if r.get("error"):
                    self.notify_later(APP_NAME, r["error"])
                elif r.get("total") == 0:
                    self.notify_later(APP_NAME, "Новых встреч для извлечения нет.")
                else:
                    appsupport.UI.push("poll", "")
            except Exception as e:
                self.notify_later(APP_NAME, f"Ошибка: {e}")
            self.refresh_today()
        threading.Thread(target=work, daemon=True).start()

    # --- меню ---
    def menu(self):
        m = user32.CreatePopupMenu()
        user32.AppendMenuW(m, MF_STRING | MF_GRAYED, 0, self.today_line())
        job = self.job_line()
        if job:
            user32.AppendMenuW(m, MF_STRING | MF_GRAYED, 0, job)
        user32.AppendMenuW(m, MF_SEPARATOR, 0, None)
        user32.AppendMenuW(m, MF_STRING, ID_OPEN, "Открыть Meetings Digest")
        user32.AppendMenuW(m, MF_STRING | (MF_GRAYED if job else 0), ID_EXTRACT,
                           "Извлечь договорённости по новым встречам")
        user32.AppendMenuW(m, MF_SEPARATOR, 0, None)
        user32.AppendMenuW(m, MF_STRING, ID_SETTINGS, "Настройки…")
        user32.AppendMenuW(m, MF_STRING, ID_HELP, "Справка")
        user32.AppendMenuW(m, MF_STRING, ID_DATA, "Показать папку данных")
        user32.AppendMenuW(m, MF_STRING, ID_LOG, "Открыть лог")
        user32.AppendMenuW(m, MF_SEPARATOR, 0, None)
        user32.AppendMenuW(m, MF_STRING, ID_QUIT, "Выйти")
        pt = POINT()
        user32.GetCursorPos(ctypes.byref(pt))
        user32.SetForegroundWindow(self.hwnd)  # иначе меню не закроется по клику мимо
        cmd = user32.TrackPopupMenu(m, TPM_RIGHTBUTTON | TPM_RETURNCMD | TPM_NONOTIFY, pt.x, pt.y, 0, self.hwnd, None)
        user32.DestroyMenu(m)
        self.command(cmd)

    def command(self, cmd):
        if cmd == ID_OPEN:
            self.window.show()
        elif cmd == ID_EXTRACT:
            self.extract_now()
        elif cmd == ID_SETTINGS:
            self.window.show("settings")
        elif cmd == ID_HELP:
            self.window.show("help")
        elif cmd == ID_DATA:
            os.startfile(DATA_DIR)
        elif cmd == ID_LOG:
            os.startfile(LOG_PATH)
        elif cmd == ID_QUIT:
            user32.PostMessageW(self.hwnd, WM_CLOSE, 0, 0)

    # --- оконная процедура ---
    def wndproc(self, hwnd, msg, wp, lp):
        try:
            if msg == WM_TRAY:
                if lp == WM_LBUTTONUP:
                    self.window.show()
                elif lp in (WM_RBUTTONUP, WM_CONTEXTMENU):
                    self.menu()
                elif lp == NIN_BALLOONUSERCLICK and self.balloon_meeting:
                    self.window.show("meeting", self.balloon_meeting)
                return 0
            if msg == WM_SHOW:
                self.window.show()
                return 0
            if msg == WM_WAKE:
                with self.lock:
                    notes, self.pending_notes = self.pending_notes, []
                for n in notes:
                    self.balloon(*n)
                tip = self.today_line()
                job = self.job_line()
                self.set_tip(f"{APP_NAME}\n{tip}" + (f"\n{job}" if job else ""))
                return 0
            if msg == WM_TIMER:
                if wp == 1:
                    self.refresh_today()
                else:
                    self.poll_events()
                return 0
            if msg == self.taskbar_created:  # перезапустился проводник — значок пропал
                self.add_icon()
                return 0
            if msg == WM_CLOSE:
                shell32.Shell_NotifyIconW(NIM_DELETE, ctypes.byref(self._nid(0)))
                self.window.close()
                user32.DestroyWindow(hwnd)
                return 0
            if msg == WM_DESTROY:
                user32.PostQuitMessage(0)
                return 0
        except Exception:
            traceback.print_exc()
        return user32.DefWindowProcW(hwnd, msg, wp, lp)


def main():
    global PORT
    try:
        httpd, PORT = start_server()
    except Exception as e:
        traceback.print_exc()
        message_box(f"Не удалось запустить сервер: {e}\n\nЛог: {LOG_PATH}")
        return 1
    tray = Tray()
    if not BACKGROUND:
        tray.window.show()
    msg = W.MSG()
    while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
        user32.TranslateMessage(ctypes.byref(msg))
        user32.DispatchMessageW(ctypes.byref(msg))
    print("выход")
    httpd.shutdown()
    return 0


PORT = 0
if __name__ == "__main__":
    code = main()
    _log.flush()
    os._exit(code)
