"""BILLSTATUS action codes -> Open Civic Data classifications and chambers (decision 0005).

The table was built from every action in the 117th to 119th Congress files. BILLSTATUS
records most steps twice: once from the chamber's own system ('House floor actions',
'Senate') and once as a Library of Congress summary code. The Library of Congress codes cover
the steps the stage machine reads, so most classifications come from them. A few chamber
actions with no code are classified by their opening words.
"""

from __future__ import annotations

# Library of Congress action code -> (classifications, chamber or None for executive)
LOC_CODES: dict[str, tuple[tuple[str, ...], str | None]] = {
    "Intro-H": (("introduction",), "us-lower"),
    "Intro-S": (("introduction",), "us-upper"),
    "1000": (("introduction",), "us-lower"),  # Introduced in House
    "1025": (("introduction",), "us-lower"),  # Submitted in House (simple resolutions)
    "1010": (("committee-passage",), "us-lower"),  # Original measure reported in House
    "5000": (("committee-passage",), "us-lower"),  # Reported to House
    "5500": ((), "us-lower"),  # House committee discharged
    "8000": (("passage",), "us-lower"),  # Passed/agreed to in House
    "9000": (("failure",), "us-lower"),  # Failed of passage in House
    "10000": (("introduction",), "us-upper"),  # Introduced in Senate
    "10025": (("introduction",), "us-upper"),  # Submitted in Senate
    "14000": (("committee-passage",), "us-upper"),  # Reported to Senate
    "14500": ((), "us-upper"),  # Senate committee discharged
    "14900": ((), "us-upper"),  # Written report filed
    "17000": (("passage",), "us-upper"),  # Passed/agreed to in Senate
    "18000": (("failure",), "us-upper"),  # Failed of passage in Senate
    "19500": (("concurrence",), "us-lower"),  # Resolving differences, House
    "20500": (("concurrence",), "us-upper"),  # Resolving differences, Senate
    "21000": (("concurrence",), "us-lower"),  # Conference report agreed to in House
    "23000": (("concurrence",), "us-upper"),  # Conference report agreed to in Senate
    "28000": (("executive-receipt",), None),  # Presented to President
    "31000": (("executive-veto",), None),  # Vetoed by President
    "32000": (("veto-override-passage",), "us-lower"),  # Passed House over veto
    "33000": (("veto-override-failure",), "us-lower"),  # Failed in House over veto
    "34000": (("veto-override-passage",), "us-upper"),  # Passed Senate over veto
    "35000": (("veto-override-failure",), "us-upper"),  # Failed in Senate over veto
    "36000": (("became-law",), None),  # Became Public Law
    "41000": (("became-law",), None),  # Became Private Law
}

# Opening words of an action from a chamber system -> classifications.
TEXT_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("received in the senate and read twice and referred to", ("receipt", "referral-committee")),
    ("received in the house", ("receipt",)),
    ("received in the senate", ("receipt",)),
    ("read twice and referred to", ("referral-committee",)),
    ("referred to the committee", ("referral-committee",)),
    ("referred to the house committee", ("referral-committee",)),
    ("referred to the subcommittee", ("referral-committee",)),
    ("signed by president", ("executive-signature",)),
    ("vetoed by president", ("executive-veto",)),
    ("became public law", ("became-law",)),
    ("became private law", ("became-law",)),
)

SOURCE_CHAMBERS = {
    "House floor actions": "us-lower",
    "House committee actions": "us-lower",
    "Senate": "us-upper",
}


def classify(
    code: str | None, source: str | None, text: str, action_type: str | None, origin: str | None
) -> tuple[tuple[str, ...], str | None, str]:
    """(classifications, chamber_id, actor) for one BILLSTATUS action."""
    lowered = " ".join(text.split()).lower()
    if source == "Library of Congress":
        if code in LOC_CODES:
            classes, chamber = LOC_CODES[code]
            if code in ("36000", "41000") and _text_classes(lowered):
                # The law codes also tag the "Signed by President." line.
                classes = _text_classes(lowered)
        else:
            # B00100 (sponsor remarks) and the E-codes repeat a chamber or executive step.
            classes, chamber = _text_classes(lowered), origin
            if code and code.startswith("E"):
                chamber = None
    else:
        classes = _text_classes(lowered)
        chamber = SOURCE_CHAMBERS.get(source or "", origin)
        if code and code.startswith("E"):
            chamber = None
    if chamber is None:
        actor = "executive"
    elif source == "House committee actions" or action_type in ("Committee", "Discharge"):
        actor = "committee"
    else:
        actor = "chamber"
    return classes, chamber, actor


def _text_classes(lowered: str) -> tuple[str, ...]:
    for prefix, classes in TEXT_RULES:
        if lowered.startswith(prefix):
            return classes
    return ()
