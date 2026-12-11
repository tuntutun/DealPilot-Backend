"""Versioned boundary between algorithms and the device-owning backend."""
API_VERSION = 1
REQUIRED_HOST_METHODS = ('_call', '_parallel', '_capture', '_execute', '_recognize',
                         '_wait_loaded', '_human', '_save', '_check', '_finish',
                         '_fresh_for_action', '_native_search_url', '_submit_background')


def validate_host(host_type):
    missing = [name for name in REQUIRED_HOST_METHODS if not callable(getattr(host_type, name, None))]
    if missing:
        raise TypeError('Algorithm host API v1 is missing: ' + ', '.join(missing))
