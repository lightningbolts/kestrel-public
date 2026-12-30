"""Georgia's TLS chain (K-704, decision 0685).

On 2026-12-09 www.legis.ga.gov moved to a GoDaddy DV R1v1 leaf whose root, GoDaddy TLS Root CA - R1,
is not in the worker's store, and the server stopped sending the cross-signed R1 to the worker.
Every ga-legis run failed with "unable to get local issuer certificate". These tests pin the two
certificates added for the host and check that they link the recorded leaf to Go Daddy Root
Certificate Authority - G2, a system root, without allowing a partial chain. No network.
"""

from __future__ import annotations

import hashlib
import ssl
from pathlib import Path

from kestrel_ingest.tls import GODADDY_DV_R1V1, GODADDY_TLS_ROOT_R1_G2, INTERMEDIATES, context_for

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "k704"
DV_SHA256 = "7a43bc7747d0633fbd90ff900c9242417c027dbdca05af72da9a70e3518dbe2e"
R1_G2_SHA256 = "7bcb0f2f2d1031a6af8d61baa835d2835a3b8bcc26d94a3b048b1655fb81298c"


def _decode(tmp_path: Path, name: str, pem: str) -> dict:  # type: ignore[type-arg]
    f = tmp_path / name
    f.write_text(pem)
    return ssl._ssl._test_decode_cert(str(f))  # type: ignore[attr-defined,no-any-return]


def _cn(rdns: tuple) -> str:  # type: ignore[type-arg]
    return next(v for rdn in rdns for k, v in rdn if k == "commonName")


def test_georgia_hosts_verify_with_the_go_daddy_r1_chain() -> None:
    for host in ("www.legis.ga.gov", "legis.ga.gov"):
        assert INTERMEDIATES[host] == (GODADDY_DV_R1V1, GODADDY_TLS_ROOT_R1_G2)
        ctx = context_for(host)
        assert ctx is not None and ctx.verify_mode == ssl.CERT_REQUIRED
        # The chain must still end at a system root (no partial chains).
        assert not ctx.verify_flags & getattr(ssl, "VERIFY_X509_PARTIAL_CHAIN", 0)


def test_the_pinned_certificates_are_the_ones_the_server_sends() -> None:
    def sha(pem: str) -> str:
        return hashlib.sha256(ssl.PEM_cert_to_DER_cert(pem)).hexdigest()

    assert sha(GODADDY_DV_R1V1) == DV_SHA256
    assert sha(GODADDY_TLS_ROOT_R1_G2) == R1_G2_SHA256


def test_the_chain_links_the_recorded_leaf_to_the_g2_root(tmp_path: Path) -> None:
    leaf = ssl._ssl._test_decode_cert(str(FIXTURES / "www.legis.ga.gov-leaf.pem"))  # type: ignore[attr-defined]
    dv = _decode(tmp_path, "dv.pem", GODADDY_DV_R1V1)
    r1 = _decode(tmp_path, "r1.pem", GODADDY_TLS_ROOT_R1_G2)
    assert _cn(leaf["subject"]) == "www.legis.ga.gov"
    assert leaf["issuer"] == dv["subject"]
    assert dv["issuer"] == r1["subject"]
    assert _cn(r1["subject"]) == "GoDaddy TLS Root CA - R1"
    # Cross-signed: R1 here is issued by G2, not by itself, so the chain ends at a root every
    # store has.
    assert _cn(r1["issuer"]) == "Go Daddy Root Certificate Authority - G2"
