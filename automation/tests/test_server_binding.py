import api_server


def test_api_server_binds_to_loopback_by_default():
    assert api_server.API_HOST == "127.0.0.1"
