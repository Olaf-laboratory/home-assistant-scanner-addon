#!/usr/bin/env python3
"""OLAF – Scanner: scan from a network scanner to PDF in Home Assistant.

Web page (ingress): Scan flatbed / Scan feeder, list of PDFs (open, download, copy to NAS, delete).
Scanner: SANE – sane-airscan (eSCL / WSD, most network scanners) and HPLIP (HP, incl. the proprietary plugin).
Device: option `device`, else detected from `scanner_ip` (hp-makeuri / eSCL), else the first `scanimage -L` device.
API: POST /scan?source=flatbed|adf&mode=Color|Gray|Lineart&resolution=N[&wait=1], GET /status, GET /list,
     GET /devices, POST /rescan_devices.
Clean-up: PDFs older than keep_days are deleted (0 = keep forever).
"""
import datetime
import glob
import html
import json
import os
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, quote, unquote, urlparse

OPT = json.load(open('/data/options.json'))
OUT = f"/media/{OPT.get('output_folder') or 'scans'}"
KEEP_DAYS = int(OPT.get('keep_days', 30))
PAPER = {'A4': 'A4', 'Letter': 'Letter', 'Legal': 'Legal'}.get(OPT.get('paper_size', 'A4'), 'A4')
PAGE_MM = {'A4': (210, 297), 'Letter': (215.9, 279.4), 'Legal': (215.9, 355.6)}[PAPER]
NAME_RE = re.compile(r'^scan_[0-9_-]+\.pdf$')
PORT = 8399
TOKEN = os.environ.get('SUPERVISOR_TOKEN', '')
LOCK, NAS_LOCK = threading.Lock(), threading.Lock()
STATE = {'busy': False, 'phase': '', 'last_file': None, 'last_error': None, 'last_time': None}
NAS = {'busy': False, 'phase': '', 'last_error': None, 'last_file': None, 'we_turned_on': False, 'timer': None}
UPLOADED_DB = '/data/uploaded.json'
DEVICES = {'list': [], 'selected': None, 'detected_at': None, 'online': False, 'log': ''}


def log(msg):
    print(f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S} {msg}", flush=True)


def run(cmd, timeout):
    try:
        p = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        return p.returncode, (p.stdout + p.stderr)[-3000:]
    except subprocess.TimeoutExpired:
        return 124, 'timeout'
    except FileNotFoundError as e:
        return 127, str(e)


# ---------- Device detection ----------
def write_airscan_conf(ip):
    """Tell sane-airscan about the scanner IP (eSCL on http and https) – works without mDNS."""
    conf = '/etc/sane.d/airscan.conf'
    lines = ['[devices]', f'"Network scanner {ip}" = http://{ip}/eSCL',
             f'"Network scanner {ip} (https)" = https://{ip}/eSCL', '', '[options]', 'discovery = enable', '']
    try:
        with open(conf, 'w') as f:
            f.write('\n'.join(lines))
    except OSError as e:
        log(f'airscan.conf: {e}')


def detect_devices():
    ip = (OPT.get('scanner_ip') or '').strip()
    found, logs = [], []
    if ip:
        write_airscan_conf(ip)
        rc, out = run(['hp-makeuri', '-s', ip], 60)
        m = re.search(r'(hpaio:/net/\S+)', out)
        if m:
            found.append({'device': m.group(1), 'name': 'HP (HPLIP) ' + ip})
        logs.append('hp-makeuri: ' + (m.group(1) if m else 'not an HP scanner / no answer'))
    rc, out = run(['scanimage', '-L'], 90)
    logs.append('scanimage -L:\n' + out.strip())
    for m in re.finditer(r"device `([^']+)' is a (.+)", out):
        dev, name = m.group(1), m.group(2).strip()
        if not any(d['device'] == dev for d in found):
            found.append({'device': dev, 'name': name})
    # prefer: explicit option → HP for the IP → eSCL for the IP → anything else
    def score(d):
        s = 0
        if ip and ip in d['device'] + d['name']:
            s -= 10
        if d['device'].startswith('hpaio'):
            s -= 2
        if 'https' in d['name']:
            s += 1
        return s
    found.sort(key=score)
    DEVICES.update(list=found, detected_at=datetime.datetime.now().isoformat(timespec='seconds'),
                   online=scanner_reachable(), log='\n'.join(logs)[-3000:])
    if OPT.get('device'):
        DEVICES['selected'] = OPT['device']
    elif not DEVICES['selected'] or DEVICES['selected'] not in [d['device'] for d in found]:
        DEVICES['selected'] = found[0]['device'] if found else None
    log(f"devices: {[d['device'] for d in found]} → using {DEVICES['selected']}")


