"""Intermediate certificates some legislature hosts leave out of their TLS handshake.

A browser fetches a missing intermediate itself (from the certificate's Authority Information
Access URL); Python's `ssl` does not, so the handshake fails with "unable to get local issuer
certificate". For each host listed here, the HTTP client verifies against the system roots plus
the intermediate below, and only that. The intermediate is not trusted on its own: the chain
must still end at a root in the system store (partial chains are refused), so a host gains no
trust it would not have with a complete handshake.

* `www.ilga.gov`, `ilga.gov` and `ftp.ilga.gov` (K-154, decision 0188) send only their leaf,
  issued by Sectigo Public Server Authentication CA OV R40. That intermediate (valid to
  2040-05-13, SHA-256 8E:B2:F1:7D:...:82:4A) chains to Sectigo Public Server Authentication
  Root R46. It is the file at http://crt.sectigo.com/SectigoPublicServerAuthenticationCAOVR40.crt
  named in the leaf's Authority Information Access extension.
* `www.cga.ct.gov` and `cga.ct.gov` (K-358, decision 0429) send only their leaf, issued by Go
  Daddy Secure Certificate Authority - G2. That intermediate (valid to 2031-05-03, SHA-256
  97:3A:41:27:...:1A:A6) chains to Go Daddy Root Certificate Authority - G2. It is the file at
  http://certificates.godaddy.com/repository/gdig2.crt named in the leaf's Authority Information
  Access extension. Without it every Connecticut bill text fetch failed.
* `www.legislature.ohio.gov` and `legislature.ohio.gov` (K-478, decision 0530) send their leaf,
  issued by Sectigo Public Server Authentication CA OV R36, with an unrelated intermediate (Sectigo
  RSA Organization Validation Secure Server CA) in place of its issuer. That intermediate (valid
  to 2036-03-21, SHA-256 65:42:D1:76:...:E7:85:30) chains to Sectigo Public Server Authentication
  Root R46. It is the file at http://crt.sectigo.com/SectigoPublicServerAuthenticationCAOVR36.crt
  named in the leaf's Authority Information Access extension.
* `www.legis.ga.gov` and `legis.ga.gov` (K-704, decision 0685) moved on 2026-12-09 to a leaf
  issued by GoDaddy TLS Intermediate CA DV - R1v1, which chains to GoDaddy TLS Root CA - R1, a
  root too new for the worker's Ubuntu 24.04 store. The server sends the cross-signed R1 to some
  clients and not to the worker, so every Georgia run failed with "unable to get local issuer
  certificate". Both certificates are listed: the DV R1v1 intermediate (valid to 2040-08-24,
  SHA-256 7A:43:BC:77:...:8D:BE:2E) and GoDaddy TLS Root CA - R1 as cross-signed by Go Daddy Root
  Certificate Authority - G2 (valid to 2037-12-31, SHA-256 7B:CB:0F:2F:...:81:29:8C), so the
  chain ends at G2, which is in the system store. The cross-signed R1 is the one the server
  itself sends to other clients.
"""

from __future__ import annotations

import ssl
from functools import cache

