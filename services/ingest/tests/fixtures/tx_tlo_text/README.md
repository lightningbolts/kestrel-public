# Texas bulk text fixtures (K-248)

Recorded once on 2026-11-29 from `ftp.legis.state.tx.us` with Kestrel's user agent, one paced
login (rule 14). `manifest.json` names each file's FTP path, kind and SHA-256.

- `LIST_*.txt.gz`: the server's LIST answers for the 90R `billtext/pdf` folder, its `house_bills`
  and `senate_bills` folders, and the `HB01200_HB01299` and `SB00001_SB00099` groups.
- `HB01200I.pdf.gz`, `HB01208I.pdf.gz`, `SB00031I.pdf.gz`: the files those listings name, the same
  bytes the `capitol.texas.gov/tlodocs/90R/billtext/pdf/` URLs serve.
