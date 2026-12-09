from subprocess import CompletedProcess, TimeoutExpired

import pytest

from api.services import media_inspector_pdf as pdf


def test_native_helper_version_uses_fixed_environment(monkeypatch):
    def execute(argv, **options):
        assert argv == [pdf.HELPER, '--version']
        assert options['timeout'] == 2
        assert options['input'] == b''
        assert options['close_fds'] is True
        assert options['env'] == {'PATH': '/usr/bin:/bin', 'LC_ALL': 'C', 'HOME': '/nonexistent'}
        return CompletedProcess(argv, 0, b'12.3.0\n')

    monkeypatch.setattr(pdf.subprocess, 'run', execute)
    assert pdf.inspector_qpdf_version() == '12.3.0'


@pytest.mark.parametrize('failure', ['missing', 'timeout', 'nonzero', 'invalid-version'])
def test_native_helper_errors_fail_closed(monkeypatch, failure):
    def execute(argv, **options):
        if failure == 'missing':
            raise OSError('helper missing')
        if failure == 'timeout':
            raise TimeoutExpired(argv, options['timeout'])
        return CompletedProcess(argv, 1 if failure == 'nonzero' else 0, b'invalid\n')

    monkeypatch.setattr(pdf.subprocess, 'run', execute)
    with pytest.raises(pdf.DerivativeError, match='content_media_derivative_invalid'):
        pdf.inspector_qpdf_version()


@pytest.mark.parametrize(('source', 'output', 'error'), [
    (None, b'', 'content_limit_exceeded'),
    (b'', b'', 'content_limit_exceeded'),
    (b'x' * 65, b'', 'content_limit_exceeded'),
    (b'%PDF-1.7 /JavaScript', b'', 'content_media_active_document'),
    (b'%PDF-1.7 ordinary', b'', 'content_media_derivative_invalid'),
    (b'%PDF-1.7 ordinary', b'x' * 65, 'content_media_derivative_invalid'),
    (b'%PDF-1.7 ordinary', b'%PDF-1.7 /JavaScript', 'content_media_derivative_invalid'),
    (b'%PDF-1.7 ordinary', b'%PDF-1.7 flattened', None),
])
def test_native_preview_validates_inputs_and_outputs(monkeypatch, source, output, error):
    calls = []

    def execute(arguments, data, timeout):
        calls.append((arguments, data, timeout))
        return output

    monkeypatch.setattr(pdf, 'MAX_DERIVATIVE_BYTES', 64)
    monkeypatch.setattr(pdf, '_execute', execute)
    if error:
        with pytest.raises(pdf.DerivativeError, match=error):
            pdf.generate_inspector_pdf_preview(content=source)
        if error != 'content_media_derivative_invalid':
            assert not calls
    else:
        assert pdf.generate_inspector_pdf_preview(content=source) == pdf.SafeDerivative(
            output, 'application/pdf', None, None,
        )
        assert calls == [([], source, 10)]