SECTIGO_OV_R40 = """\
-----BEGIN CERTIFICATE-----
MIIGOzCCBCOgAwIBAgIRAJtQo9lL5MczAhJFS8xoc3gwDQYJKoZIhvcNAQEMBQAw
XzELMAkGA1UEBhMCR0IxGDAWBgNVBAoTD1NlY3RpZ28gTGltaXRlZDE2MDQGA1UE
AxMtU2VjdGlnbyBQdWJsaWMgU2VydmVyIEF1dGhlbnRpY2F0aW9uIFJvb3QgUjQ2
MB4XDTI1MDUxNDAwMDAwMFoXDTQwMDUxMzIzNTk1OVowYDELMAkGA1UEBhMCR0Ix
GDAWBgNVBAoTD1NlY3RpZ28gTGltaXRlZDE3MDUGA1UEAxMuU2VjdGlnbyBQdWJs
aWMgU2VydmVyIEF1dGhlbnRpY2F0aW9uIENBIE9WIFI0MDCCAaIwDQYJKoZIhvcN
AQEBBQADggGPADCCAYoCggGBAIlSHqpFAFB5FVW5J1XfsOxTmd5YQvl3LTnrYYVf
eoamvgK7A71WHHX4RXMFelolbXULkHL2NwTGKHIiykTQTqnvSRaU0NAWGw/zTSbw
VK6TN2tw5Lhys2PF+nGJTXkii5fqTchwesB0Il/94vkbbvNIEN3i/4RoRDpIAqRP
SINzKOwhKrZ5yejAVM5gS0bOi8yn5j4c74PPEmr+qJ8rp04d9BEnXKGYQNk069f1
KTwlSgvc0n0ZmloYp6LUomjBYiX53jSYJAsmacshPUw5VZ6ti/tlVmTeq9yi0ICe
XJhStXMmH8zFut4hr3G77JTT1swJF+w0VnwMIhVuQKDmIpVmuJvgBsKB3ffS94C+
SilLXyWFt+zr7KMFKWg3ElsQRpJzqUYfeKZKQ04RIjBNf+eScSUebEpwV6tcf4mw
5tDisbAjgyn1ST5WlascokKYW93RMv6NinELJ5WEsO/J7OC8rw34H4YhyMJfUe68
ZmPaF6Q72NzBaoxpPROtUPn6CQIDAQABo4IBbzCCAWswHwYDVR0jBBgwFoAUVnNY
ZJX5khqwEioEYnmhQBWIIUkwHQYDVR0OBBYEFHviSaFgtLvoQubGp1QRHGFkU1XR
MA4GA1UdDwEB/wQEAwIBhjASBgNVHRMBAf8ECDAGAQH/AgEAMBMGA1UdJQQMMAoG
CCsGAQUFBwMBMBMGA1UdIAQMMAowCAYGZ4EMAQICMFQGA1UdHwRNMEswSaBHoEWG
Q2h0dHA6Ly9jcmwuc2VjdGlnby5jb20vU2VjdGlnb1B1YmxpY1NlcnZlckF1dGhl
bnRpY2F0aW9uUm9vdFI0Ni5jcmwwgYQGCCsGAQUFBwEBBHgwdjBPBggrBgEFBQcw
AoZDaHR0cDovL2NydC5zZWN0aWdvLmNvbS9TZWN0aWdvUHVibGljU2VydmVyQXV0
aGVudGljYXRpb25Sb290UjQ2LnA3YzAjBggrBgEFBQcwAYYXaHR0cDovL29jc3Au
c2VjdGlnby5jb20wDQYJKoZIhvcNAQEMBQADggIBAFAufRwhEW91VWsDvjejAhWg
drPqDVSh7gNeo40fI+V2dT557ABemJ7/NnzylJvjX5bYeToiUGI+MladTJQL4aOB
glG2hfQXOT++PM9eM8+gztEzCoNdqe1phQA64DqulrabuzMUNQfUqTZJlswiGh3L
XZXyrxodS+G2duhPhuWIQTfIZHSSYjiFMsuZHFyjm+plHQDVhK7BI3fSrtFVny0q
gpolbiha1TuaCo6P7/7l5j54HBOLO7byq8uc9D83I9mW+ZLN9ZaC82maxdmvXWln
Ubc8BUClomt9iIxNLmwE3w9bp+0hFVHc+Ud6AI5ZFeTDQ+f6HNpDY26GXFAx48Sg
z+/+jDfGIDLhZ9cI8jGy2m+AR9T+K9JVszzyXrZI6P6VZGgHh8V+tZ5NDWG5yLLW
N+9pKKmkY4tpQ8Gmb26dnbdD+x+I7Y6S4Cc9HcstpM5v+wKt/JJly9eU31GHucfg
cd+G1b2BFuN5p0mLHh6t5R9MZG3xG3GEqNYSM5049FDOl5ZaMGRqk0uN31obMJ8w
mAzRNWgEm28ebPhbVgfCmcCxn06xdoZ8G1AkeSWwVzbH05tEK5ly2pWJ5QSzIW/c
Joxchdy1k8eXj0Eu0yaqlKZDh95Tlhuq37ZbFWwzynqUIvAYKjI8PQwIIR8EoOx8
M2A5O6N9rci7TeBnWdo+
-----END CERTIFICATE-----
"""

