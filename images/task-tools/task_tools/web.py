"""HTTP with the rules of every step: no redirect, no proxy, a size limit and a time limit."""

import http.client
import ssl
import time
import urllib.error
import urllib.request

from .errors import Refused


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    # A redirect would carry the credential of the request to another host.
    def redirect_request(self, *args):
        return None


def tls_context(ca_file):
    return ssl.create_default_context(cafile=ca_file or None)


def request(url, *, method="GET", headers=None, data=None, ca_file="", max_bytes, seconds, into=None):
    """Returns the status and the body. `data` can be a file. The body of a 200 goes to the file `into`, if there is one."""
    opener = urllib.request.build_opener(
        _NoRedirect, urllib.request.ProxyHandler({}), urllib.request.HTTPSHandler(context=tls_context(ca_file)))
    end = time.monotonic() + seconds
    message = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    try:
        with _open(opener, message, seconds) as answer:
            body, size = bytearray(), 0
            while part := answer.read1(1 << 16):
                if into and answer.status == 200:
                    into.write(part)
                else:
                    body += part
                size += len(part)
                if size > max_bytes:
                    raise Refused("the answer of the server is too large")
                if time.monotonic() > end:
                    raise Refused("the server took too long")
            if answer.length:
                raise Refused("the answer of the server stopped early")
            return answer.status, bytes(body)
    except (OSError, http.client.HTTPException) as error:
        raise Refused(f"the server cannot be reached ({type(error).__name__})") from None


def _open(opener, message, seconds):
    try:
        return opener.open(message, timeout=seconds)
    except urllib.error.HTTPError as answer:
        return answer
