"""Materials Studio Hub: Windows system tray, local Origin, opt-in verified update."""
import ctypes
import hashlib
import json
import logging
import os
import re
import subprocess
import sys
import tempfile
import threading
import urllib.parse
import urllib.request
import webbrowser
from pathlib import Path

VERSION = '1.1.2'
REPO = 'curry920603-afk/materials-studio'
RELEASES = 'https://github.com/' + REPO + '/releases'
API = 'https://api.github.com/repos/' + REPO + '/releases?per_page=30'
ROOT = Path(os.environ.get('LOCALAPPDATA', str(Path.home()))) / 'MaterialsStudioHub'
ROOT.mkdir(parents=True, exist_ok=True)
if sys.stdout is None:
    sys.stdout = open(ROOT/'hub.log', 'a', encoding='utf-8', buffering=1)
if sys.stderr is None:
    sys.stderr = sys.stdout
logging.basicConfig(stream=sys.stderr, level=logging.INFO)
UPDATE_LOCK = threading.Lock()
ASSET = 'MaterialsStudioHub-Setup.exe'
VERSION_RE = re.compile(r'v?(\d+)\.(\d+)\.(\d+)')
HOSTS = {'github.com','api.github.com','release-assets.githubusercontent.com','objects.githubusercontent.com','github-releases.githubusercontent.com'}

def version(tag):
    m = VERSION_RE.fullmatch(str(tag))
    return tuple(map(int, m.groups())) if m else None

def message(text, title='Materials Studio Hub', flags=0):
    return ctypes.windll.user32.MessageBoxW(None, text, title, flags | 0x10000)

def request(url, max_bytes):
    u = urllib.parse.urlparse(url)
    if u.scheme != 'https' or u.hostname not in HOSTS:
        raise ValueError('Unexpected release URL')
    req = urllib.request.Request(url, headers={'User-Agent':'MaterialsStudioHub/'+VERSION, 'Accept':'application/octet-stream'})
    with urllib.request.urlopen(req, timeout=30) as response:
        final = urllib.parse.urlparse(response.geturl())
        if final.scheme != 'https' or final.hostname not in HOSTS:
            raise ValueError('Unexpected release redirect')
        data = response.read(max_bytes + 1)
        if len(data) > max_bytes:
            raise ValueError('Release file is too large')
        return data

def available_release():
    req = urllib.request.Request(API, headers={'User-Agent':'MaterialsStudioHub/'+VERSION,'Accept':'application/vnd.github+json'})
    with urllib.request.urlopen(req, timeout=15) as response:
        final = urllib.parse.urlparse(response.geturl())
        if final.scheme != 'https' or final.hostname != 'api.github.com':
            raise ValueError('Unexpected API redirect')
        raw = response.read(2_000_001)
    if len(raw) > 2_000_000:
        raise ValueError('Release metadata too large')
    releases = json.loads(raw)
    candidates = []
    for r in releases:
        tag = r.get('tag_name', '')
        v = version(tag)
        if r.get('draft') or not v or v <= version(VERSION):
            continue
        names = {a.get('name') for a in r.get('assets', [])}
        if {ASSET, 'SHA256.txt'} <= names:
            candidates.append((v, tag, bool(r.get('prerelease'))))
    return max(candidates, default=None)

def download_update(tag):
    if not version(tag):
        raise ValueError('Invalid release tag')
    base = RELEASES + '/download/' + urllib.parse.quote(tag, safe='') + '/'
    digest = request(base + 'SHA256.txt', 4096).decode('ascii').strip().split()
    if len(digest) != 2 or digest[1].lstrip('*') != ASSET or not re.fullmatch(r'[0-9A-Fa-f]{64}', digest[0]):
        raise ValueError('Invalid release SHA256 manifest')
    data = request(base + ASSET, 500_000_000)
    if hashlib.sha256(data).hexdigest() != digest[0].lower():
        raise ValueError('Installer checksum mismatch')
    folder = Path(tempfile.mkdtemp(prefix='update-', dir=ROOT))
    target = folder / ASSET
    target.write_bytes(data)
    return target

def acquire_instance():
    """Keep a session-local named mutex handle alive for the entire launcher lifetime."""
    from ctypes import wintypes
    kernel = ctypes.WinDLL('kernel32', use_last_error=True)
    create = kernel.CreateMutexW
    create.argtypes = (ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR)
    create.restype = wintypes.HANDLE
    close = kernel.CloseHandle
    close.argtypes = (wintypes.HANDLE,)
    close.restype = wintypes.BOOL
    ctypes.set_last_error(0)
    handle = create(None, False, r'Local\MaterialsStudioHub.SingleInstance')
    error = ctypes.get_last_error()
    if not handle:
        raise ctypes.WinError(error)
    if error == 183:  # ERROR_ALREADY_EXISTS
        close(handle)
        return None
    return handle

def release_instance(handle):
    from ctypes import wintypes
    close = ctypes.WinDLL('kernel32', use_last_error=True).CloseHandle
    close.argtypes = (wintypes.HANDLE,)
    close.restype = wintypes.BOOL
    close(handle)

