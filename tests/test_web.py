import json
import threading
from http.server import ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from zanella_record.catalog import Catalog
from zanella_record.web import make_handler


def request(base, path, method="GET", data=None, origin=None):
    headers = {"Content-Type": "application/json"}
    if origin:
        headers["Origin"] = origin
    req = Request(base + path, data=json.dumps(data).encode() if data is not None else None,
                  headers=headers, method=method)
    try:
        with urlopen(req, timeout=3) as response:
            return response.status, json.loads(response.read())
    except HTTPError as exc:
        return exc.code, json.loads(exc.read())


def test_web_config_clip_delete_and_no_download(tmp_path):
    c = Catalog(tmp_path)
    ident, path = c.begin(100)
    path.write_bytes(b"SVO")
    c.finish(ident, 200)
    c.activity(150, 0, 100, "motion")
    c.reconcile(1000, 0)
    c.close()
    server = ThreadingHTTPServer(("127.0.0.1", 0), make_handler(tmp_path))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_port}"
    try:
        code, clips = request(base, "/api/clips")
        assert code == 200 and len(clips) == 1
        assert request(base, "/api/issues")[1] == []
        assert request(base, "/api/clips/" + ident)[0] == 404
        assert request(base, "/api/config", "PUT", {"roi": [[0, 0], [1, 0], [1, 1]]}, "http://evil.invalid")[0] == 403
        assert request(base, "/api/config", "PUT", {"roi": [[0, 0], [1, 0], [1, 1]]})[0] == 200
        assert request(base, "/api/clips/" + ident, "DELETE")[1]["deleted"]
        assert request(base, "/api/clips")[1] == []
    finally:
        server.shutdown()
        server.server_close()