def current_device():
    if not DEVICES['selected']:
        detect_devices()
    if not DEVICES['selected']:
        raise RuntimeError('No scanner found. Set "scanner_ip" (or "device") in the add-on configuration '
                           'and make sure the scanner is switched on.')
    return DEVICES['selected']


# ---------- Waiting for the scanner ----------
def scanner_reachable():
    ip = (OPT.get('scanner_ip') or '').strip()
    if not ip:
        return True
    for port in (80, 443, 8080, 8292, 9100, 631):
        try:
            with socket.create_connection((ip, port), timeout=1.5):
                return True
        except OSError:
            continue
    return False


def wait_ready():
    if scanner_reachable():
        return
    STATE['phase'] = 'Switch the scanner on – waiting until it is ready…'
    log('scanner not reachable, waiting')
    t0 = time.time()
    while time.time() - t0 < 600:
        if scanner_reachable():
            STATE['phase'] = 'Scanner is on, waiting for it to get ready…'
            time.sleep(20)
            return
        time.sleep(3)
    raise RuntimeError('The scanner did not appear within 10 minutes – is it switched on?')


# ---------- Scanning ----------
def source_name(dev, want_adf):
    """Find the right --source value for this device (names differ between backends)."""
    rc, out = run(['scanimage', '-d', dev, '-A'], 60)
    m = re.search(r'--source\s+([^\[\n]+)', out)
    opts = [o.strip() for o in m.group(1).split('|')] if m else []
    if not opts:
        return None
    if want_adf:
        for o in opts:
            if re.search(r'adf|feeder|automatic', o, re.I) and not re.search(r'duplex', o, re.I):
                return o
        return None
    for o in opts:
        if re.search(r'flatbed|platen|glass', o, re.I):
            return o
    return opts[0]


def scan_once(dev, source, mode, res, tmp):
    ext = 'png' if mode == 'Lineart' else 'jpeg'
    base = ['scanimage', '-d', dev, '--mode', mode, '--resolution', str(res), f'--format={ext}']
    src = source_name(dev, source == 'adf')
    if source == 'adf' and not src:
        raise RuntimeError('This scanner has no document feeder (ADF)')
    if src:
        base += ['--source', src]
    if source == 'adf':
        rc, out = run(base + [f'--batch={tmp}/p%03d.{ext}'], 1800)
    else:
        rc, out = run(base + ['-o', f'{tmp}/p001.{ext}'], 900)
    pages = [p for p in sorted(glob.glob(f'{tmp}/p*.{ext}')) if os.path.getsize(p) > 0]
    return pages, rc, out


def do_scan(source, mode, res):
    os.makedirs(OUT, exist_ok=True)
    wait_ready()
    if not OPT.get('device') and not DEVICES['online']:
        STATE['phase'] = 'Looking for the scanner…'
        detect_devices()  # first detection ran while the scanner was off
    dev = current_device()
    # try the selected device first, then the other detected ones (e.g. HPLIP vs. eSCL)
    candidates = [dev] + ([d['device'] for d in DEVICES['list'] if d['device'] != dev] if not OPT.get('device') else [])
    tmp = tempfile.mkdtemp()
    try:
        pages, rc, out = [], 0, ''
        for i, d in enumerate(candidates):
            STATE['phase'] = 'Scanning ' + ('the feeder' if source == 'adf' else 'the glass') + '…'
            pages, rc, out = scan_once(d, source, mode, res, tmp)
            if not pages and i == 0:  # some scanners don't answer the first request after waking up
                time.sleep(10)
                pages, rc, out = scan_once(d, source, mode, res, tmp)
            if pages:
                if d != DEVICES['selected']:
                    log(f'switching to working device {d}')
                    DEVICES['selected'] = d
                break
            if source == 'adf' and re.search(r'empty|no docs|no more', out, re.I):
                raise RuntimeError('The document feeder is empty')
            log(f'{d}: no page (rc={rc}) {out.strip()[-200:]}')
        if not pages:
            if re.search(r'invalid argument|not supported', out, re.I) and mode == 'Lineart':
                raise RuntimeError('This scanner does not support the "Text" mode – use Black & white')
            raise RuntimeError(f'No page scanned (rc={rc}): {out.strip()[-400:]}')
        STATE['phase'] = 'Saving the PDF…'
        name = datetime.datetime.now().strftime('scan_%Y-%m-%d_%H-%M-%S.pdf')
        w, h = PAGE_MM
        rc2, out2 = run(['python3', '-m', 'img2pdf', '--pagesize', f'{w}mmx{h}mm', '--fit', 'into',
                         '-o', f'{OUT}/{name}'] + pages, 300)
        if rc2:
            raise RuntimeError(f'img2pdf: {out2.strip()}')
        return name, len(pages)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def scan_job(source, mode, res):
    try:
        name, n = do_scan(source, mode, res)
        STATE.update(last_file=name, last_error=None)
        log(f'OK {name} ({n} page(s))')
        return {'file': name, 'pages': n, 'url': f"/media/local/{os.path.basename(OUT)}/{name}"}
    except Exception as e:  # noqa: BLE001
        STATE.update(last_error=str(e))
        log(f'ERROR {e}')
        return {'error': str(e)}
    finally:
        STATE.update(busy=False, phase='', last_time=datetime.datetime.now().isoformat(timespec='seconds'))
        LOCK.release()


