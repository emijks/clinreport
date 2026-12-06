from types import SimpleNamespace

from clinreport_oc_compat import _show_result_loading_errors
from werkzeug.test import Client
from werkzeug.wrappers import Response
from whitenoise import WhiteNoise


def test_result_loading_handler_is_served_with_upstream_viewer_script(tmp_path):
    viewer_dir = tmp_path / 'cravat' / 'webresult'
    script = viewer_dir / 'nocache' / 'js' / 'main.js'
    script.parent.mkdir(parents=True)
    script.write_bytes(b'function webresult_run() {}')
    (viewer_dir / 'index.html').write_bytes(b'<html>viewer</html>')
    upstream = WhiteNoise(Response(status=404), root=viewer_dir, prefix='/result/')
    module = SimpleNamespace(
        __file__=str(tmp_path / 'cravat' / 'gui' / '__init__.py'),
        build_app_instance=lambda is_multiuser: upstream,
    )
    _show_result_loading_errors(module)

    client = Client(module.build_app_instance(False))
    path = '/result/nocache/js/main.js'
    response = client.get(path + '?cache-buster=1')
    assert response.status_code == 200
    assert response.mimetype == 'application/javascript'
    assert response.data.startswith(script.read_bytes() + b'\n')
    assert b'ajaxPrefilter' in response.data
    assert client.head(path).data == b''
    assert client.get('/result/index.html').data == b'<html>viewer</html>'
    assert Client(module.build_app_instance(True)).get(path).data == script.read_bytes()
