"""http_get com prazo total: uma fonte lenta não pode atrasar a coleta."""

import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

from indicadores import util  # noqa: E402
from indicadores.util import http_get, http_json  # noqa: E402


class Servidor(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Length", "50")
        self.end_headers()
        try:
            if self.path == "/ok":
                self.wfile.write(b"x" * 50)
            elif self.path == "/cortado":
                self.wfile.write(b"x" * 10)
            else:  # um byte por vez: nunca estoura o timeout de cada leitura
                for _ in range(50):
                    self.wfile.write(b"x")
                    time.sleep(0.1)
        except (BrokenPipeError, ConnectionResetError):
            pass

    def log_message(self, *a):
        pass


@pytest.fixture
def base(monkeypatch):
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    srv = ThreadingHTTPServer(("127.0.0.1", 0), Servidor)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{srv.server_port}"
    srv.shutdown()


def test_resposta_completa_dentro_do_prazo(base):
    assert http_get(f"{base}/ok", prazo=5) == b"x" * 50


def test_fonte_lenta_para_no_prazo_total(base):
    t0 = time.monotonic()
    with pytest.raises(RuntimeError, match="TimeoutError"):
        http_get(f"{base}/lento", timeout=2, prazo=1)
    assert time.monotonic() - t0 < 2


def test_resposta_cortada_nao_e_aceita(base):
    with pytest.raises(RuntimeError, match="ConnectionError"):
        http_get(f"{base}/cortado", prazo=1)


def test_dominio_bloqueado_nao_repete_esperas(monkeypatch):
    chamadas, esperas = [], []
    corpo = {"v": b"<html>bloqueado</html>"}
    monkeypatch.setattr(util, "_BLOQUEADOS", set())
    monkeypatch.setattr(util, "http_get", lambda url, **kw: chamadas.append(url) or corpo["v"])
    monkeypatch.setattr(util.time, "sleep", esperas.append)

    with pytest.raises(RuntimeError, match="não é JSON"):
        http_json("https://api.bcb.gov.br/a")
    assert (len(chamadas), esperas) == (4, [5, 10, 15])

    with pytest.raises(RuntimeError, match="não é JSON"):
        http_json("https://olinda.bcb.gov.br/b")  # mesmo domínio: uma tentativa, sem espera
    assert (len(chamadas), esperas) == (5, [5, 10, 15])

    corpo["v"] = b"[1]"  # o bloqueio acabou: volta ao normal
    assert http_json("https://api.bcb.gov.br/c") == [1]
    assert util._BLOQUEADOS == set()
