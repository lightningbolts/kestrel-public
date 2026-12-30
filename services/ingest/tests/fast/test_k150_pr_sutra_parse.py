"""K-150: SUTRA's pages parse into the expected measures (fixtures recorded 2026-11-27).

No database. The runner's tests are in test_k150_pr_sutra_db.py.
"""

from __future__ import annotations

import gzip
import re
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from kestrel_ingest.adapters.pr_sutra import endpoints
from kestrel_ingest.adapters.pr_sutra.actions import kind_of
from kestrel_ingest.adapters.pr_sutra.live import due_ids
from kestrel_ingest.adapters.pr_sutra.parse import (
    PR,
    NotAMeasure,
    measure_snapshot,
    parse_list,
    parse_measure,
)
from kestrel_ingest.openstates.identifiers import openstates_bill_key
from kestrel_ingest.pipeline.stage import bill_state
from kestrel_ingest.text.fetch import disallowed_document

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures" / "pr_sutra"


def body(rel: str) -> bytes:
    return gzip.decompress((FIXTURES / rel).read_bytes())


def measure(sutra_id: int):  # type: ignore[no-untyped-def]
    return parse_measure(body(f"measures/{sutra_id}.html.gz"), sutra_id)


def snapshot(sutra_id: int):  # type: ignore[no-untyped-def]
    return measure_snapshot(measure(sutra_id))


def list_ids(since: str, until: str) -> list[int]:
    ids: list[int] = []
    for path in sorted((FIXTURES / "lists").glob(f"{since}_{until}-p*.html.gz")):
        ids.extend(parse_list(gzip.decompress(path.read_bytes())).ids)
    return ids


# --- the event-date list -----------------------------------------------------------------------


def test_the_list_names_each_measure_once_and_links_the_next_page() -> None:
    first = parse_list(body("lists/2026-11-17_2026-11-17-p1.html.gz"))
    assert len(first.ids) == 50 and first.next_page == 2
    assert first.ids[:3] == (161717, 152806, 153125)  # NM0445, PC0164, PC0245
    last = parse_list(body("lists/2026-11-17_2026-11-17-p4.html.gz"))
    assert last.next_page is None and len(last.ids) == 15
    ids = list_ids("2026-11-17", "2026-11-17")
    assert len(ids) == len(set(ids)) == 165


def test_the_wider_range_adds_the_measure_whose_only_event_came_later() -> None:
    day, week = set(list_ids("2026-11-17", "2026-11-17")), set(list_ids("2026-11-17", "2026-11-20"))
    assert week - day == {162050}  # RC0786: an executive session on 2026-11-18
    assert day <= week


def test_a_day_with_no_events_lists_nothing() -> None:
    assert parse_list(body("lists/2026-11-26_2026-11-26-p1.html.gz")).ids == ()


def test_list_urls() -> None:
    assert endpoints.event_list(date(2026, 11, 17), date(2026, 11, 17)) == (
        "https://sutra.oslpr.org/medidas?fecha_evento_desde=2026-11-17"
        "&fecha_evento_hasta=2026-11-17&per_page=50"
    )
    assert endpoints.event_list(date(2026, 11, 17), date(2026, 11, 20), 3).endswith("&page=3")


# --- one measure -------------------------------------------------------------------------------


