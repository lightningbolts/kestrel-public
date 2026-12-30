"""Washington fiscal notes from OFM's public fiscal note system (K-94, decision 0112).

* `listing`: the search's JSON list of every fiscal note package in a biennium.
* `pdf`: the agency notes inside one package's PDF.
* `store`: the only writer of core.fiscal_note_packages and core.fiscal_notes.
* `live`: the daily runner (`python -m kestrel_ingest.fiscal.live`).
* `record`: records the test fixtures once from the live source (rule 14).
"""