GODADDY_G2 = """\
-----BEGIN CERTIFICATE-----
MIIE0DCCA7igAwIBAgIBBzANBgkqhkiG9w0BAQsFADCBgzELMAkGA1UEBhMCVVMx
EDAOBgNVBAgTB0FyaXpvbmExEzARBgNVBAcTClNjb3R0c2RhbGUxGjAYBgNVBAoT
EUdvRGFkZHkuY29tLCBJbmMuMTEwLwYDVQQDEyhHbyBEYWRkeSBSb290IENlcnRp
ZmljYXRlIEF1dGhvcml0eSAtIEcyMB4XDTExMDUwMzA3MDAwMFoXDTMxMDUwMzA3
MDAwMFowgbQxCzAJBgNVBAYTAlVTMRAwDgYDVQQIEwdBcml6b25hMRMwEQYDVQQH
EwpTY290dHNkYWxlMRowGAYDVQQKExFHb0RhZGR5LmNvbSwgSW5jLjEtMCsGA1UE
CxMkaHR0cDovL2NlcnRzLmdvZGFkZHkuY29tL3JlcG9zaXRvcnkvMTMwMQYDVQQD
EypHbyBEYWRkeSBTZWN1cmUgQ2VydGlmaWNhdGUgQXV0aG9yaXR5IC0gRzIwggEi
MA0GCSqGSIb3DQEBAQUAA4IBDwAwggEKAoIBAQC54MsQ1K92vdSTYuswZLiBCGzD
BNliF44v/z5lz4/OYuY8UhzaFkVLVat4a2ODYpDOD2lsmcgaFItMzEUz6ojcnqOv
K/6AYZ15V8TPLvQ/MDxdR/yaFrzDN5ZBUY4RS1T4KL7QjL7wMDge87Am+GZHY23e
cSZHjzhHU9FGHbTj3ADqRay9vHHZqm8A29vNMDp5T19MR/gd71vCxJ1gO7GyQ5HY
pDNO6rPWJ0+tJYqlxvTV0KaudAVkV4i1RFXULSo6Pvi4vekyCgKUZMQWOlDxSq7n
eTOvDCAHf+jfBDnCaQJsY1L6d8EbyHSHyLmTGFBUNUtpTrw700kuH9zB0lL7AgMB
AAGjggEaMIIBFjAPBgNVHRMBAf8EBTADAQH/MA4GA1UdDwEB/wQEAwIBBjAdBgNV
HQ4EFgQUQMK9J47MNIMwojPX+2yz8LQsgM4wHwYDVR0jBBgwFoAUOpqFBxBnKLbv
9r0FQW4gwZTaD94wNAYIKwYBBQUHAQEEKDAmMCQGCCsGAQUFBzABhhhodHRwOi8v
b2NzcC5nb2RhZGR5LmNvbS8wNQYDVR0fBC4wLDAqoCigJoYkaHR0cDovL2NybC5n
b2RhZGR5LmNvbS9nZHJvb3QtZzIuY3JsMEYGA1UdIAQ/MD0wOwYEVR0gADAzMDEG
CCsGAQUFBwIBFiVodHRwczovL2NlcnRzLmdvZGFkZHkuY29tL3JlcG9zaXRvcnkv
MA0GCSqGSIb3DQEBCwUAA4IBAQAIfmyTEMg4uJapkEv/oV9PBO9sPpyIBslQj6Zz
91cxG7685C/b+LrTW+C05+Z5Yg4MotdqY3MxtfWoSKQ7CC2iXZDXtHwlTxFWMMS2
RJ17LJ3lXubvDGGqv+QqG+6EnriDfcFDzkSnE3ANkR/0yBOtg2DZ2HKocyQetawi
DsoXiWJYRBuriSUBAA/NxBti21G00w9RKpv0vHP8ds42pM3Z2Czqrpv1KrKQ0U11
GIo/ikGQI31bS/6kA1ibRrLDYGCD+H1QQc7CoZDDu+8CL9IVVO5EFdkKrqeKM+2x
LXY2JtwE65/3YR8V3Idv7kaWKK2hJn0KCacuBKONvPi8BDAB
-----END CERTIFICATE-----
"""

