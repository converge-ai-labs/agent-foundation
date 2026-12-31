"""CLI help and non-worker startup defer optional runtime dependencies."""

import subprocess
import sys
import textwrap


def test_service_imports_search_and_kubernetes_only_on_demand():
    script = textwrap.dedent("""
        import sys
        from a13n_service.cli import main

        try:
            main(['--help'])
        except SystemExit as exc:
            assert exc.code == 0
        else:
            raise AssertionError('CLI help did not exit')
        assert not any(name.startswith(('bitwarden_sdk', 'onepassword')) for name in sys.modules)

        import a13n_service.app
        assert 'kubernetes_asyncio' not in sys.modules
        assert 'jieba' not in sys.modules
        from a13n_service.runs.search import words
        assert words('Postgres C++ C#', document=False) == ('c', 'c#', 'c++', 'postgres')
        assert 'jieba' not in sys.modules
        assert '南京' in words('南京', document=False)
        assert 'jieba' in sys.modules
        assert 'kubernetes_asyncio' not in sys.modules
    """)
    result = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=30)
    assert result.returncode == 0, result.stderr
    assert "Usage:" in result.stdout
