import io
import ssl
import sys
import urllib.error
from unittest.mock import Mock

import pytest
from clinreport_core import database, service


def test_sheet_download_uses_verified_context_with_additional_ca(monkeypatch, tmp_path):
    cafile = tmp_path / 'lab.pem'
    context = ssl.create_default_context()
    load_ca = Mock()
    open_url = Mock(return_value=io.BytesIO(b'Gene,Disease\nA,Example\n'))
    monkeypatch.setenv(database.ANNOTATIONS_CA_FILE_ENV, str(cafile))
    monkeypatch.setattr(context, 'load_verify_locations', load_ca)
    monkeypatch.setattr(database.ssl, 'create_default_context', lambda: context)
    monkeypatch.setattr(database.urllib.request, 'urlopen', open_url)

    assert database._read_sheet('https://example.com/table.csv', 5) == {'Disease': {'A': 'Example'}}
    load_ca.assert_called_once_with(cafile=str(cafile))
    open_url.assert_called_once_with('https://example.com/table.csv', timeout=5, context=context)
    assert context.verify_mode == ssl.CERT_REQUIRED
    assert context.check_hostname


def test_missing_ca_file_fails_before_https_request(monkeypatch, tmp_path):
    monkeypatch.setenv(database.ANNOTATIONS_CA_FILE_ENV, str(tmp_path / 'missing.pem'))
    open_url = Mock()
    monkeypatch.setattr(database.urllib.request, 'urlopen', open_url)

    with pytest.raises(OSError, match=database.ANNOTATIONS_CA_FILE_ENV):
        database._read_sheet('https://example.com/table.csv', 5)
    open_url.assert_not_called()


def test_tls_warning_uses_the_certificate_reason_and_shows_paths_on_desktop(monkeypatch, caplog):
    error = ssl.SSLCertVerificationError('certificate verify failed')
    error.verify_message = 'unable to get local issuer certificate'
    wrapped = urllib.error.URLError(error)
    monkeypatch.setenv('SSL_CERT_FILE', '/test/missing.pem')
    monkeypatch.setenv('CLINREPORT_EDITION', 'desktop')

    warning = service._annotation_warning(wrapped)
    assert error.verify_message in warning
    assert '/test/missing.pem' in warning
    assert sys.executable in warning
    assert database.ANNOTATIONS_CA_FILE_ENV in warning

    monkeypatch.setenv('CLINREPORT_EDITION', 'server')
    assert '/test/missing.pem' not in service._annotation_warning(wrapped)
    assert '/test/missing.pem' in caplog.text
