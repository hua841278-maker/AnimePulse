from security import is_disallowed_public_path


def test_blocks_hidden_and_encoded_secret_paths():
    assert is_disallowed_public_path("/.env")
    assert is_disallowed_public_path("/%2eenv")
    assert is_disallowed_public_path("/.git/config")
    assert is_disallowed_public_path("/admin/.env.local")


def test_blocks_common_source_config_files():
    assert is_disallowed_public_path("/package.json")
    assert is_disallowed_public_path("/vite.config.js")
    assert is_disallowed_public_path("/docker-compose.yml")


def test_blocks_common_non_app_probe_paths():
    assert is_disallowed_public_path("/wp-login.php")
    assert is_disallowed_public_path("/xmlrpc.php")
    assert is_disallowed_public_path("/phpmyadmin")


def test_allows_public_spa_and_well_known_paths():
    assert not is_disallowed_public_path("/")
    assert not is_disallowed_public_path("/en/post/example-slug")
    assert not is_disallowed_public_path("/.well-known/acme-challenge/token")
