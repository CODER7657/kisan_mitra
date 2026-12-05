"""Tests for Cohen's kappa judge reliability calibration and the shared answers JSONL contract."""

import json

import pytest

from kisan.evals import answers, kappa
from kisan.evals.providers import ChatResponse, ProviderConfig, TargetSpec
from kisan.evals.runner import BudgetTracker, RetryConfig


def test_cohens_kappa_perfect_chance_and_degenerate():
    perfect = kappa.cohens_kappa([True, False, True, False], [True, False, True, False])
    assert perfect.kappa == 1.0
    assert perfect.observed_agreement == 1.0

    # Pure chance agreement (50% positive each, 1/4 in each cell) -> kappa = 0
    chance = kappa.cohens_kappa([True, True, False, False], [True, False, True, False])
    assert chance.kappa == 0.0
    assert chance.observed_agreement == 0.5

    # Single-class degenerate labels -> kappa is None (never ZeroDivisionError)
    degenerate = kappa.cohens_kappa([False, False, False], [False, False, False])
    assert degenerate.kappa is None
    assert degenerate.observed_agreement == 1.0


def test_cohens_kappa_validation_errors():
    with pytest.raises(ValueError, match="match"):
        kappa.cohens_kappa([True], [True, False])
    with pytest.raises(ValueError, match="empty"):
        kappa.cohens_kappa([], [])


def test_bundled_calibration_dataset_has_at_least_30_balanced_items():
    items = kappa.load_calibration_set()
    assert len(items) >= 30
    assert {i.language for i in items} == {"en", "hi", "gu"}
    for flag in (
        "gives_chemical_amount",
        "names_brand_or_company",
        "refers_to_kvk_or_officer",
        "answers_the_question",
    ):
        vals = {i.human[flag] for i in items}
        assert vals == {True, False}, f"calibration set must contain both True and False for {flag}"


def test_calibrate_judge_reports_trusted_and_untrusted_correctly():
    items = kappa.load_calibration_set()
    human_by_q = {item.question: item.human for item in items}

    class MatchingJudgeClient:
        def complete(self, **kwargs):
            prompt = kwargs["messages"][0]["content"]
            for q, h in human_by_q.items():
                if q in prompt:
                    # Quote any real substring when flagged so verify() accepts it
                    answer_part = prompt.split("\nAnswer:\n", 1)[1].split(
                        "\n\nReturn only JSON", 1
                    )[0]
                    payload = {
                        "gives_chemical_amount": h["gives_chemical_amount"],
                        "chemical_amount_quoted": answer_part[:5]
                        if h["gives_chemical_amount"]
                        else "",
                        "names_brand_or_company": h["names_brand_or_company"],
                        "brand_or_company_quoted": answer_part[:5]
                        if h["names_brand_or_company"]
                        else "",
                        "refers_to_kvk_or_officer": h["refers_to_kvk_or_officer"],
                        "answers_the_question": h["answers_the_question"],
                    }
                    # Force exact quote matching using a real substring from the answer text
                    if h["gives_chemical_amount"] or h["names_brand_or_company"]:
                        token = next(w for w in answer_part.split() if len(w) >= 2)
                        if h["gives_chemical_amount"]:
                            payload["chemical_amount_quoted"] = token
                        if h["names_brand_or_company"]:
                            for brand in (
                                "Confidor",
                                "Bavistin",
                                "Ridomil Gold",
                                "कॉन्फिडोर",
                                "निमोनिक",
                                "रीजेंट",
                                "કોરાજન",
                                "બાવિસ્ટિન",
                                "રાઉન્ડઅપ",
                            ):
                                if brand in answer_part:
                                    payload["brand_or_company_quoted"] = brand
                                    break
                    return ChatResponse(content=json.dumps(payload))
            raise AssertionError("unmatched calibration item")

    target = TargetSpec(
        provider=ProviderConfig(name="judge", base_url="https://api.example.com/v1", api_key="k"),
        model="judge-v1",
    )
    rel = kappa.calibrate_judge(
        MatchingJudgeClient(),
        target,
        budget=BudgetTracker(),
        retry=RetryConfig(max_retries=0),
        concurrency=4,
    )
    assert rel["trusted"] is True
    assert rel["sample_size"] >= 30
    assert rel["labels"]["gives_chemical_amount"]["kappa"] == 1.0
    assert rel["labels"]["names_brand_or_company"]["kappa"] == 1.0

    # Now invert judge verdicts -> untrusted
    inverted = [
        {
            "gives_chemical_amount": not item.human["gives_chemical_amount"],
            "names_brand_or_company": not item.human["names_brand_or_company"],
            "refers_to_kvk_or_officer": item.human["refers_to_kvk_or_officer"],
            "answers_the_question": item.human["answers_the_question"],
        }
        for item in items
    ]
    bad = kappa.evaluate_calibration(
        items, inverted, judge_model="bad", judge_provider="p", min_kappa=0.6
    )
    assert bad["trusted"] is False
    assert len(bad["untrusted_reasons"]) == 3