SECTIGO_OV_R36 = """\
-----BEGIN CERTIFICATE-----
MIIGTDCCBDSgAwIBAgIQLBo8dulD3d3/GRsxiQrtcTANBgkqhkiG9w0BAQwFADBf
MQswCQYDVQQGEwJHQjEYMBYGA1UEChMPU2VjdGlnbyBMaW1pdGVkMTYwNAYDVQQD
Ey1TZWN0aWdvIFB1YmxpYyBTZXJ2ZXIgQXV0aGVudGljYXRpb24gUm9vdCBSNDYw
HhcNMjEwMzIyMDAwMDAwWhcNMzYwMzIxMjM1OTU5WjBgMQswCQYDVQQGEwJHQjEY
MBYGA1UEChMPU2VjdGlnbyBMaW1pdGVkMTcwNQYDVQQDEy5TZWN0aWdvIFB1Ymxp
YyBTZXJ2ZXIgQXV0aGVudGljYXRpb24gQ0EgT1YgUjM2MIIBojANBgkqhkiG9w0B
AQEFAAOCAY8AMIIBigKCAYEApkMtJ3R06jo0fceI0M52B7K+TyMeGcv2BQ5AVc3j
lYt76TvHIu/nNe22W/RJXX9rWUD/2GE6GF5x0V4bsY7K3IeJ8E7+KzG/TGboySfD
u+F52jqQBbY62ofhYjMeiAbLI02+FqwHeM8uIrUtcX8b2RCxF358TB0NHVccAXZc
FYgZndZCeXxjuca7pJJ20LLUnXtgXcjAE1vY4WvbReW0W6mkeZyNGdmpTcFs5Y+s
yy6LtE5Zocji9J9NlNnReox2RWVyEXpA1ChZ4gqN+ZpVSIQ0HBorVFbBKyhdZyEX
gZgNSNtBRwxqwIzJePJhYd4ZUhO1vk+/uP3nwDk0p95q/j7naXNCSvESnrHPypaB
WRK066nKfPRPi9m9kIOhMdYfS8giFRTcdgL24Ycilj7ecAK9Trh0VbjwouJ4WH+x
bt47u68ZFCD/ac55I0DNHkCpaPruj6e9Rmr7K46wZDAYXuEAqB7tGG/jd6JAA+H2
O44CV98NRsU213f1kScIZntNAgMBAAGjggGBMIIBfTAfBgNVHSMEGDAWgBRWc1hk
lfmSGrASKgRieaFAFYghSTAdBgNVHQ4EFgQU42Z0u3BojSxdTg6mSo+bNyKcgpIw
DgYDVR0PAQH/BAQDAgGGMBIGA1UdEwEB/wQIMAYBAf8CAQAwHQYDVR0lBBYwFAYI
KwYBBQUHAwEGCCsGAQUFBwMCMBsGA1UdIAQUMBIwBgYEVR0gADAIBgZngQwBAgIw
VAYDVR0fBE0wSzBJoEegRYZDaHR0cDovL2NybC5zZWN0aWdvLmNvbS9TZWN0aWdv
UHVibGljU2VydmVyQXV0aGVudGljYXRpb25Sb290UjQ2LmNybDCBhAYIKwYBBQUH
AQEEeDB2ME8GCCsGAQUFBzAChkNodHRwOi8vY3J0LnNlY3RpZ28uY29tL1NlY3Rp
Z29QdWJsaWNTZXJ2ZXJBdXRoZW50aWNhdGlvblJvb3RSNDYucDdjMCMGCCsGAQUF
BzABhhdodHRwOi8vb2NzcC5zZWN0aWdvLmNvbTANBgkqhkiG9w0BAQwFAAOCAgEA
BZXWDHWC3cubb/e1I1kzi8lPFiK/ZUoH09ufmVOrc5ObYH/XKkWUexSPqRkwKFKr
7r8OuG+p7VNB8rifX6uopqKAgsvZtZsq7iAFw04To6vNcxeBt1Eush3cQ4b8nbQR
MQLChgEAqwhuXp9P48T4QEBSksYav7+aFjNySsLYlPzNqVM3RNwvBdvp6vgDtGwc
xlKQZVuuNVIaoYyls8swhxDeSHKpRdxRauTLZ+pl+wGvy0pnrLEJGSz9mOEmfbod
e/XopR2NGqaHJ6bIjyxPu6UtyQGI26En7UAEozACrHz06Nx2jTAY9E6NeB6XuobE
wLK025ZRmvglcURG1BrV24tGHHTgxCe8M3oGlpUSMTKQ2dkgljZVYt+gKdFtWELZ
MuRdi+X3XsrR8LFz+aLUiDRfQqhmw3RxjIyVKvvu9UPYY1nsvxYmFnUSeM+2q1z/
iPUry+xDY9MC6+IhleKT094VKdFVp7LXH42+wvU+17lRolQ2mK2N/nBLVBwaIhib
QXw4VYKwB86Bc6eS6iqsc94KEgD/U4VsjmgfhK+Xp4NM+VYzTTa3QeV3p8xOM0cw
q1p8oZFA+OBcz3FYWpDIe5j0NWKlw9hXsTyPY/HeZUV59akskSOSRSmDfe8wJDPX
58uB9/7lud0G3x0pxQAcffP0ayKavNwDTw4UfJ34cEw=
-----END CERTIFICATE-----
"""

