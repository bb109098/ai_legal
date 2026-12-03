"""Official-app REST EC query model and surveyWise JSON bodies (no network).

The TNREGINET Android app lets the user add one village + survey, tap Add,
add another pair, and then submit **one** search whose JSON carries every
pair in ``frmECSurveyBeans``. Engine B should send the same shape.

Internal representation is a list of village units, each with one or more
surveys. ``build_survey_wise_requests`` can emit:

* ``combined`` — one body, all beans (the official-app / default shape)
* ``per_village`` — one body per village (fallback if a mixed array is
  later shown to be rejected). Downstream count/split/merge should call
  this helper rather than fork into two pipelines.

This module does not talk to the portal.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, Iterable, List, Sequence, Tuple

SHAPE_COMBINED = "combined"
SHAPE_PER_VILLAGE = "per_village"
DEFAULT_SHAPE = SHAPE_COMBINED

FLAG_FIELDS = ("isWardBlockWise", "isPlotFlatWise", "isRevenueVillage")


def split_sro_id(raw: str) -> str:
    """Official app: dropdown values like '20445:1' are split on ':'."""
    text = (raw or "").strip()
    return text.split(":", 1)[0].strip() if text else ""


@dataclass(frozen=True)
class SurveyRef:
    survey_no: str
    survey_subdiv: str = ""

    def as_bean_fields(self) -> Dict[str, str]:
        return {
            "surveyNo": str(self.survey_no).strip(),
            "surveySubDiv": str(self.survey_subdiv or "").strip(),
        }


@dataclass(frozen=True)
class VillageUnit:
    """One village plus the surveys to search there."""

    village_name: str
    sur_village_id: str
    surveys: Tuple[SurveyRef, ...]

    def __post_init__(self) -> None:
        if not str(self.village_name or "").strip():
            raise ValueError("village_name is required")
        if not str(self.sur_village_id or "").strip():
            raise ValueError("sur_village_id is required")
        if not self.surveys:
            raise ValueError("each village unit needs at least one survey")


def expand_union(
    villages: Sequence[Tuple[str, str]],
    surveys: Sequence[SurveyRef],
) -> List[VillageUnit]:
    """Engine A union: every chain survey in every chain village.

    ``villages`` is a sequence of ``(village_name, sur_village_id)``.
    """
    refs = tuple(surveys)
    if not refs:
        raise ValueError("surveys are required")
    units = []
    for name, vid in villages:
        units.append(VillageUnit(village_name=name, sur_village_id=vid, surveys=refs))
    if not units:
        raise ValueError("villages are required")
    return units


def iter_beans(
    units: Sequence[VillageUnit],
    start_survey_id: int = 1,
) -> List[Dict[str, Any]]:
    """Flatten units into official-app ``frmECSurveyBeans`` items."""
    beans: List[Dict[str, Any]] = []
    survey_id = int(start_survey_id)
    for unit in units:
        for survey in unit.surveys:
            bean = {
                "surVillageId": str(unit.sur_village_id).strip(),
                "villageName": str(unit.village_name).strip(),
                **survey.as_bean_fields(),
                "surveyId": survey_id,
            }
            beans.append(bean)
            survey_id += 1
    return beans


def survey_wise_body(
    *,
    sro_id: str,
    reg_sro_name: str,
    beans: Sequence[Dict[str, Any]],
    date_start: str,
    date_end: str,
    lang_id: int = 1,
    is_ward_block_wise: bool = False,
    is_plot_flat_wise: bool = False,
    is_revenue_village: bool = False,
) -> Dict[str, Any]:
    """Build the JSON body recorded for ECViewRest/surveyWise (dry run §39)."""
    if not beans:
        raise ValueError("frmECSurveyBeans must not be empty")
    return {
        "langId": int(lang_id),
        "sroId": split_sro_id(sro_id),
        "regSroName": str(reg_sro_name).strip(),
        "ecPeriodStartDate": str(date_start).strip(),
        "ecPeriodEndDate": str(date_end).strip(),
        "isWardBlockWise": bool(is_ward_block_wise),
        "isPlotFlatWise": bool(is_plot_flat_wise),
        "isRevenueVillage": bool(is_revenue_village),
        "frmECSurveyBeans": list(beans),
    }


def build_survey_wise_requests(
    *,
    sro_id: str,
    reg_sro_name: str,
    units: Sequence[VillageUnit],
    date_start: str,
    date_end: str,
    shape: str = DEFAULT_SHAPE,
    lang_id: int = 1,
) -> List[Dict[str, Any]]:
    """Return one or more request descriptors (no HTTP).

    Each descriptor has ``shape``, ``village_names``, and ``body`` (the JSON
    that would be POSTed to ``ECViewRest/surveyWise``).
    """
    mode = (shape or DEFAULT_SHAPE).strip().lower()
    if mode not in (SHAPE_COMBINED, SHAPE_PER_VILLAGE):
        raise ValueError("shape must be %r or %r, not %r" % (SHAPE_COMBINED, SHAPE_PER_VILLAGE, shape))
    if not units:
        raise ValueError("units are required")

    if mode == SHAPE_COMBINED:
        beans = iter_beans(units, start_survey_id=1)
        body = survey_wise_body(
            sro_id=sro_id,
            reg_sro_name=reg_sro_name,
            beans=beans,
            date_start=date_start,
            date_end=date_end,
            lang_id=lang_id,
        )
        names = [u.village_name for u in units]
        return [{"shape": SHAPE_COMBINED, "village_names": names, "body": body}]

    requests: List[Dict[str, Any]] = []
    for unit in units:
        beans = iter_beans([unit], start_survey_id=1)
        body = survey_wise_body(
            sro_id=sro_id,
            reg_sro_name=reg_sro_name,
            beans=beans,
            date_start=date_start,
            date_end=date_end,
            lang_id=lang_id,
        )
        requests.append(
            {
                "shape": SHAPE_PER_VILLAGE,
                "village_names": [unit.village_name],
                "body": body,
            }
        )
    return requests


def requested_village_names(requests: Sequence[Dict[str, Any]]) -> List[str]:
    names: List[str] = []
    seen = set()
    for req in requests:
        for name in req.get("village_names") or []:
            if name not in seen:
                seen.add(name)
                names.append(name)
    return names


def crosscheck_villages(requested: Iterable[str], observed: Iterable[str]) -> None:
    """Fail loud if a requested village is missing from the result text/entries.

    A 200 response that silently honoured only the first bean must not pass.
    Comparison is exact on stripped labels (Engine A / dropdown verbatim).
    """
    want = [str(v).strip() for v in requested if str(v).strip()]
    have = {str(v).strip() for v in observed if str(v).strip()}
    missing = [v for v in want if v not in have]
    if missing:
        raise VillageCrosscheckError(
            "REST EC result is missing requested village(s): %s (observed %s)"
            % (", ".join(missing), ", ".join(sorted(have)) or "<none>")
        )


class VillageCrosscheckError(ValueError):
    """A requested village did not appear in the returned EC."""


def document_wise_body(
    *,
    sro_id: str,
    doc_no: str,
    reg_year: str,
    doc_type_id: str = "1",
    lang_id: int = 1,
    is_pr_doc_wise: bool = False,
) -> Dict[str, Any]:
    """JSON body for getDocSearchPropBean and getDocument (3520.js viewECModel)."""
    sro = split_sro_id(sro_id)
    if not sro:
        raise ValueError("sro_id is required")
    doc = "" if doc_no is None else str(doc_no).strip()
    year = "" if reg_year is None else str(reg_year).strip()
    if not doc or not year:
        raise ValueError("doc_no and reg_year are required")
    dtype = "" if doc_type_id is None else str(doc_type_id).strip()
    return {
        "sroId": sro,
        "docNO": doc,  # official spelling is docNO, not docNo
        "regYear": year,
        "docTypeId": dtype or "1",
        "langId": int(lang_id),
        "isPrDocWise": bool(is_pr_doc_wise),
    }

