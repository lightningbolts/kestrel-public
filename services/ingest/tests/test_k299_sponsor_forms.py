"""K-299: three sponsor name forms production stored unlinked (decision 0374).

- Puerto Rico prints a member with both family names ("Jeison Rosa Ramos") while the people
  import stores the father's alone ("Jeison Rosa"). The first name decides, never an initial.
- Maryland prints the chamber in the title ("Delegate Guzzone", "Senator Guzzone"), and the
  Guzzones sit one in each chamber.
- West Virginia prints a family name alone ("Smith"). A primary sponsor whose name fits members
  of both chambers is the one in the bill's origin chamber; a cosponsor stays unlinked.

The names and rosters are the forms recorded from the production database on 2026-11-29. No
test touches a database or a live source.
"""

from __future__ import annotations

from datetime import date

from kestrel_ingest.pipeline.legislators import (
    Member,
    Seat,
    SponsorName,
    match_sponsor,
    match_sponsors,
    titled_chamber,
)

START = date(2025, 1, 2)
ON = date(2025, 3, 1)


def seat(chamber: str, pid: str, full: str, given: str, family: str) -> Seat:
    return Seat(chamber, START, None, Member(pid, full, given, family))


PR = [
    seat("pr-upper", "rosa", "Jeison Rosa", "Jeison", "Rosa"),
    seat("pr-upper", "roman", "Karen Román", "Karen", "Román"),
    seat("pr-upper", "moran", "Nitza Morán", "Nitza", "Morán"),
    seat("pr-upper", "morales", "Juan Oscar Morales", "Juan Oscar", "Morales"),
    seat("pr-upper", "gaby", "Gaby González", "Gaby", "González"),
    seat("pr-upper", "marially", "Marially González", "Marially", "González"),
    seat("pr-upper", "santos", "Rafy Santos", "Rafy", "Santos"),
    seat("pr-lower", "ensol", "Ensol Rodríguez", "Ensol", "Rodríguez"),
    seat("pr-lower", "yashira", "Yashira Lebrón", "Yashira", "Lebrón"),
    seat("pr-lower", "nelie", "Nelie Lebrón Robles", "Nelie", "Lebrón Robles"),
    seat("pr-lower", "odalys", "Odalys González", "Odalys", "González"),
]

MD = [
    seat("md-upper", "guy", "Guy Guzzone", "Guy", "Guzzone"),
    seat("md-lower", "pam", "Pam Guzzone", "Pam", "Guzzone"),
    seat("md-upper", "watson", "Ron Watson", "Ron", "Watson"),
    seat("md-lower", "nicole", "Nicole Williams", "Nicole", "Williams"),
    seat("md-lower", "jazz", "Jazz Lewis", "Jazz", "Lewis"),
    seat("md-lower", "robbyn", "Robbyn Lewis", "Robbyn", "Lewis"),
]

WV = [
    seat("wv-upper", "randy", "Randy Smith", "Randy", "Smith"),
    seat("wv-lower", "chris", "Chris Smith", "Chris", "Smith"),
    seat("wv-upper", "mike", "Mike Hamilton", "Mike", "Hamilton"),
    seat("wv-lower", "bill", "Bill Hamilton", "Bill", "Hamilton"),
    seat("wv-lower", "joe", "Joe Ward", "Joe", "Ward"),
]


def one(
    raw: str, seats: list[Seat], kind: str = "cosponsor", origin: str | None = None
) -> str | None:
    return match_sponsor(SponsorName("k", raw, kind, None, ON, origin), seats)


def test_a_spanish_name_with_both_family_names_fits_the_father_s_alone() -> None:
    assert one("Jeison Rosa Ramos", PR) == "rosa"
    assert one("Nitza Moran Trinidad", PR) == "moran"  # accents folded
    # A middle initial is dropped, and Rodriguez (Ensol, another first name) does not decide.
    assert one("Karen M. Román Rodríguez", PR) == "roman"
    assert one("Yashira M. Lebrón Rodríguez", PR) == "yashira"
    assert one("Juan O. Morales Rodríguez", PR) == "morales"


def test_only_a_first_name_decides_a_spanish_name() -> None:
    # "G." is Hector's middle initial, not Gaby's first: three Gonzalezes and no Hector.
    assert one("Héctor G. González López", PR) is None
    # Rafael is not Rafy in the nickname table: no guess.
    assert one("Rafael Santos Ortiz", PR) is None
    # A party caucus is not a person.
    assert one("Miembros PNP", PR) is None