# ---------- Home Assistant API ----------
def ha(method, path, data=None):
    req = urllib.request.Request(f'http://supervisor/core/api{path}', method=method,
                                 headers={'Authorization': f'Bearer {TOKEN}', 'Content-Type': 'application/json'},
                                 data=json.dumps(data).encode() if data is not None else None)
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read() or b'null')


# ---------- NAS (SMB) ----------
def nas_on():
    return bool(OPT.get('nas_enabled') and OPT.get('nas_host') and OPT.get('nas_share'))


def uploaded():
    try:
        return json.load(open(UPLOADED_DB))
    except Exception:  # noqa: BLE001
        return {}


def mark_uploaded(name):
    d = uploaded()
    d[name] = datetime.datetime.now().isoformat(timespec='seconds')
    json.dump(d, open(UPLOADED_DB, 'w'))


def nas_reachable():
    try:
        with socket.create_connection((OPT['nas_host'], 445), timeout=2):
            return True
    except OSError:
        return False


def nas_power(service):
    sw = OPT.get('nas_power_switch')
    if sw:
        ha('POST', f"/services/{sw.split('.')[0]}/{service}", {'entity_id': sw})


def nas_schedule_off():
    if not NAS['we_turned_on'] or not OPT.get('nas_power_switch'):
        return

    def off():
        if NAS_LOCK.locked():
            return nas_schedule_off()
        try:
            log('switching the NAS off')
            nas_power('turn_off')
        except Exception as e:  # noqa: BLE001
            log(f'NAS switch-off failed: {e}')
        NAS.update(we_turned_on=False, timer=None)

    NAS['timer'] = threading.Timer(int(OPT.get('nas_off_minutes', 2)) * 60, off)
    NAS['timer'].daemon = True
    NAS['timer'].start()


def nas_job(name):
    try:
        if NAS['timer']:
            NAS['timer'].cancel()
            NAS['timer'] = None
        if not nas_reachable():
            if not OPT.get('nas_power_switch'):
                raise RuntimeError(f"NAS {OPT['nas_host']} is not reachable")
            NAS['phase'] = 'Switching the NAS on…'
            nas_power('turn_on')
            NAS['we_turned_on'] = True
            NAS['phase'] = 'Waiting for the NAS to start (1–2 min)…'
            t0 = last = time.time()
            while time.time() - t0 < 360 and not nas_reachable():
                time.sleep(4)
                if time.time() - last > 60:  # the NAS may have missed the wake-up packet
                    nas_power('turn_on')
                    last = time.time()
            if not nas_reachable():
                raise RuntimeError('The NAS did not start within 6 minutes')
            time.sleep(15)
        NAS['phase'] = f'Copying {name} to the NAS…'
        share = f"//{OPT['nas_host']}/{OPT['nas_share']}"
        d = OPT.get('nas_folder') or ''
        auth = '/tmp/nas.auth'
        with open(auth, 'w') as f:
            f.write(f"username = {OPT.get('nas_user') or 'guest'}\npassword = {OPT.get('nas_password') or ''}\n")
        os.chmod(auth, 0o600)
        cmd = (f'mkdir "{d}"; cd "{d}"; ' if d else '') + f'lcd "{OUT}"; put "{name}"; ls "{name}"'
        rc, out = 1, ''
        for _ in range(3):
            rc, out = run(['smbclient', share, '-A', auth, '-c', cmd], 300)
            if rc == 0 and name in out:
                break
            time.sleep(10)
        os.remove(auth)
        if not (rc == 0 and name in out):
            raise RuntimeError(f'Copy failed: {out.strip()[-300:]}')
        mark_uploaded(name)
        NAS.update(last_error=None, last_file=name)
        log(f'NAS OK {name}')
    except Exception as e:  # noqa: BLE001
        NAS['last_error'] = str(e)
        log(f'NAS ERROR {e}')
    finally:
        NAS.update(busy=False, phase='')
        NAS_LOCK.release()
        nas_schedule_off()


