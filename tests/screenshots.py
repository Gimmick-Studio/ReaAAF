"""Opens the two real ReaAAF windows (Windows only, no REAPER needed) and saves them as PNG.

    python tests/screenshots.py reaper_reaaaf-x64.dll docs
"""
import ctypes as C, os, sys, tempfile, threading, time
from ctypes import wintypes as W
from PIL import ImageGrab

dll_path, out = os.path.abspath(sys.argv[1]), sys.argv[2]
os.makedirs(out, exist_ok=True)
C.windll.user32.SetProcessDPIAware()

res = tempfile.mkdtemp()
os.makedirs(os.path.join(res, "UserPlugins", "reaaaf"))
open(os.path.join(res, "UserPlugins", "reaaaf", "reaaaf.exe"), "wb").close()  # only has to exist
res_buf, empty = C.create_string_buffer(res.encode()), C.create_string_buffer(b"")
VP = C.c_void_p
STUB = C.CFUNCTYPE(VP, VP, VP, VP, VP)


def pick_file(buf, *_):
    C.memmove(buf, b"C:\\demo.aaf\0", 12)
    return 1


special = {
    "GetResourcePath": STUB(lambda *a: C.addressof(res_buf)),
    "GetExtState": STUB(lambda *a: C.addressof(empty)),  # -> default options
    "GetUserFileNameForRead": STUB(pick_file),
    "EnumProjects": STUB(lambda *a: 1),
}
default = STUB(lambda *a: 0)
hooks, cmds = {}, {}


@C.CFUNCTYPE(C.c_int, C.c_char_p, VP)
def register(name, ptr):
    if name == b"command_id":
        cmds[C.string_at(ptr)] = 50001 + len(cmds)
        return 50000 + len(cmds)
    hooks[name] = ptr
    return 1


@C.CFUNCTYPE(VP, C.c_char_p)
def get_func(name):
    return C.cast(special.get(name.decode(), default), VP).value


class Info(C.Structure):
    _fields_ = [("version", C.c_int), ("hwnd", VP), ("Register", VP), ("GetFunc", VP)]


dll = C.CDLL(dll_path)
info = Info(0x20E, None, C.cast(register, VP), C.cast(get_func, VP))
entry = dll.ReaperPluginEntry
entry.argtypes = [VP, VP]
assert entry(dll._handle, C.byref(info)) == 1, "extension did not load"
hook = C.CFUNCTYPE(C.c_bool, C.c_int, C.c_int)(hooks[b"hookcommand"])
u = C.windll.user32
u.FindWindowW.restype = W.HWND
u.PostMessageW.argtypes = [W.HWND, W.UINT, W.WPARAM, W.LPARAM]
ok = []


def shoot(title, path):
    for _ in range(100):
        h = u.FindWindowW(None, title)
        if h:
            break
        time.sleep(0.1)
    else:
        os._exit(2)
    u.SetWindowPos(W.HWND(h), W.HWND(-1), 200, 150, 0, 0, 1)
    u.SetForegroundWindow(W.HWND(h))
    time.sleep(1.5)
    r = W.RECT()
    C.windll.dwmapi.DwmGetWindowAttribute(W.HWND(h), 9, C.byref(r), C.sizeof(r))  # frame without shadow
    ImageGrab.grab((r.left, r.top, r.right, r.bottom)).save(path)
    ok.append(path)
    u.PostMessageW(h, 0x10, 0, 0)  # WM_CLOSE = cancel


for cmd, title, name in ((b"REAAAF_IMPORT", "ReaAAF - Import AAF", "import.png"),
                         (b"REAAAF_EXPORT", "ReaAAF - Export AAF", "export.png")):
    t = threading.Thread(target=shoot, args=(title, os.path.join(out, name)))
    t.start()
    hook(cmds[cmd], 0)
    t.join()
assert len(ok) == 2
print(ok)
os._exit(0)
