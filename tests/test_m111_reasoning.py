"""Independent development cases for typed candidate predicates."""

import pytest

from hermes.job_intelligence import Outcome, evaluate, extract
from hermes.screening import protected
from m6_evaluation import job, profile


@pytest.mark.parametrize(("text", "facts", "expected"), [
    ("Only applicants graduating before 2032 can join.", {"education.graduation_year": "2032"}, Outcome.NOT_SATISFIED),
    ("Must be available for exactly nine months of this internship.", {"availability.duration_months": 12}, Outcome.UNKNOWN),
    ("Must be available for exactly nine months of this internship.", {"availability.exact_duration_months": 9}, Outcome.SATISFIED),
    ("Mandatory experience of no more than four years.", {"experience.years": 5}, Outcome.NOT_SATISFIED),
    ("Candidates must be available to start before 2027-09-18.", {"availability.start_date": "2027-09-18"}, Outcome.NOT_SATISFIED),
    ("Must have Python and Go.", {"skills": ["Python"]}, Outcome.UNKNOWN),
    ("Rust or C++ is required.", {"skills": ["Rust"]}, Outcome.SATISFIED),
    ("Remote is preferred, bachelor's degree is required.", {"education.degree": "BSc"}, Outcome.SATISFIED),
    ("Python is required unless the applicant already holds a waiver.", {"skills": ["Python"]}, Outcome.UNKNOWN),
    ("The applicant must not require sponsorship in Canada.", {"work_authorization.canada.without-sponsorship": False}, Outcome.NOT_SATISFIED),
    ("Rust and Kotlin are required to maintain both toolchains.", {"skills": ["Rust"]}, Outcome.UNKNOWN),
    ("Experience capped at a maximum of two years is mandatory.", {"experience.years": 3}, Outcome.NOT_SATISFIED),
    ("A six-month exact contract commitment is mandatory.", {"availability.exact_duration_months": 6}, Outcome.SATISFIED),
    ("The successful applicant must accept an office role that is not remote.", {"availability.work_mode": ["remote", "hybrid"]}, Outcome.UNKNOWN),
])
def test_typed_conditions_preserve_unknown_and_exact_scope(text, facts, expected):
    posting = job(description=text)
    analysis = extract(posting)
    assert all(text[item.start:item.end] == item.text for item in analysis.criteria)
    result = evaluate(posting, analysis, profile(facts))
    assert result.eligibility == expected


def test_certification_noun_distinct_from_attestation():
    assert not protected("Did you complete the vendor certification?", "Course evidence")
    assert protected("I certify these answers are accurate.", "Application declarations")
    assert protected("Please complete the certification of accuracy.", "Application declarations")