# ---------- Clean-up ----------
def cleanup():
    while True:
        if KEEP_DAYS > 0:
            limit = time.time() - KEEP_DAYS * 86400
            for f in glob.glob(f'{OUT}/scan_*.pdf'):
                try:
                    if os.path.getmtime(f) < limit:
                        os.remove(f)
                        log(f'deleted old scan {os.path.basename(f)}')
                except OSError:
                    pass
        time.sleep(3600)


def list_scans():
    files = []
    for f in glob.glob(f'{OUT}/scan_*.pdf'):
        st = os.stat(f)
        files.append((st.st_mtime, os.path.basename(f), st.st_size))
    return sorted(files, reverse=True)


# ---------- Web page ----------
PAGE = """<!DOCTYPE html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>Scanner</title>
<style>
:root{--bg:#f0f2f5;--card:#fff;--text:#212121;--muted:#777;--line:#e5e5e5;--btn:#03a9f4}
@media (prefers-color-scheme: dark){:root{--bg:#111;--card:#1c1c1e;--text:#eee;--muted:#888;--line:#2c2c2e}}
body{font-family:system-ui,-apple-system,Segoe UI,Roboto,sans-serif;margin:0;padding:16px;background:var(--bg);color:var(--text)}
main{max-width:760px;margin:0 auto}
h1{font-size:22px;margin:0 0 12px} h1 small{font-size:13px;font-weight:400;color:var(--muted)}
.card{background:var(--card);border-radius:14px;padding:16px;margin-bottom:14px;box-shadow:0 1px 3px rgba(0,0,0,.08)}
.row{display:flex;flex-wrap:wrap;gap:10px;align-items:center}
button{font-size:17px;border:0;border-radius:12px;padding:16px 20px;background:var(--btn);color:#fff;cursor:pointer;flex:1;min-width:150px}
button:disabled{opacity:.4}
select{font-size:15px;padding:10px;border-radius:10px;background:transparent;color:var(--text);border:1px solid var(--line)}
select option{color:#000}
#st{margin-top:12px;min-height:22px;color:#2e7d32} #st.err{color:#e53935}
table{width:100%;border-collapse:collapse}
td{padding:10px 4px;border-top:1px solid var(--line);vertical-align:middle}
td.a{text-align:right;white-space:nowrap}
a{color:#0288d1;text-decoration:none;margin-left:12px} a.del{color:#e53935}
.ok{color:#43a047;margin-left:12px}
small,.hint{color:var(--muted);font-size:13px}
details{margin-top:10px} pre{white-space:pre-wrap;font-size:12px;color:var(--muted)}
</style></head><body><main>
<h1>🖨️ Scanner <small>by OLAF</small></h1>
<div class="card">
 <div class="row">
  <button id="b1" onclick="scan('flatbed')">Scan glass</button>
  <button id="b2" onclick="scan('adf')">Scan feeder</button>
 </div>
 <div class="row" style="margin-top:12px">
  <select id="mode">__MODES__</select>
  <select id="res">__RES__</select>
 </div>
 <div id="st"></div>
 <details><summary class="hint">Scanner: __DEV__</summary>
  <div class="row" style="margin-top:8px"><select id="dev">__DEVOPTS__</select>
  <a href="#" onclick="rescan();return false">Search again</a></div>
  <pre>__DEVLOG__</pre></details>
</div>
<div class="card"><table>__ROWS__</table>
<small>__KEEP__ Files: <code>__OUT__</code> (Media → My media).</small></div>
</main>
<script>
let wasBusy=false,wasNas=false;
function setBusy(b){b1.disabled=b;b2.disabled=b;}
function st(t,e){const s=document.getElementById('st');s.textContent=t;s.className=e?'err':'';}
async function scan(src){
  setBusy(true);st('Starting…');
  const x=await fetch('scan?source='+src+'&mode='+mode.value+'&resolution='+res.value,{method:'POST'});
  if(x.status==409){st('The scanner is busy',1);}
  wasBusy=true;poll();
}
async function poll(){
  const s=await (await fetch('status')).json();
  if(s.busy){wasBusy=true;setBusy(true);st(s.phase||'Working…');setTimeout(poll,1500);return;}
  setBusy(false);
  if(wasBusy){wasBusy=false;if(s.last_error){st('Error: '+s.last_error,1);}else{location.reload();}}
}
async function tonas(f){
  const x=await fetch('tonas?f='+encodeURIComponent(f),{method:'POST'});
  if(x.status==409){st('A copy to the NAS is already running',1);return;}
  if(!x.ok){st((await x.json()).error,1);return;}
  wasNas=true;pollNas();
}
async function pollNas(){
  const s=await (await fetch('nas_status')).json();
  if(s.busy){wasNas=true;st(s.phase||'Copying to the NAS…');setTimeout(pollNas,2000);return;}
  if(wasNas){wasNas=false;if(s.last_error){st('NAS: '+s.last_error,1);}else{location.reload();}}
}
async function del(f){if(!confirm('Delete '+f+'?'))return;await fetch('delete?f='+encodeURIComponent(f),{method:'POST'});location.reload();}
async function rescan(){st('Searching for scanners…');await fetch('rescan_devices',{method:'POST'});location.reload();}
document.getElementById('dev').addEventListener('change',async e=>{await fetch('select_device?d='+encodeURIComponent(e.target.value),{method:'POST'});location.reload();});
poll();pollNas();
</script></body></html>"""


