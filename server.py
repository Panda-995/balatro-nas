import hashlib
import io
import json
import os
import shutil
import tempfile
import threading
import time
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path, PurePosixPath
from urllib.parse import urlsplit
from urllib.request import urlopen
from zipfile import BadZipFile, ZipFile


MAX_SAVE_BYTES = 8 * 1024 * 1024
SAVE_API = '/api/save'
BOOTSTRAP = b'window.__atbBootstrap();'
STARTUP = b'window.BalatroNasSave.start(window.__atbBootstrap);'
UPSTREAM_COMMIT = '10fbbb4e9f049d09bf0e2338787cb34dbfff516c'
UPSTREAM_ARCHIVE = f'https://codeload.github.com/ns2250225/Balatro/zip/{UPSTREAM_COMMIT}'


class MissingGameFiles(ValueError):
    pass


def load_game(source):
    source = source.resolve()

    def has_game(web):
        return all((web / name).is_file() for name in (
            'index.html', 'src/host/core.js', 'assets/lua_bundle.js',
        ))

    if has_game(source / 'web'):
        web = source / 'web'
    elif has_game(source):
        web = source
    else:
        matches = [path for path in source.glob('*/web') if has_game(path)]
        if len(matches) > 1:
            raise ValueError(f'Multiple game folders under {source}. Point BALATRO_SOURCE to one checkout.')
        if not matches:
            raise MissingGameFiles(
                f'Game files missing under {source}. Set BALATRO_SOURCE to the host folder '
                'containing web/index.html, web/src and web/assets, or mount the web folder itself.'
            )
        web = matches[0]

    index = (web / 'index.html').read_bytes()
    core = (web / 'src' / 'host' / 'core.js').read_bytes()
    if index.count(BOOTSTRAP) != 1 or b'root.__atbStore' not in core:
        raise ValueError(f'Unsupported upstream checkout in {web}. See the revision in README.md.')
    script = b'<script src="/nas-save-sync.js"></script>\n<script>'
    return web.resolve(), index.replace(b'<script>', script, 1).replace(BOOTSTRAP, STARTUP, 1)


def install_game(source):
    name = f'Balatro-{UPSTREAM_COMMIT}'
    destination = source / name
    if destination.exists():
        load_game(destination)
        return

    with tempfile.TemporaryDirectory(prefix='.balatro-install-', dir=source) as directory:
        staging = Path(directory)
        archive_path = staging / 'upstream.zip'
        project = staging / name
        with urlopen(UPSTREAM_ARCHIVE, timeout=30) as response, archive_path.open('wb') as archive:
            shutil.copyfileobj(response, archive)
        with ZipFile(archive_path) as archive:
            for member in archive.infolist():
                path = PurePosixPath(member.filename)
                if path.parts[:2] != (name, 'web') or member.is_dir():
                    continue
                if '..' in path.parts or '\\' in member.filename:
                    raise ValueError(f'Invalid path in upstream archive: {member.filename}')
                target = staging.joinpath(*path.parts)
                target.parent.mkdir(parents=True, exist_ok=True)
                with archive.open(member) as data, target.open('xb') as output:
                    shutil.copyfileobj(data, output)
        load_game(project)
        try:
            project.rename(destination)
        except OSError:
            if not destination.is_dir():
                raise
            load_game(destination)


def use_runtime_user(source, data):
    if os.name != 'posix' or os.geteuid() != 0:
        return
    uid = int(os.environ.get('BALATRO_UID', '1000'))
    gid = int(os.environ.get('BALATRO_GID', '1000'))
    for directory in (source, data):
        try:
            if directory.stat().st_uid == 0 and not any(directory.iterdir()):
                os.chown(directory, uid, gid)
        except OSError as error:
            print(f'Cannot prepare {directory}: {error}')
    os.setgroups([])
    os.setgid(gid)
    os.setuid(uid)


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


class BalatroServer(ThreadingHTTPServer):
    def __init__(self, address, source, data):
        self.source = source
        self.data = data
        self.web = None
        self.setup_error = None
        self.install_status = None
        self.setup_lock = threading.Lock()
        self.script = Path(__file__).with_name('save-sync.js').read_bytes()
        super().__init__(address, Handler)

    def ready(self):
        with self.setup_lock:
            if self.web is not None:
                return True
            try:
                web, index = load_game(self.source)
                saves = SaveFile(self.data)
            except (ValueError, OSError) as error:
                message = f'Balatro setup incomplete: {error}'
                if self.setup_error != message:
                    print(message)
                    self.setup_error = message
                return False
            self.index = index
            self.saves = saves
            self.web = web
            print(f'Loaded game files from {web}, saves in {saves.path}')
            return True

    def install_missing_game(self):
        try:
            load_game(self.source)
        except MissingGameFiles:
            pass
        except (OSError, ValueError):
            return  # The existing checkout needs attention. Leave its files in place.
        else:
            return

        for attempt in range(1, 4):
            self.install_status = f'Downloading the pinned upstream web files from GitHub ({attempt}/3).'
            print(self.install_status)
            try:
                install_game(self.source)
            except (OSError, ValueError, BadZipFile) as error:
                self.install_status = f'Upstream download or installation failed: {error}'
                print(self.install_status)
                if attempt < 3:
                    time.sleep(5 * attempt)
                continue
            self.install_status = None
            self.ready()
            return


class Handler(SimpleHTTPRequestHandler):
    def blob(self, payload, media_type, revision=None, status=200):
        self.send_response(status)
        self.send_header('Content-Type', media_type)
        self.send_header('Content-Length', str(len(payload)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('X-Content-Type-Options', 'nosniff')
        if revision is not None:
            self.send_header('ETag', revision)
        self.end_headers()
        return io.BytesIO(payload)

    def send_head(self):
        if not self.server.ready():
            message = self.server.setup_error
            if self.server.install_status:
                message = f'{message}\n\n{self.server.install_status}'
            return self.blob(message.encode('utf-8'), 'text/plain; charset=utf-8', status=503)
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
        self.directory = str(self.server.web)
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
        if not self.server.ready():
            self.send_error(503, 'Balatro setup incomplete')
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
    source = Path(os.environ.get('BALATRO_SOURCE_DIR', '/upstream'))
    data = Path(os.environ.get('BALATRO_DATA_DIR', '/data'))
    use_runtime_user(source, data)
    address = os.environ.get('BALATRO_LISTEN', '0.0.0.0'), 8080
    with BalatroServer(address, source, data) as server:
        print(f'Listening on {server.server_address[0]}:{server.server_port}')
        if os.environ.get('BALATRO_AUTO_INSTALL') == '1':
            threading.Thread(target=server.install_missing_game, daemon=True).start()
        server.ready()
        server.serve_forever()


if __name__ == '__main__':
    main()