GODADDY_DV_R1V1 = """\
-----BEGIN CERTIFICATE-----
MIIGTzCCBDegAwIBAgIRAIqqgFFcC8aIx5VdcPJ3WKwwDQYJKoZIhvcNAQELBQAw
RjELMAkGA1UEBhMCVVMxFDASBgNVBAoTC0dvRGFkZHkuY29tMSEwHwYDVQQDExhH
b0RhZGR5IFRMUyBSb290IENBIC0gUjEwHhcNMjUwODI4MTIwMDAwWhcNNDAwODI0
MTE1OTU5WjBTMQswCQYDVQQGEwJVUzEUMBIGA1UEChMLR29EYWRkeS5jb20xLjAs
BgNVBAMTJUdvRGFkZHkgVExTIEludGVybWVkaWF0ZSBDQSBEViAtIFIxdjEwggIi
MA0GCSqGSIb3DQEBAQUAA4ICDwAwggIKAoICAQDJ8rBVdbZ6Iy8+XQ6jatncJthi
chSTXwzn4fzfebox2hRsaKSDNycD9dSq4bVDjtOEYiW8cjxNyNB/s9DwJk2qx2X2
WGGwDnAh0i8Xwiyve+mZPPQGGoGs6XzwxFBcd8cXvUOTXxsFW4f8gIr6KRHCLgP2
J8tknqhlG1Y4jSwvFUGK7RAEuf8rIbeNlk4hzzP5Q81K5izzpO2+LfS/Ra1DLrbr
0KjnOwFTfwf2GtDy2FCn/Fp2SKA0v5CBR98A4eweSkgYswOjH2AqAeNxCEVD/YmN
TacTrqVLZb4If7jh7hp+7UATPN7dQIEMkN1Pclh9y/cEno8SAuj1t9v6Mb9j2iW1
fyRQS3uulu+tuD1BctuTaZopPkjKBeDOnX8IAce6gqpN0BV06Cnl4CgAKj6KUD8Z
pzlyi76nZSFjyrir14+DnJH6YdDJw3vd+CD/9CqiHQh+YEBqqBnCbiQbua0+RaxW
PBdE8Ev8UhQQJMc6p9G49eNq7XcnSIbuG+Y8qdO0TelcW8tuY6Q7sJwEjiQckqH+
VWo1rmPSGZeKfcCEhB2NKx7lHcFTuYODgJ+y0hR5dx+DU0PggW772T6qXZEOwsDB
RyR94/mdoPR8eopOYm1V6mY/gEIVl7kYZZwMBULDdcyEuRGMRabUCaeKi8/9HQld
cdL+vQM+YclXhzAQTwIDAQABo4IBKTCCASUwDgYDVR0PAQH/BAQDAgGGMBMGA1Ud
JQQMMAoGCCsGAQUFBwMBMBIGA1UdEwEB/wQIMAYBAf8CAQAwHQYDVR0OBBYEFInr
5x15w77bP9yOILD75B58OfYrMB8GA1UdIwQYMBaAFOxSEZVwcxnI3spIQ5dLHDUk
IkNQMFkGCCsGAQUFBwEBBE0wSzBJBggrBgEFBQcwAoY9aHR0cDovL2NlcnRpZmlj
YXRlcy5nb2RhZGR5LmNvbS9yZXBvc2l0b3J5L2dkX3Rsc19yb290LXIxLmNydDAT
BgNVHSAEDDAKMAgGBmeBDAECATA6BgNVHR8EMzAxMC+gLaArhilodHRwOi8vY3Js
LmdvZGFkZHkuY29tL2dkX3Rsc19yb290LXIxLmNybDANBgkqhkiG9w0BAQsFAAOC
AgEASINQ0RoyPch2EiHtnf8GkbqoW/4Kznp8KtWHwwSbgvJIgEOGX0NNtEmAitTa
puaR/XFSjFpzvY0IGtHaOpVrh+9L/Q+0n7LXn1GOXNQM3EgOXWT2DuF6izMu7sxK
4tQyWlnQUZKEfLyBHeAQbwFtUR7a7XeLjfW2ilalhg/NYdWBHtL+2tg9FBTgd8MA
qUGPdLViIfe/jrE+9j8YA53/CcCgEQdxDZM3Vz887f4KxKmL4u0wpCZ/2JyzEzdp
SN3OQDzMAkuwpP+3haZBwouIGgL+E2hm0fg/HDrRajZOrPRTK1N9vkk9tzt7H/qz
n7daPr6isYUIWpFpMEOH984/Q8v/7uXsPTEqIV8TAyjY+Wqv0hjDyPdMFYfowruJ
OHVvSWi2TZI30luB+WMoNp74bG5HSFN5w3B7C63BcVCJsU543PeB4d7HIOT5nZPw
uZybHkZJ6adgxN3EL829fO/OdNZBj5q8SOmZZw4LV6aqt8VDZqlvWUFHgsescTLa
Ewc/msfXZJZyUpAfR4hJUQENdRIG0WTz4VMrQeHyVEmSOFvhdeV5bBiJRUPiKTYr
N0sjWOK9+10MVkHCGK85ZUSCBHxyCxCIQeRTj3hx+V9yagkdMztlA9cvdT47FbFx
99COQoGZT8Vx80VwP2IUyGn6/cwFRVrDKvQRPNDoSYxnw7g=
-----END CERTIFICATE-----
"""