def test_a_title_names_the_sponsor_s_chamber() -> None:
    assert titled_chamber("Delegate Guzzone", MD) == "md-lower"
    assert titled_chamber("Senator Guzzone", MD) == "md-upper"
    assert titled_chamber("Guzzone", MD) is None
    assert one("Delegate Guzzone", MD) == "pam"
    assert one("Senator Guzzone", MD) == "guy"
    # Two Delegates Lewis: still nobody.
    assert one("Delegate Lewis", MD) is None
    # Before the title counted, the two Guzzones made the bare name fit nobody.
    assert one("Guzzone", MD) is None


def test_a_title_with_no_such_chamber_is_ignored() -> None:
    ne = [seat("ne-legislature", "a", "Tom Brewer", "Tom", "Brewer")]
    assert titled_chamber("Senator Brewer", ne) is None
    assert one("Senator Brewer", ne) == "a"


def test_the_source_s_own_chamber_wins_over_the_title() -> None:
    name = SponsorName("k", "Senator Guzzone", "cosponsor", "md-lower", ON)
    assert match_sponsor(name, MD) == "pam"


def test_a_primary_sponsor_two_chambers_fit_is_the_origin_chamber_s() -> None:
    assert one("Smith", WV, "primary", "wv-upper") == "randy"
    assert one("Smith", WV, "primary", "wv-lower") == "chris"
    assert one("Hamilton", WV, "primary", "wv-lower") == "bill"
    # A cosponsor may sit in the other chamber: two fits stay none.
    assert one("Smith", WV, "cosponsor", "wv-upper") is None
    # With no origin chamber, nothing changes.
    assert one("Smith", WV, "primary", None) is None


def test_the_origin_chamber_never_overrides_a_unique_fit() -> None:
    # Ward sits only in the House; a Senate bill's primary "Ward" is still Joe Ward.
    assert one("Ward", WV, "primary", "wv-upper") == "joe"


def test_one_person_two_names_match_is_still_linked_to_neither() -> None:
    names = [
        SponsorName(1, "Delegate Guzzone", "cosponsor", None, ON),
        SponsorName(2, "Pam Guzzone", "cosponsor", None, ON),
        SponsorName(3, "Senator Guzzone", "cosponsor", None, ON),
    ]
    assert match_sponsors(names, MD) == {3: "guy"}


def test_a_middle_initial_is_not_a_first_name_when_the_first_is_printed() -> None:
    """Both were linked wrongly in production before K-299."""
    seats = [
        seat("pr-lower", "ensol", "Ensol Rodríguez", "Ensol", "Rodríguez"),
        seat("pr-lower", "ramon", "Ramón Torres", "Ramón", "Torres"),
        seat("pr-lower", "sergio", "Sergio Estévez", "Sergio", "Estévez"),
        seat("pr-upper", "elizabeth", "Elizabeth Rosa Vélez", "Elizabeth", "Rosa Vélez"),
    ]
    assert one("Ensol Rodríguez Torres", seats) == "ensol"
    assert one("Sergio E. Estévez Vélez", seats) == "sergio"
    # A first name printed as an initial still takes the middle initial too ("Buxton, D. G.").
    assert one("R. Torres", seats) == "ramon"


def test_the_middle_name_forms_production_linked_rightly_still_link() -> None:
    """The six right links among the twelve the first draft of this rule would have dropped
    (production audit, 2026-11-30)."""
    seats = [
        seat("pr-lower", "johnny", "Johnny Méndez Núñez", "Johnny", "Méndez Núñez"),
        seat("pr-upper", "javy", "Javy Hernández Ortiz", "Javy", "Hernández Ortiz"),
        seat("va-upper", "will", "Will Morefield", "Will", "Morefield"),
        seat("me-lower", "gerry", "Gerry Runte", "Gerry", "Runte"),
        seat("ut-lower", "gregg", "Gregg Buxton", "Gregg", "Buxton"),
        seat("pr-lower", "lourdes", "Lourdes Ramos", "Lourdes", "Ramos"),
        seat("ma-lower", "danny", "Danny Ryan", "Danny", "Ryan"),
    ]
    assert one("Carlos J. Méndez Núñez", seats) == "johnny"
    assert one("Luis J. Hernández Ortiz", seats) == "javy"
    assert one("James W. Morefield", seats) == "will"
    assert one("Walter Gerard Runte Jr.", seats) == "gerry"
    assert one("Buxton, David G.", seats) == "gregg"
    # And the wrong ones stay unlinked.
    assert one("Angel L. Bulerín Ramos", seats) is None
    assert one("Middlesex District Attorney Marian Ryan", seats) is None
    assert one("Marian T. Ryan, Middlesex District Attorney", seats) is None