def reopen_existing():
    # No new tray icon or server. The original instance owns the local endpoint.
    webbrowser.open('http://127.0.0.1:8765/')

def main():
    import origin_hub as hub
    import iv_overlay
    iv_overlay.install(hub)
    import pystray
    from PIL import Image, ImageDraw
    from http.server import HTTPServer
    try:
        server = HTTPServer(('127.0.0.1',hub.PORT),hub.Handler)
    except OSError:
        message('Port 8765 is already in use. Close the previous Hub or open its existing workspace.\n8765 已被使用，請關閉舊版 Hub，或使用已開啟的工作站。')
        return
    try:
        hub.pages = hub.load_pages()
    except Exception as e:
        server.server_close()
        message(str(e))
        return
    pending = []
    stopping = threading.Event()

    def open_site(*_):
        webbrowser.open(hub.LOCAL+'/')

    def stop(*_):
        if not stopping.is_set():
            stopping.set()
            threading.Thread(target=server.shutdown,daemon=True).start()

    def update(quiet=False):
        if not UPDATE_LOCK.acquire(blocking=False):
            return
        try:
            if stopping.is_set():
                return
            r = available_release()
            if not r:
                if not quiet:
                    message('Hub is up to date. / 已是最新版。')
                return
            _, tag, preview = r
            text = ('Available Hub '+tag+(' (preview)' if preview else '')+
                    '. Download the unsigned installer and verify its SHA256?\n'
                    '發現新版 '+tag+('（預覽版）' if preview else '')+
                    '。是否下載未簽章安裝程式並驗證 SHA256？')
            if message(text, flags=0x24) != 6 or stopping.is_set():
                return
            installer = download_update(tag)
            text = ('Checksum verified. Save your Origin projects and export any unsaved web data before continuing.\n'
                    'Install now? This exits Hub, detaches Origin and opens the installer wizard.\n'
                    '已核對 SHA256。請先儲存 Origin 專案並匯出網頁資料。'
                    '是否結束 Hub、解除 Origin 連線並開啟安裝精靈？')
            if message(text, flags=0x24) == 6 and not stopping.is_set():
                pending.append(installer)
                stop()
        except Exception as e:
            logging.exception('Update check failed')
            if not quiet:
                message('Update failed / 更新失敗：\n'+str(e))
        finally:
            UPDATE_LOCK.release()

    img = Image.new('RGB',(64,64),'#142b3c')
    draw = ImageDraw.Draw(img)
    draw.line([(15,48),(15,16),(32,37),(49,16),(49,48)],fill='#8fd4ce',width=6)
    icon = pystray.Icon('MaterialsStudioHub',img,'Materials Studio Hub '+VERSION,menu=pystray.Menu(
        pystray.MenuItem('Open workspace / 開啟工作站',open_site,default=True),
        pystray.MenuItem('Check update / 檢查更新',lambda *_:threading.Thread(target=update,daemon=True).start()),
        pystray.MenuItem('Exit Hub / 結束',stop)))
    icon.run_detached()
    threading.Timer(.5,open_site).start()
    timer = threading.Timer(3,lambda:update(True))
    timer.daemon = True
    timer.start()
    try:
        server.serve_forever()
    finally:
        stopping.set()
        timer.cancel()
        # Remove the notification-area icon before potentially slow COM cleanup.
        try:
            icon.visible = False
        except Exception:
            logging.exception('Tray hide failed')
        try:
            icon.stop()
        except Exception:
            logging.exception('Tray stop failed')
        try:
            hub.disconnect_origin()
        except Exception:
            logging.exception('Origin detach failed')
        finally:
            server.server_close()
    if pending:
        try:
            subprocess.Popen([str(pending[0])])
        except Exception as e:
            message('Could not open installer / 無法開啟安裝程式：\n'+str(e))

def self_test():
    import origin_hub as h
    import pystray
    import originpro
    from PIL import Image
    assert version('v1.2.3') == (1,2,3)
    assert version('../bad') is None
    first = acquire_instance()
    assert first, 'Unexpected existing Hub in clean test runner'
    try:
        assert acquire_instance() is None, 'Duplicate instance was permitted'
    finally:
        release_instance(first)
    again = acquire_instance()
    assert again, 'Instance guard was not released'
    release_instance(again)
    import iv_overlay
    iv_overlay.self_test()
    iv_overlay.install(h)
    assert h._iv_overlay_installed
    assert h.LOCAL == 'http://127.0.0.1:8765'
    assert h.validate_plot({'mode':'iv','measured':[[0,0],[1,1]],'x_label':'Voltage (V)','y_label':'Current (A)'})
    return 0

if __name__ == '__main__':
    if '--self-test' in sys.argv:
        sys.exit(self_test())
    instance = None
    try:
        instance = acquire_instance()
        if instance is None:
            reopen_existing()
        else:
            main()
    except Exception as e:
        logging.exception('Hub startup failed')
        message(str(e))
        sys.exit(1)
    finally:
        if instance:
            release_instance(instance)