def opts(values, selected):
    return ''.join(f'<option value="{html.escape(str(v))}"{" selected" if str(v) == str(selected) else ""}>'
                   f'{html.escape(str(label))}</option>' for v, label in values)


def render_page():
    rows, up = [], uploaded()
    for mtime, name, size in list_scans():
        q = quote(name)
        when = datetime.datetime.fromtimestamp(mtime).strftime('%Y-%m-%d %H:%M')
        nas = ''
        if nas_on():
            nas = ('<span class="ok">✓ on NAS</span>' if name in up else
                   f'<a href="#" onclick="tonas(\'{html.escape(name)}\');return false">To NAS</a>')
        rows.append(f'<tr><td>{html.escape(when)}<br><small>{size // 1024} kB</small></td>'
                    f'<td class="a"><a href="files/{q}" target="_blank">Open</a><a href="files/{q}?dl=1">Download</a>'
                    f'{nas}<a class="del" href="#" onclick="del(\'{html.escape(name)}\');return false">Delete</a></td></tr>')
    if not rows:
        rows.append('<tr><td><small>No scans yet.</small></td></tr>')
    modes = [('Color', 'Colour'), ('Gray', 'Black & white (grey)'), ('Lineart', 'Text (pure black/white)')]
    res = [(r, f'{r} dpi' + (' – documents' if r == 300 else ' – photos' if r == 600 else ' – very slow' if r == 1200 else ''))
           for r in (150, 200, 300, 600, 1200)]
    devs = DEVICES['list'] or [{'device': DEVICES['selected'] or '', 'name': 'none found'}]
    keep = f'Scans are deleted after {KEEP_DAYS} days.' if KEEP_DAYS > 0 else 'Scans are kept forever.'
    return (PAGE.replace('__ROWS__', ''.join(rows)).replace('__KEEP__', keep).replace('__OUT__', html.escape(OUT))
            .replace('__MODES__', opts(modes, OPT.get('default_mode', 'Color')))
            .replace('__RES__', opts(res, OPT.get('default_resolution', 300)))
            .replace('__DEV__', html.escape(DEVICES['selected'] or 'not found'))
            .replace('__DEVOPTS__', opts([(d['device'], f"{d['name']} – {d['device']}") for d in devs], DEVICES['selected']))
            .replace('__DEVLOG__', html.escape(DEVICES['log'])))


