"""Exercise the packaged HTTP server and cache in an isolated container."""
import json
from pathlib import Path
import subprocess
import time
from urllib.request import Request, urlopen

root = Path('/usr/share/claude-usage')
cache = Path.home() / '.cache/claude-usage'
version = json.loads((root / 'chrome-extension/manifest.json').read_text())['version']
meter = {'pct': 42, 'label': 'Fable', 'reset': None, 'reset_minutes': 120}
payload = json.dumps({'meters': [meter], '_ext_version': version}).encode()
with subprocess.Popen(['python3', root / 'usage-server.py']) as server:
    try:
        for _ in range(100):
            if (cache / 'port').exists() or server.poll() is not None:
                break
            time.sleep(0.1)
        port = int((cache / 'port').read_text())
        request = Request(f'http://127.0.0.1:{port}/update', data=payload,
                          headers={'Content-Type': 'application/json'})
        with urlopen(request, timeout=10) as response:
            assert response.status == 200
        saved = json.loads((cache / 'usage.json').read_text())
        assert saved['meters'][0]['label'] == 'Fable' and saved['meters'][0]['pct'] == 42
        print('Installed server accepted and cached the probe')
    finally:
        server.terminate()
