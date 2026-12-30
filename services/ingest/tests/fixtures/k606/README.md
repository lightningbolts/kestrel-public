# K-606 fixtures

Recorded once on 2026-12-06 from the official sources (AGENTS.md rule 14). No test calls a live
source.

| Path | Source | What was kept |
| --- | --- | --- |
| `nh_floterial.geojson` | `https://nhgeodata.unh.edu/hosting/rest/services/Hosted/APB_ElectoralDistricts/FeatureServer/9/query?where=1%3D1&outFields=floathse22&returnGeometry=true&f=geojson&outSR=4269` (NH GRANIT, 2022 House floterial boundaries) | Three whole features: Belknap 8 (`BE8`), Merrimack 29 (`ME29`), and Hillsborough 37 (`HI37`), in NAD83. |
| `nh_rsa662_5.html` | `https://gc.nh.gov/rsa/html/LXIII/662/662-5.htm` | The whole page. |
| `people/` | `https://raw.githubusercontent.com/openstates/people/main/data/nh/legislature/<file>.yml` | Three whole files: Kris Schultz (Merrimack 29), Rick Devoid (Merrimack 1), and Tom Ploszaj (Belknap 1). |
| `tiger/tl_2026_33_sldl.zip` | `https://www2.census.gov/geo/tiger/TIGER2026/SLDL/tl_2026_33_sldl.zip` | The four Merrimack records 601, 618, 623, and 624, rewritten with pyshp with the same fields and the original `.prj`. |