def test_a_house_bill_through_both_chambers() -> None:
    m = measure(152806)
    assert (m.kind, m.bill_type, m.base_number, m.cuatrienio) == (
        "Proyecto de la Cámara",
        "PC",
        164,
        "2025-2028",
    )
    assert m.filed_on == date(2025, 1, 9)
    assert m.title.startswith("Para crear la Ley de Protección de los Deportes Femeninos;")
    assert len(m.events) == 24  # 'Eventos (24)'
    assert len(m.authors) == 8  # 'Autores (8)'
    assert m.authors[0] == ("924", "Lisie J. Burgos Muñiz", "Autor")
    assert {role for _, _, role in m.authors[1:]} == {"Co-Autor"}

    s = measure_snapshot(m)
    assert (s.source_key, s.identifier, s.session_identifier) == (
        "2025-2028/PC0164",
        "PC 164",
        "2025-2028",
    )
    assert (s.jurisdiction_id, s.origin_chamber_id, s.classification) == (PR, "pr-lower", ("bill",))
    by_text = {a.description: a for a in s.actions}
    assert by_text["Aparece en Primera Lectura del Senado"].chamber_id == "pr-upper"
    assert by_text["Aprobado por el Senado en Votación Final"].chamber_id == "pr-upper"
    # The Senate amended it, so the House (the origin) concurs.
    concur = by_text["Cuerpo de Origen concurre con enmiendas"]
    assert (concur.chamber_id, concur.classification) == ("pr-lower", ("concurrence",))
    # The Senate's committee referral names the committee, kept as published.
    senate_referral = [a for a in s.actions if a.description == "Referido a Comisión(es)"][-1]
    assert senate_referral.chamber_id == "pr-upper"
    assert senate_referral.committee_ref == "Comisión de Juventud, Recreación y Deportes"
    assert bill_state(s).stage == "passed_both"

    assert [(v.chamber_id, v.motion_kind, v.result, v.reported_counts) for v in s.votes] == [
        ("pr-lower", "passage", "pass", {"aye": 32, "nay": 16, "abstain": 1, "absent": 4}),
        ("pr-upper", "passage", "pass", {"aye": 21, "nay": 5, "abstain": 2, "absent": 0}),
        ("pr-lower", "concurrence", "pass", {"aye": 35, "nay": 16, "abstain": 0, "absent": 2}),
    ]
    assert all(not v.casts for v in s.votes)  # SUTRA gives the tally only, never the names
    assert [v.day_seq for v in s.votes] == [13, 22, 23]

    # Texts are listed, never fetched: the filed text, two marked-up texts, the final text, the
    # enrolled text. Reports and vote records are not versions.
    assert [(v.version_label, v.note) for v in s.versions] == [
        ("Radicado", "PC0164.doc"),
        ("Entirillado del Informe", "PC0164-ee.doc"),
        ("Texto de Aprobación Final enviado al Senado", "PC0164-TA.doc"),
        ("Entirillado del Informe", "pc0164-ent.pdf"),
        ("Se dispone que sea enrolado", "PC0164 enrolado.doc"),
    ]
    assert all(
        v.url.startswith("https://sutra.oslpr.org/SutraFilesGen/152806/") for v in s.versions
    )
    assert all(disallowed_document(v.url) for v in s.versions)

    # Public hearings and executive sessions are hearings too, in Puerto Rico's time.
    (hearing, executive) = s.hearings
    assert hearing.starts_at == datetime(2026, 2, 23, 10, tzinfo=ZoneInfo("America/Puerto_Rico"))
    assert hearing.starts_at.utcoffset().total_seconds() == -4 * 3600  # type: ignore[union-attr]
    assert (hearing.location, hearing.committee_name) == (
        "Salón de Audiencias #3",
        "Comisión de Recreación y Deportes",
    )
    assert [i.item_kind for i in (*hearing.items, *executive.items)] == [
        "public_hearing",
        "executive_action",
    ]


def test_a_law() -> None:
    s = snapshot(153232)  # PC0267, Ley 1-2025
    assert s.session_law_cite == "Ley 1-2025"
    state = bill_state(s)
    assert (state.stage, state.executive_action, state.enacted_on) == (
        "enacted",
        "signed",
        date(2025, 3, 19),
    )
    sent, law = s.actions[-2:]
    assert (sent.description, sent.chamber_id, sent.actor) == (
        "Enviado a la Gobernadora",
        None,
        "executive",
    )
    assert (law.description, law.classification) == ("Ley 1-2025", ("executive-signature",))
    assert s.versions[-1].version_label == "Ley 1-2025"
    # 'Miembros PNP' (the majority caucus) is listed as an author, kept as published.
    assert [sp.name_raw for sp in s.sponsors] == ["Carlos J. Méndez Núñez", "Miembros PNP -"]


def test_an_appointment_confirmed_by_both_chambers() -> None:
    s = snapshot(161717)  # NM0445
    assert (s.bill_type, s.origin_chamber_id, s.classification) == (
        "NM",
        "pr-upper",
        ("appointment",),
    )
    assert s.actions[0].description == "Nominado" and s.actions[0].actor == "executive"
    assert [
        (v.chamber_id, v.reported_counts["aye"], v.reported_counts["nay"]) for v in s.votes
    ] == [
        ("pr-upper", 25, 2),
        ("pr-lower", 34, 17),
    ]
    assert bill_state(s).stage == "passed_both"


def test_a_simple_resolution_stops_at_its_own_chamber() -> None:
    s = snapshot(163066)  # RS0693, filed 2026-11-17
    assert (s.identifier, s.simple_resolution, s.classification) == (
        "RS 693",
        True,
        ("resolution",),
    )
    assert [(a.description, a.classification) for a in s.actions] == [
        ("Radicado", ("filing", "introduction"))
    ]


def test_an_unused_id_is_not_a_measure() -> None:
    with pytest.raises(NotAMeasure):
        measure(163068)


