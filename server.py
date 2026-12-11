import hashlib
import io
import json
import os
import tempfile
import threading
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlsplit


MAX_SAVE_BYTES = 8 * 1024 * 1024
SAVE_API = '/api/save'
BOOTSTRAP = b'window.__atbBootstrap();'
STARTUP = b'window.BalatroNasSave.start(window.__atbBootstrap);'


def validate_save(payload):
    try:
        files = json.loads(payload.decode('utf-8'))
    except RecursionError as error:
        raise ValueError('Save data is too deeply nested') from error
    if not isinstance(files, dict) or any(not isinstance(value, str) for value in files.values()):
        raise ValueError('Expected a JSON object with string values')


def etag(payload):
    return '"' + hashlib.sha256(payload).hexdigest() + '"'


class SaveFile:
    def __init__(self, directory):
        self.path = directory / 'balatro-save.json'
        self.lock = threading.Lock()
        with tempfile.NamedTemporaryFile(dir=directory):
            self.read()

    def read(self):
        try:
            with self.path.open('rb') as file:
                payload = file.read(MAX_SAVE_BYTES + 1)
        except FileNotFoundError:
            return b'{}'
        if len(payload) > MAX_SAVE_BYTES:
            raise ValueError('Save file exceeds the size limit')
        validate_save(payload)
        return payload

    def write_if_current(self, expected, payload):
        with self.lock:
            current = self.read()
            if current == payload:
                return etag(current)  # A retry after a successful write whose response was lost.
            if expected != etag(current):
                return None
            file = tempfile.NamedTemporaryFile(dir=self.path.parent, delete=False)
            temporary = Path(file.name)
            try:
                with file:
                    file.write(payload)
                    file.flush()
                    os.fsync(file.fileno())
                os.replace(temporary, self.path)
                if os.name == 'posix':
                    directory = os.open(self.path.parent, os.O_RDONLY | os.O_DIRECTORY)
                    try:
                        os.fsync(directory)
                    finally:
                        os.close(directory)
            finally:
                temporary.unlink(missing_ok=True)
            return etag(payload)


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *args):
        super().__init__(*args, directory=str(args[2].web))

    def blob(self, payload, media_type, revision=None):
        self.send_response(200)
        self.send_header('Content-Type', media_type)
        self.send_header('Content-Length', str(len(payload)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        if revision is not None:
            self.send_header('ETag', revision)
        self.end_headers()
        return io.BytesIO(payload)

    def send_head(self):
        url = urlsplit(self.path)
        if url.path in ('/', '/index.html', '/web/', '/web/index.html'):
            return self.blob(self.server.index, 'text/html; charset=utf-8')
        if url.path == '/nas-save-sync.js':
            return self.blob(self.server.script, 'text/javascript; charset=utf-8')
        if url.path == SAVE_API:
            try:
                payload = self.server.saves.read()
            except (ValueError, OSError) as error:
                self.log_error('Cannot read save: %s', error)
                self.send_error(503, 'Save unavailable')
                return None
            return self.blob(payload, 'application/json', etag(payload))

        if url.path.startswith('/web/'):
            self.path = self.path[len('/web'):]
        file = Path(self.translate_path(self.path)).resolve()
        allowed = any(file.is_relative_to(self.server.web / part) for part in ('assets', 'src'))
        if allowed and file.is_file():
            return super().send_head()
        self.send_error(404)
        return None

    def do_PUT(self):
        if self.path != SAVE_API:
            self.send_error(404)
            return
        if self.headers.get('Sec-Fetch-Site', 'same-origin') != 'same-origin':
            self.send_error(403)
            return
        if self.headers.get_content_type() != 'application/json':
            self.send_error(415)
            return
        expected = self.headers.get('If-Match')
        if expected is None:
            self.send_error(428, 'If-Match is required')
            return
        try:
            size = int(self.headers.get('Content-Length', '0'))
        except ValueError:
            size = 0
        if size < 1 or size > MAX_SAVE_BYTES:
            self.send_error(413 if size > MAX_SAVE_BYTES else 400)
            return

        try:
            payload = self.rfile.read(size)
            if len(payload) != size:
                raise ValueError('Incomplete request body')
            validate_save(payload)
        except (ValueError, OSError):
            self.send_error(400, 'Invalid save data')
            return
        try:
            revision = self.server.saves.write_if_current(expected, payload)
        except (ValueError, OSError) as error:
            self.log_error('Cannot write save: %s', error)
            self.send_error(503, 'Save unavailable')
            return
        if revision is None:
            self.send_error(412, 'Another session updated the save')
            return
        self.send_response(204)
        self.send_header('ETag', revision)
        self.send_header('Cache-Control', 'no-store')
        self.end_headers()

    def setup(self):
        self.request.settimeout(20)
        super().setup()

    def log_request(self, code='-', size='-'):
        if str(code).startswith(('4', '5')):
            super().log_request(code, size)


def main():
    web = (Path(os.environ.get('BALATRO_SOURCE_DIR', '/upstream')) / 'web').resolve()
    saves = SaveFile(Path(os.environ.get('BALATRO_DATA_DIR', '/data')))
    index = (web / 'index.html').read_bytes()
    core = (web / 'src' / 'host' / 'core.js').read_bytes()
    if index.count(BOOTSTRAP) != 1 or b'root.__atbStore' not in core:
        raise ValueError('Unsupported upstream checkout. See the revision in README.md.')
    script = b'<script src="/nas-save-sync.js"></script>\n<script>'
    index = index.replace(b'<script>', script, 1).replace(BOOTSTRAP, STARTUP, 1)
    with ThreadingHTTPServer((os.environ.get('BALATRO_LISTEN', '0.0.0.0'), 8080), Handler) as server:
        server.web = web
        server.saves = saves
        server.index = index
        server.script = Path(__file__).with_name('save-sync.js').read_bytes()
        print(f'Listening on {server.server_address[0]}:{server.server_port}, saves in {saves.path}')
        server.serve_forever()


if __name__ == '__main__':
    main()
