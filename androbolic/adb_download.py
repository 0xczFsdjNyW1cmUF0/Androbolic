"""Bounded HTTPS downloads for both host ADB installers."""

import http.client
import urllib.request

from .adb_tools import CheckupError


class HttpsRedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not newurl.startswith("https://"):
            raise CheckupError("ADB download redirected outside HTTPS.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def download_https(url, destination, *, limit, timeout):
    if not url.startswith("https://"):
        raise CheckupError("ADB downloads require HTTPS.")
    opener = urllib.request.build_opener(HttpsRedirectHandler())
    try:
        with opener.open(url, timeout=timeout) as response, destination.open("xb") as output:
            for chunk in iter(lambda: response.read(128 * 1024), b""):
                limit -= len(chunk)
                if limit < 0:
                    raise CheckupError("Unexpected ADB download size.")
                output.write(chunk)
    except http.client.HTTPException as error:
        raise CheckupError("Incomplete or invalid response while downloading ADB.") from error
