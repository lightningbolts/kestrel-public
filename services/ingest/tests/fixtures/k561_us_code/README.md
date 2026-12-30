# U.S. Code fixtures (K-561)

Recorded from the Office of the Law Revision Counsel on 2026-12-05, release point PL 119-149:

- `download-119-149.html`: `https://uscode.house.gov/download.html` as served that day.
- `xml_usc01@119-149.zip`: Title 1, General Provisions, from
  `https://uscode.house.gov/download/releasepoints/us/pl/119/149/xml_usc01@119-149.zip`
  (42,242 bytes). It holds one file, `usc01.xml`, 284,795 bytes.

The zip is small enough to commit whole, so no trimming was needed. A test changes one section
by rewriting the XML inside a copy of the zip; it never calls the live site (rule 14).

`robots.txt` answered `User-agent: Slurp` / `Disallow: /` and nothing else, so the Kestrel
User-Agent is allowed. The site publishes the Code under 2 U.S.C. 285b and has no terms page
beyond its privacy policy; the law itself is public (decision 0602).
