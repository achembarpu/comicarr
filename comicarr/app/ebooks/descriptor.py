#  Copyright (C) 2025–2026 Comicarr contributors
#
#  This file is part of Comicarr.
#
#  Comicarr is free software: you can redistribute it and/or modify
#  it under the terms of the GNU General Public License as published by
#  the Free Software Foundation, either version 3 of the License, or
#  (at your option) any later version.

"""Bounded descriptor delivery from explicitly trusted, public HTTPS indexers."""

import http.client
import ipaddress
import re
import socket
import ssl
from time import monotonic
from urllib.parse import urlsplit

from requests.certs import where

_HOST = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?")
SSL_CONTEXT = ssl.create_default_context(cafile=where())


class DescriptorError(ValueError):
    pass


def normalize_hosts(raw):
    hosts = list(dict.fromkeys(host.strip().lower() for host in raw.split(",") if host.strip()))
    if len(hosts) > 16 or any(len(host) > 253 or not _HOST.fullmatch(host) for host in hosts):
        raise ValueError("Enter up to 16 exact provider hostnames, separated by commas.")
    return ",".join(hosts)


def provider_target(url, hosts):
    try:
        parts = urlsplit(url)
        if (
            parts.scheme != "https"
            or parts.username is not None
            or parts.password is not None
            or parts.port not in (443, None)
            or parts.hostname not in hosts.split(",")
            or parts.fragment
        ):
            return None
        return parts
    except ValueError:
        return None


class _PinnedHttps(http.client.HTTPSConnection):
    """Connect to the checked address while retaining the provider's TLS hostname."""

    def __init__(self, hostname, address):
        super().__init__(hostname, 443, timeout=8, context=SSL_CONTEXT)
        self.address = address

    def connect(self):
        raw = socket.create_connection((self.address, 443), self.timeout)
        try:
            self.sock = SSL_CONTEXT.wrap_socket(raw, server_hostname=self.host)
        except BaseException:
            raw.close()
            raise


def fetch(target, byte_limit):
    try:
        addresses = {result[4][0] for result in socket.getaddrinfo(target.hostname, 443, type=socket.SOCK_STREAM)}
        resolved = [ipaddress.ip_address(address) for address in addresses]
        if not resolved or any(not address.is_global or address.is_multicast for address in resolved):
            raise DescriptorError("The provider download host did not resolve exclusively to public addresses.")
        destination = sorted(addresses, key=lambda address: (":" in address, address))[0]
        connection = _PinnedHttps(target.hostname, destination)
        deadline = monotonic() + 15
        try:
            path = target.path or "/"
            if target.query:
                path += "?" + target.query
            connection.request("GET", path)
            with connection.getresponse() as response:
                if response.status != 200:
                    raise DescriptorError(f"The provider descriptor request returned HTTP {response.status}.")
                data = bytearray()
                while chunk := response.read1(65536):
                    data.extend(chunk)
                    if len(data) > byte_limit or monotonic() >= deadline:
                        raise DescriptorError("The provider descriptor exceeded the download limit.")
                return bytes(data)
        finally:
            connection.close()
    except (OSError, http.client.HTTPException) as e:
        raise DescriptorError("Could not retrieve the descriptor from the trusted provider.") from e