class H(BaseHTTPRequestHandler):
    def _send(self, code, body, ctype='application/json', extra=None):
        if isinstance(body, (dict, list)):
            body = json.dumps(body, ensure_ascii=False)
        if isinstance(body, str):
            body = body.encode()
        self.send_response(code)
        self.send_header('Content-Type', ctype)
        self.send_header('Content-Length', str(len(body)))
        self.send_header('Cache-Control', 'no-store')
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def allowed(self):
        # host network: only HA ingress (172.30.32.2) and local add-ons/HA core (172.30.32.0/23) may talk to us
        ip = self.client_address[0]
        return ip.startswith('172.30.32.') or ip.startswith('172.30.33.') or ip == '127.0.0.1'

    def do_GET(self):
        if not self.allowed():
            return self._send(403, {'error': 'use Home Assistant'})
        u = urlparse(self.path)
        p = u.path
        if p in ('/', ''):
            return self._send(200, render_page(), 'text/html; charset=utf-8')
        if p == '/status':
            return self._send(200, STATE)
        if p == '/nas_status':
            return self._send(200, {k: v for k, v in NAS.items() if k != 'timer'})
        if p == '/list':
            return self._send(200, [{'file': n, 'size': s, 'mtime': int(m)} for m, n, s in list_scans()])
        if p == '/devices':
            return self._send(200, DEVICES)
        if p.startswith('/files/'):
            name = unquote(os.path.basename(p[len('/files/'):]))
            f = f'{OUT}/{name}'
            if not NAME_RE.match(name) or not os.path.isfile(f):
                return self._send(404, {'error': 'file not found'})
            disp = 'attachment' if parse_qs(u.query).get('dl') else 'inline'
            return self._send(200, open(f, 'rb').read(), 'application/pdf',
                              {'Content-Disposition': f'{disp}; filename="{name}"'})
        self._send(404, {'error': 'not found'})

    def do_POST(self):
        if not self.allowed():
            return self._send(403, {'error': 'use Home Assistant'})
        u = urlparse(self.path)
        q = parse_qs(u.query)
        if u.path == '/delete':
            name = os.path.basename((q.get('f') or [''])[0])
            f = f'{OUT}/{name}'
            if NAME_RE.match(name) and os.path.isfile(f):
                os.remove(f)
                log(f'deleted {name}')
                return self._send(200, {'deleted': name})
            return self._send(404, {'error': 'file not found'})
        if u.path == '/rescan_devices':
            detect_devices()
            return self._send(200, DEVICES)
        if u.path == '/select_device':
            d = (q.get('d') or [''])[0]
            if d in [x['device'] for x in DEVICES['list']]:
                DEVICES['selected'] = d
                log(f'device selected: {d}')
                return self._send(200, {'selected': d})
            return self._send(400, {'error': 'unknown device'})
        if u.path == '/tonas':
            name = os.path.basename((q.get('f') or [''])[0])
            if not (NAME_RE.match(name) and os.path.isfile(f'{OUT}/{name}')):
                return self._send(404, {'error': 'file not found'})
            if not nas_on():
                return self._send(400, {'error': 'NAS is not configured in the add-on'})
            if not NAS_LOCK.acquire(blocking=False):
                return self._send(409, {'error': 'copy already running'})
            NAS.update(busy=True, phase='starting', last_error=None)
            threading.Thread(target=nas_job, args=(name,), daemon=True).start()
            return self._send(202, {'started': True})
        if u.path != '/scan':
            return self._send(404, {'error': 'not found'})
        source = 'adf' if (q.get('source') or [''])[0] == 'adf' else 'flatbed'
        mode = (q.get('mode') or [OPT.get('default_mode', 'Color')])[0]
        if mode not in ('Gray', 'Color', 'Lineart'):
            mode = OPT.get('default_mode', 'Color')
        try:
            res = int((q.get('resolution') or [OPT.get('default_resolution', 300)])[0])
        except ValueError:
            res = 300
        if res not in (75, 100, 150, 200, 300, 600, 1200):
            res = 300
        if not LOCK.acquire(blocking=False):
            return self._send(409, {'error': 'scanner busy'})
        STATE.update(busy=True, phase='starting', last_error=None)
        if (q.get('wait') or [''])[0] == '1':
            r = scan_job(source, mode, res)
            return self._send(500 if 'error' in r else 200, r)
        threading.Thread(target=scan_job, args=(source, mode, res), daemon=True).start()
        self._send(202, {'started': True})

    def log_message(self, *a):
        pass


if __name__ == '__main__':
    log(f"OLAF Scanner: ip={OPT.get('scanner_ip') or '-'} device={OPT.get('device') or 'auto'} out={OUT} "
        f"keep={KEEP_DAYS}d nas={'on' if nas_on() else 'off'} token={'yes' if TOKEN else 'NO'} TZ={os.environ.get('TZ')}")
    threading.Thread(target=detect_devices, daemon=True).start()
    threading.Thread(target=cleanup, daemon=True).start()
    ThreadingHTTPServer(('0.0.0.0', PORT), H).serve_forever()
