"""SSRF guard: private IPv4 targets reached through IPv6 translation forms.

An IPv6 address can carry an IPv4 destination (IPv4-mapped, 6to4, Teredo,
NAT64). The guard checked only the IPv6 address's own flags, so
::ffff:10.0.0.1 or 64:ff9b::a9fe:a9fe (169.254.169.254, cloud metadata)
could pass. Carrier-grade NAT space (100.64.0.0/10) was also allowed.
"""
import pytest

from app.core.ssrf_guard import UnsafeUrlError, _is_blocked_ip, assert_public_url


@pytest.mark.parametrize("ip", [
    "::ffff:10.0.0.1",          # IPv4-mapped private
    "::ffff:127.0.0.1",         # IPv4-mapped loopback
    "2002:0a00:0001::",         # 6to4 wrapping 10.0.0.1
    "64:ff9b::a9fe:a9fe",       # NAT64 wrapping 169.254.169.254
    "2001:0:4136:e378:8000:63bf:f5ff:fffe",  # Teredo
    "100.64.0.1",               # carrier-grade NAT
    "fe80::1%eth0",             # link-local with zone id
])
def test_translated_or_non_global_addresses_are_blocked(ip):
    assert _is_blocked_ip(ip) is True


@pytest.mark.parametrize("ip", ["8.8.8.8", "::ffff:8.8.8.8", "2606:4700:4700::1111"])
def test_public_addresses_still_pass(ip):
    assert _is_blocked_ip(ip) is False


def test_literal_ipv4_mapped_url_is_rejected():
    with pytest.raises(UnsafeUrlError):
        assert_public_url("http://[::ffff:169.254.169.254]/latest/meta-data/")
