# K-366 fixtures

Real files recorded once on 2026-12-01 from openstates/people at commit 6c96e494 (2026-11-26),
copied unchanged (rule 14). Tests never call the live source.

- `data/hi/legislature/*.yml`: every file in Hawaii's legislature directory, 76 people (51 House,
  25 Senate). Nine of them (House districts 3, 7, 8, 17, 19, 21, 26 and Senate districts 17
  and 20) list a role with no start date for their pre-2022 district that ends on 2022-12-30,
  after their current role started on 2022-11-08.
- `data/hi/retired/Daniel-Holt-*.yml`: Daniel Holt, House District 28 to 2026-04-08, with the
  same undated role for District 29.
- `data/fl/legislature/`: Angie Nixon and Fiona McFarland (Florida House), the same shape with
  an end of 2023-02-10.
- `data/ia/legislature/`: Jane Bloomingdale and Pat Grassley (Iowa House), the same shape with
  ends of 2023-01-10 and 2023-01-03.