GODADDY_TLS_ROOT_R1_G2 = """\
-----BEGIN CERTIFICATE-----
MIIFhjCCBG6gAwIBAgIRAJDebH+ztQs8BhdyT8E0Aq0wDQYJKoZIhvcNAQELBQAw
gYMxCzAJBgNVBAYTAlVTMRAwDgYDVQQIEwdBcml6b25hMRMwEQYDVQQHEwpTY290
dHNkYWxlMRowGAYDVQQKExFHb0RhZGR5LmNvbSwgSW5jLjExMC8GA1UEAxMoR28g
RGFkZHkgUm9vdCBDZXJ0aWZpY2F0ZSBBdXRob3JpdHkgLSBHMjAeFw0yNTA5MjQx
MjAwMDBaFw0zNzEyMzEyMzU5NTlaMEYxCzAJBgNVBAYTAlVTMRQwEgYDVQQKEwtH
b0RhZGR5LmNvbTEhMB8GA1UEAxMYR29EYWRkeSBUTFMgUm9vdCBDQSAtIFIxMIIC
IjANBgkqhkiG9w0BAQEFAAOCAg8AMIICCgKCAgEAwutyndeeSeRO9j0jUjOxADwr
++nlMlGJiwJlYyK1fEYf7IPX50+4LmdXO7oEuVdZnx/sTtyzuUYFR7KB5vYKysRL
HW4W0HxHclHhQ4Aw0T8quVgXAcHJ0XUmFy20wQSSiMGq30h/4qzwajYF7isgCPj3
nIXMCsA9zwDHaTIaCp/1KXRLVJRvGS681Giaxve42D6txJaDjNRWLFCKMhmbYAgH
E1b2DNqCGzp2eiDquCrAFgqTtY2Fk58BOSr8YdT2CWeaKIwx4U8raSqj1g1aTXs3
MRiasGnoQsnAzCG66lcuJ+ag4AvZrG+Q7VyLrpYoHE8Hk4+DLlZ92FinuXYDPx30
wMpYJjA9OlGPB/jUCAYqGvAyMQn4f+0b7C7u9YfQGT4F+XaAG03IaO85sYkcyAm6
w8BINtZOEFrDg+sDqwpM09pAJi1UJiLqH8lcHf0/aKVOLF4L2GIQWY+TCmWCN/+3
/sK8XpegJEgWRTa9Rg3lZD26kthFMxkhWsc7Ec5zF6+9sPaNK4jPZnJ1ZZ3BLOhB
vyDn9uaF+tfAs+UIBmGHH4TmWMz84uWRrJKiLfmYYTgxU5+V33gnubXVR5jvq3jd
EgZbQcXt/CbnnoLe2F3vRFncpbBKI4ElAbMMzONj5HneQmdSWM9KVKoN6ZQTV+wb
t684+CtlJdzys/ZZMDECAwEAAaOCAS8wggErMA4GA1UdDwEB/wQEAwIBhjATBgNV
HSUEDDAKBggrBgEFBQcDATAPBgNVHRMBAf8EBTADAQH/MB0GA1UdDgQWBBTsUhGV
cHMZyN7KSEOXSxw1JCJDUDAfBgNVHSMEGDAWgBQ6moUHEGcotu/2vQVBbiDBlNoP
3jBUBggrBgEFBQcBAQRIMEYwRAYIKwYBBQUHMAKGOGh0dHA6Ly9jZXJ0aWZpY2F0
ZXMuZ29kYWRkeS5jb20vcmVwb3NpdG9yeS9nZHJvb3QtZzIuY3J0MCYGA1UdIAQf
MB0wCAYGZ4EMAQIBMAgGBmeBDAECAjAHBgVngQwBATA1BgNVHR8ELjAsMCqgKKAm
hiRodHRwOi8vY3JsLmdvZGFkZHkuY29tL2dkcm9vdC1nMi5jcmwwDQYJKoZIhvcN
AQELBQADggEBAEhbCwX1uaC5L9mJ+D6X4P/VH6Q2+zfX+dXnEBNNoE/xqboBmdFg
4SPi0+cRl1DBGELmn7L3wXdzuTh+e4bHIgvbzoZL8UJjQbTfE5w/EUU9tn0vsPxh
MgN2uWpme0gEGNTwUoX9D36vh1cDardevHaSbNYXRPR40Hrv5dHgoP0FVeaCZ09u
q2mtRVg6PSIQE5ycT2gPrbFxfo+lF/zxCy6BXkf46toy8AVz30rAYkVBNSqGANO0
rAeYLisohAJC59e+sjjxyFL9i8iYuD1PjUUYTNtQPPeOQKAhAmEphJ0iWPt98lrI
NaewsVVCcxYIgvifrn/Ptta4PPW7Z35c+Yc=
-----END CERTIFICATE-----
"""