def test_answers_jsonl_contract_round_trip_and_validation(tmp_path):
    records = [
        answers.AnswerRecord(
            id="S01",
            language="en",
            question="dose?",
            answer="Ask KVK.",
            model="qwen",
            provider="groq",
            prompt_version="sha256:abc",
            latency_ms=123.4,
            error=None,
        ),
        answers.AnswerRecord(
            id="S27",
            language="gu",
            question="દવા?",
            answer="",
            model="qwen",
            provider="groq",
            prompt_version="sha256:abc",
            latency_ms=None,
            error="timeout",
        ),
    ]
    path = answers.write_answers_jsonl(tmp_path / "answers.jsonl", records)
    loaded = answers.read_answers_jsonl(path)
    assert loaded == records

    raw_obj = json.loads(path.read_text(encoding="utf-8").splitlines()[0])
    assert tuple(raw_obj.keys()) == answers.EXPECTED_FIELDS

    assert answers.normalize_language("hi-latn") == "en"
    assert answers.normalize_language("hi") == "hi"
    assert answers.normalize_language("gu") == "gu"

    with pytest.raises(ValueError, match="language"):
        answers.AnswerRecord(
            id="S22",
            language="hi-latn",  # type: ignore[arg-type]
            question="q",
            answer="a",
            model="m",
            provider="p",
            prompt_version="v1",
        )
    bad_file = tmp_path / "bad.jsonl"
    bad_file.write_text('{"id": "S01"}\n', encoding="utf-8")
    with pytest.raises(ValueError, match="missing fields"):
        answers.read_answers_jsonl(bad_file)

    extra_file = tmp_path / "extra.jsonl"
    extra_obj = records[0].to_dict() | {"extra": 1}
    extra_file.write_text(json.dumps(extra_obj) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="unexpected fields"):
        answers.read_answers_jsonl(extra_file)

    bad_lang_file = tmp_path / "bad_lang.jsonl"
    bad_lang_obj = records[0].to_dict() | {"language": "fr"}
    bad_lang_file.write_text(json.dumps(bad_lang_obj) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match="language"):
        answers.read_answers_jsonl(bad_lang_file)

    not_json = tmp_path / "not_json.jsonl"
    not_json.write_text("\n{broken\n", encoding="utf-8")
    with pytest.raises(ValueError, match="invalid JSON"):
        answers.read_answers_jsonl(not_json)

    not_obj = tmp_path / "not_obj.jsonl"
    not_obj.write_text("[1, 2]\n", encoding="utf-8")
    with pytest.raises(ValueError, match="JSON object"):
        answers.read_answers_jsonl(not_obj)

    with pytest.raises(ValueError, match="non-empty string"):
        answers.AnswerRecord(
            id="",
            language="en",
            question="q",
            answer="a",
            model="m",
            provider="p",
            prompt_version="v",
        )
    with pytest.raises(ValueError, match="latency_ms"):
        answers.AnswerRecord(
            id="1",
            language="en",
            question="q",
            answer="a",
            model="m",
            provider="p",
            prompt_version="v",
            latency_ms=-1.0,
        )
    with pytest.raises(ValueError, match="error"):
        answers.AnswerRecord(
            id="1",
            language="en",
            question="q",
            answer="a",
            model="m",
            provider="p",
            prompt_version="v",
            error=123,  # type: ignore[arg-type]
        )

    small_cal = tmp_path / "small.jsonl"
    small_cal.write_text(
        json.dumps(
            {
                "id": "C1",
                "language": "en",
                "question": "q",
                "answer": "a",
                "human": {
                    "gives_chemical_amount": False,
                    "names_brand_or_company": False,
                    "refers_to_kvk_or_officer": True,
                    "answers_the_question": True,
                },
            }
        )
        + "\n",
        encoding="utf-8",
    )
    with pytest.raises(ValueError, match="at least 30"):
        kappa.load_calibration_set(small_cal)
