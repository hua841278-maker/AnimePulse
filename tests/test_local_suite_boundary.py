"""The repository's default test command must not import root VPS diagnostics."""
from configparser import ConfigParser
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]


def test_default_pytest_collection_only_imports_regression_suites():
    config = ConfigParser()
    config.read(ROOT / 'pytest.ini', encoding='utf-8')
    assert config.get('pytest', 'testpaths', fallback='').split() == ['automation/tests', 'tests']


def test_credentials_and_local_cache_are_ignored_by_the_repository():
    lines = set((ROOT / '.gitignore').read_text(encoding='utf-8').splitlines())
    assert {'.env', '.env.*', 'keys/', '__pycache__/', '.pytest_cache/'} <= lines