def test_every_recorded_measure_parses() -> None:
    """Every page: a heading, a cuatrienio, a date on every event, the author count the page's
    own tab gives, and no stage past what the measure's kind can reach."""
    seen = 0
    for path in sorted((FIXTURES / "measures").glob("*.html.gz")):
        sutra_id = int(path.name.split(".")[0])
        raw = gzip.decompress(path.read_bytes())
        if sutra_id in (163068, 163069):
            continue
        m = parse_measure(raw, sutra_id)
        tabs = re.search(rb"Eventos \((\d+)\)", raw)
        authors = re.search(rb"Autores \((\d+)\)", raw)
        assert tabs and len(m.events) == int(tabs[1]), sutra_id
        assert len(m.authors) == (int(authors[1]) if authors else 0), sutra_id
        assert m.cuatrienio == "2025-2028"
        s = measure_snapshot(m)
        stage = bill_state(s).stage
        if s.simple_resolution:
            assert stage in {"introduced", "in_committee", "passed_committee", "passed_origin"}
        seen += 1
    assert seen == 167


# --- the action table, the identity, the due list ----------------------------------------------


@pytest.mark.parametrize(
    ("text", "classes"),
    [
        ("Radicado", ("filing", "introduction")),
        ("Aparece en Primera Lectura de la Cámara", ("reading-1",)),
        ("Referido a Comisión(es)", ("referral-committee",)),
        ("Devuelto a la Comisión(es)", ("referral-committee",)),
        ("1er Informe Comisión rendido con enmiendas", ("committee-passage-favorable",)),
        ("2do Informe Comisión rendido sin enmiendas", ("committee-passage-favorable",)),
        ("1er Informe Conjunto Comisiones rendido con enmiendas", ("committee-passage-favorable",)),
        ("1er Informe Parcial rendido", ()),
        ("Comisión no recomienda aprobación de la medida", ("committee-passage-unfavorable",)),
        ("Aprobado por Cámara en Votación Final", ("passage",)),
        ("Aprobado por el Senado en Votación Final", ("passage",)),
        ("Aprobada por Cámara por unanimidad", ("passage",)),
        ("Aprobado por el Senado conforme a la Regla 40.4", ("passage",)),
        ("Derrotada por Cámara en Votación Final", ("failure",)),
        ("Se reconsidere Votación Final", ("reconsideration",)),
        ("Aprobado con enmiendas del informe", ("amendment-passage",)),
        ("Cuerpo de Origen concurre con enmiendas", ("concurrence",)),
        ("Cuerpo de Origen no concurre con enmiendas", ()),
        ("Senado aprueba informe de Comité de Conferencia", ("concurrence",)),
        ("Retirada por su Autor", ("withdrawal",)),
        ("Enviado a la Gobernadora", ("executive-receipt",)),
        ("Ley 1-2025", ("executive-signature",)),
        ("En el Calendario de Ordenes Especiales del Senado", ()),
        ("Vista Pública: Salón de Audiencias #3", ()),
    ],
)
def test_the_action_table(text: str, classes: tuple[str, ...]) -> None:
    assert kind_of(text).classes == classes


def test_a_sutra_measure_and_its_open_states_copy_are_one_bill() -> None:
    """Open States writes 'PC0164' in session '2025-2028' (rule 6)."""
    s = snapshot(152806)
    key, parsed = openstates_bill_key(PR, "pr", "2025-2028", "pr-lower", "PC0164")
    assert (key.session_identifier, key.bill_type, key.base_number) == (
        s.session_identifier,
        s.bill_type,
        s.base_number,
    )
    assert parsed.identifier == s.identifier


def test_the_due_list_puts_never_fetched_first_then_the_oldest() -> None:
    now = datetime(2026, 11, 17, 18, 0, tzinfo=ZoneInfo("UTC"))

    def at(minutes: int) -> str:
        return (now - timedelta(minutes=minutes)).isoformat()

    fetched = {"1": at(30), "2": at(5), "4": at(60 * 30), "5": at(60)}
    # 1 is 30 min old (due), 2 is 5 min old (not due), 3 never fetched; 4 is only in the
    # lookback list and a day old (due), 5 only there and an hour old (not due).
    assert due_ids([1, 2, 3], [4, 5], fetched, now, 10) == [3, 4, 1]
    assert due_ids([1, 2, 3], [4, 5], fetched, now, 2) == [3, 4]


def test_dates_are_puerto_ricos_own() -> None:
    e = measure(152806).events[5]
    assert (e.on, e.time) == (date(2026, 2, 23), time(10, 0))
