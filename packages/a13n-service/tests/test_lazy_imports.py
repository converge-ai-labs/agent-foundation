"""Non-worker startup imports neither the search dictionary nor the Kubernetes client."""

import subprocess
import sys
import textwrap


def test_service_imports_search_and_kubernetes_only_on_demand():
    script = textwrap.dedent("""
        import sys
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
    subprocess.run([sys.executable, "-c", script], check=True, capture_output=True, text=True, timeout=30)
