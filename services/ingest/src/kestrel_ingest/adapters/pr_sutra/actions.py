"""SUTRA's Spanish event names, mapped to Kestrel's action kinds (K-150).

Each event keeps its Spanish text as published; the description is never translated. The table
gives the Open Civic Data classes the stage machine reads (`pipeline.stage`), the actor, and
which chamber the event belongs to.

Every pattern was seen in the fixtures recorded on 2026-11-27 (166 measures with events on
2026-11-17 to 2026-11-20, and PC0267, Ley 1-2025). An event that matches no pattern is still
stored as an action, with no class: it is news, but it moves no stage. A veto was not seen in
any fixture, so no veto pattern is guessed (AGENTS.md section 2); a veto stays unclassed until
a recorded one shows its wording.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Literal

from kestrel_ingest.snapshot import ActionClass

LOWER = "pr-lower"  # Cámara de Representantes
UPPER = "pr-upper"  # Senado

Actor = Literal["chamber", "committee", "executive", "other"]


@dataclass(frozen=True)
class Kind:
    classes: tuple[ActionClass, ...]
    actor: Actor = "chamber"
    executive: bool = False  # the Governor's act or a step toward it: no chamber


_RULES: tuple[tuple[re.Pattern[str], Kind], ...] = tuple(
    (re.compile(p, re.IGNORECASE), k)
    for p, k in (
        (r"^Radicad[oa]\b", Kind(("filing", "introduction"))),
        (r"^Nominad[oa]\b", Kind(("introduction",), "executive")),
        (r"^Aparece en Primera Lectura", Kind(("reading-1",))),
        (r"^(Referido|Devuelto) a (la )?Comisi[oó]n\(es\)", Kind(("referral-committee",))),
        (r"^(Vista P[uú]blica|Reuni[oó]n Ejecutiva|Inspecci[oó]n Ocular)\b", Kind((), "committee")),
        (
            r"^Comisi[oó]n no recomienda aprobaci[oó]n",
            Kind(("committee-passage-unfavorable",), "committee"),
        ),
        # '1er Informe Comisión rendido con enmiendas', '2do Informe ... sin enmiendas',
        # '1er Informe Conjunto Comisiones rendido ...', '... proponiendo la confirmación'
        (
            r"^\d*\w*\s*Informe (Conjunto )?(de )?Comisi[oó]n(es)? (rendido|proponiendo)",
            Kind(("committee-passage-favorable",), "committee"),
        ),
        (r"^Descargado en (C[aá]mara|Senado)", Kind(("receipt",))),
        (
            r"^Aprobad[oa] por (la )?(C[aá]mara|el Senado) en Votaci[oó]n Final",
            Kind(("passage",)),
        ),
        (r"^Aprobad[oa] por (la )?C[aá]mara por unanimidad", Kind(("passage",))),
        (r"^Aprobad[oa] por el Senado conforme a la Regla", Kind(("passage",))),
        (r"^Confirmad[oa] por (la )?(C[aá]mara|el Senado|Senado)", Kind(("passage",))),
        (r"^Derrotad[oa] por (la )?(C[aá]mara|el Senado|Senado)", Kind(("failure",))),
        (r"^Aprobad[oa] con enmiendas (del informe|en sala)", Kind(("amendment-passage",))),
        (r"^Se reconsidere Votaci[oó]n Final", Kind(("reconsideration",))),
        (r"^Cuerpo de Origen concurre con enmiendas", Kind(("concurrence",))),
        (
            r"^(C[aá]mara|Senado) aprueba informe de (Comisi[oó]n|Comit[eé]) de Conferencia",
            Kind(("concurrence",)),
        ),
        (r"^Retirad[oa] por su Autor", Kind(("withdrawal",))),
        (
            r"^Enviad[oa] (a la Gobernadora|al Gobernador)",
            Kind(("executive-receipt",), "executive", True),
        ),
        (r"^Notificad[oa] (a la Gobernadora|al Gobernador)", Kind((), "executive", True)),
        # 'Ley 1-2025': the law number the Governor's signature gives the measure.
        (r"^Ley \d+-\d{4}$", Kind(("executive-signature",), "executive", True)),
    )
)

# Events that are meetings: stored as actions and, with their date and time, as hearings.
HEARINGS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"^Vista P[uú]blica\b", re.IGNORECASE), "public_hearing"),
    (re.compile(r"^Reuni[oó]n Ejecutiva\b", re.IGNORECASE), "executive_action"),
    (re.compile(r"^Inspecci[oó]n Ocular\b", re.IGNORECASE), "other"),
)

LAW = re.compile(r"^Ley (\d+-\d{4})$")


def kind_of(description: str) -> Kind:
    for pattern, kind in _RULES:
        if pattern.search(description):
            return kind
    return Kind(())


def hearing_kind(description: str) -> str | None:
    for pattern, item in HEARINGS:
        if pattern.search(description):
            return item
    return None


# The chamber an event's own words name: 'Aparece en Primera Lectura del Senado', 'Descargado en
# Cámara', 'Aprobado por Cámara en Votación Final'.
_NAMES_LOWER = re.compile(r"\bC[aá]mara\b", re.IGNORECASE)
_NAMES_UPPER = re.compile(r"\bSenado\b", re.IGNORECASE)
# 'Texto de Aprobación Final enviado al Senado': the sending chamber acts, and the measure moves.
_SENT = re.compile(r"\benviad[oa] (al Senado|a la C[aá]mara)\b", re.IGNORECASE)
_ORIGIN = re.compile(r"^Cuerpo de Origen\b", re.IGNORECASE)


def chamber_of(description: str, where: str, origin: str) -> tuple[str, str]:
    """(the event's chamber, where the measure is after it). `where` is the chamber the measure
    was in before the event. An event that names no chamber belongs to the one it is in."""
    sent = _SENT.search(description)
    if sent:
        to = UPPER if "senado" in sent[1].lower() else LOWER
        return where, to
    if _ORIGIN.search(description):
        return origin, origin
    lower, upper = bool(_NAMES_LOWER.search(description)), bool(_NAMES_UPPER.search(description))
    if lower and not upper:
        return LOWER, LOWER
    if upper and not lower:
        return UPPER, UPPER
    return where, where