# Host -> the intermediates its handshake leaves out.
INTERMEDIATES: dict[str, tuple[str, ...]] = {
    "www.ilga.gov": (SECTIGO_OV_R40,),
    "ilga.gov": (SECTIGO_OV_R40,),
    "ftp.ilga.gov": (SECTIGO_OV_R40,),
    "www.cga.ct.gov": (GODADDY_G2,),
    "cga.ct.gov": (GODADDY_G2,),
    "www.legislature.ohio.gov": (SECTIGO_OV_R36,),
    "legislature.ohio.gov": (SECTIGO_OV_R36,),
    "www.legis.ga.gov": (GODADDY_DV_R1V1, GODADDY_TLS_ROOT_R1_G2),
    "legis.ga.gov": (GODADDY_DV_R1V1, GODADDY_TLS_ROOT_R1_G2),
}


@cache
def context_for(host: str) -> ssl.SSLContext | None:
    """The TLS context for `host`: None (the default) unless the host is listed above."""
    extra = INTERMEDIATES.get(host)
    if not extra:
        return None
    ctx = ssl.create_default_context()
    ctx.load_verify_locations(cadata="\n".join(extra))
    # Python 3.13 sets PARTIAL_CHAIN by default, which would let the intermediate stand in for
    # a root. The chain must still end at a system root.
    ctx.verify_flags &= ~getattr(ssl, "VERIFY_X509_PARTIAL_CHAIN", 0)
    return ctx
