# 0685 Georgia's new TLS chain

- Date: 2026-12-09
- Task: K-704

## Context

From 2026-12-09 00:43 UTC, every `ga-legis` run on the worker (Kestrel-1, Ubuntu 24.04, OpenSSL 3.0.13) failed with `CERTIFICATE_VERIFY_FAILED: unable to get local issuer certificate`. That was 171 failed runs in the first day.

`www.legis.ga.gov` had a new leaf, issued by GoDaddy TLS Intermediate CA DV - R1v1. That intermediate chains to GoDaddy TLS Root CA - R1, a 2025 root that the worker's CA store does not hold. The server sends the full chain to some clients: leaf, DV R1v1, R1 cross-signed by Go Daddy Root Certificate Authority - G2, then G2 cross-signed. The Mac verified it. To the worker, the server sent only the leaf and DV R1v1, and `openssl s_client` on the worker gave verify error 20. The DV intermediate's Authority Information Access URL serves the self-signed R1, which would not help a store without R1.

## Decision

`kestrel_ingest.tls` lists two certificates for `www.legis.ga.gov` and `legis.ga.gov`, the same way decisions 0188, 0429 and 0530 handled Illinois, Connecticut and Ohio:
- the DV R1v1 intermediate;
- GoDaddy TLS Root CA - R1 as cross-signed by G2, the same certificate the server sends to other clients.

The chain must still end at G2 in the system store, and partial chains stay refused, so the host gains no trust a complete handshake would not give it.

On the worker, a context built this way reached `https://www.legis.ga.gov/api/` and got the API's normal 401 before any authentication. Without it, the same request failed in the TLS handshake.

## Consequence

- Georgia runs succeed again on the next timer after deploy.
- If the worker's CA store later gains R1, the extra certificates are harmless.
- Recheck the entry when either certificate nears its expiry (2037 for the cross-signed R1).
