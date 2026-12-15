from urllib.parse import unquote


_SENSITIVE_FILENAMES = {
    "authorized_keys",
    "caddyfile",
    "config.php",
    "docker-compose.yml",
    "docker-compose.yaml",
    "dockerfile",
    "id_dsa",
    "id_rsa",
    "known_hosts",
    "nginx.conf",
    "package-lock.json",
    "package.json",
    "pipfile",
    "pipfile.lock",
    "pnpm-lock.yaml",
    "poetry.lock",
    "pyproject.toml",
    "requirements.txt",
    "tsconfig.json",
    "vite.config.js",
    "web.config",
    "wp-login.php",
    "xmlrpc.php",
    "yarn.lock",
}

_SENSITIVE_DIRECTORIES = {
    "phpmyadmin",
    "pma",
    "server-status",
    "vendor",
    "wp-admin",
    "wp-content",
    "wp-includes",
}


def is_disallowed_public_path(raw_path: str) -> bool:
    """Return True for paths that should never be served by the public SPA fallback."""
    if not raw_path:
        return False

    path = unquote(raw_path).replace("\\", "/").lstrip("/")
    parts = [part for part in path.split("/") if part and part != "."]

    for part in parts:
        lower_part = part.lower()
        if lower_part == ".well-known":
            continue
        if lower_part.startswith("."):
            return True
        if lower_part in _SENSITIVE_FILENAMES:
            return True
        if lower_part in _SENSITIVE_DIRECTORIES:
            return True

    return False
