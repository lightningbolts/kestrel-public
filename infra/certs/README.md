# Certificates

`supabase-root-2021.crt` is Supabase's root CA ("Supabase Root 2021 CA", valid until 2031-04-26).
Database URLs check the server against it with `sslmode=verify-full&sslrootcert=<path>`
(docs/decisions/0032-database-verify-full.md). It is a public certificate, not a secret.

SHA-256 fingerprint:
`80:70:25:AD:50:D4:ED:21:9D:2C:9C:7D:29:9C:00:4F:82:4E:B0:0C:F7:F6:5A:FE:F6:07:D0:7B:72:E6:CA:FA`

Check a copy with `openssl x509 -in supabase-root-2021.crt -noout -fingerprint -sha256`.
