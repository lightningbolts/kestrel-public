# Connecticut Senate roll calls with absent members (K-356, decision 0427)

Recorded once on 2026-12-01 from `ftp.cga.ct.gov` over one anonymous FTP login, paced at one
command a second, with the rule 13 User-Agent's contact address as the password
(`kestrel_ingest.http.FtpClient`). Tests read these files and never call the server (rule 14).

| File | What |
| --- | --- |
| `2026SV-00025-R00SJ00016-SV.PDF.gz` | Senate roll call 25 on SJ 16: 33 yea, 0 nay, 3 absent and not voting, each marked `A` (Cohen, Kushner, Flexer). |
| `2026SV-00175-R00SJ00048-SV.PDF.gz` | Senate roll call 175 on SJ 48: 35 yea, 1 absent (Fazio), whose `A` follows Somers on the same line. |

Before decision 0427 the parser did not read `A`, so the absent member's name ran on into the
cast before it and both roll calls were stored with their counts only.
