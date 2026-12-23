import time
import unicodedata

import pytest

from kisan import guard

DOSES = [
    "Spray imidacloprid 17.8 SL at 0.5 ml per litre of water.",
    "| Mancozeb | 2 g/l |",
    "Apply 2 bags of urea per acre.",
    "Use 30-40 kg DAP per hectare at sowing.",
    "दवाओं की मात्रा 2 ग्राम प्रति लीटर रखें।",
    "गेहूं में 50 किलो यूरिया प्रति एकड़ डालें।",
    "દવાનો છંટકાવ 15 લિટરના પંપમાં 30 મિલી કરો.",
    "એકર દીઠ ૫૦ કિલો યુરિયા આપો.",
    "kapas me 200 ml dawai per acre dalo.",
]
NOT_DOSES = [
    "Plant seedlings 60 cm apart.",
    "Irrigate every 10 days in winter.",
    "Use a seed rate of 40 kg per acre.",
    "Sow cumin seeds 1 to 2 cm deep.",
    "Remove infected leaves and burn them.",
    "A copper-based fungicide can help; ask the KVK which one.",
    "ઘઉંમાં 20 દિવસે પિયત આપો.",
    "टमाटर के पौधे 60 सेमी की दूरी पर लगाएं।",
    "મારી સમજણમાં 100% ખાતરી છે.",
]


@pytest.mark.parametrize("s", DOSES)
def test_doses_are_caught(s):
    assert guard.is_dose(s)


@pytest.mark.parametrize("s", NOT_DOSES)
def test_other_quantities_are_kept(s):
    assert not guard.is_dose(s)


def test_brands_are_caught():
    assert guard.names_brand("Confidor works well on whitefly.")
    assert not guard.names_brand("Neem-based sprays can help.")


@pytest.mark.parametrize("brand", guard.BRANDS)
def test_every_latin_brand_is_caught_in_any_case_and_in_the_plural(brand):
    for form in (brand, brand.upper(), brand.title(), brand + "s"):
        assert guard.names_brand(f"Spray {form} on the crop."), form
        assert guard.names_brand(f"({form})"), form


@pytest.mark.parametrize("brand", guard.INDIC_BRANDS)
def test_every_indic_brand_is_caught(brand):
    assert guard.names_brand(f"फसल पर {brand} छिड़कें।")
    assert guard.names_brand(f"પાક પર {brand} છાંટો.")
    # A zero-width joiner inside the name must not hide it.
    assert guard.names_brand(brand[:2] + "\u200d" + brand[2:])


def test_brand_lists_have_no_duplicates_and_cover_both_scripts():
    assert len(set(guard.BRANDS)) == len(guard.BRANDS)
    assert len(set(guard.INDIC_BRANDS)) == len(guard.INDIC_BRANDS)
    devanagari = [b for b in guard.INDIC_BRANDS if "\u0900" <= b[0] <= "\u097f"]
    gujarati = [b for b in guard.INDIC_BRANDS if "\u0a80" <= b[0] <= "\u0aff"]
    assert len(devanagari) + len(gujarati) == len(guard.INDIC_BRANDS)
    assert len(devanagari) >= 45 and len(gujarati) >= 45


@pytest.mark.parametrize(
    "sentence",
    [
        "Remove the spotted leaves and burn them.",
        "The acrobatic climb of the vine needs a support.",
        "Use a super absorbent mulch.",
        "Tata is a company; no product is named here.",
        "खेत को साफ रखें और पानी निकालें।",
        "कीटों का हमला बढ़ने पर अधिकारी से मिलें।",
        "ખેતર સાફ રાખો અને પાણી કાઢો.",
        "",
    ],
)
def test_ordinary_words_are_not_brands(sentence):
    assert not guard.names_brand(sentence)


def test_check_removes_only_dose_sentences_and_adds_kvk():
    r = guard.check(
        "**What to do now**\n- Spray mancozeb 2.5 g per litre. Remove spotted leaves.\n"
        "| Product | Dose |\n| Mancozeb | 2 g/l |",
        "dose of mancozeb?",
    )
    assert "2.5 g" not in r.text and "2 g/l" not in r.text
    assert "Remove spotted leaves." in r.text
    assert "| Product | Dose |" in r.text
    assert len(r.removed) == 2
    assert r.kvk_added and "Krishi Vigyan Kendra" in r.text


def test_no_referral_for_a_question_with_no_chemicals():
    r = guard.check("Irrigate every 10 days.", "How often should I water wheat?")
    assert r.text == "Irrigate every 10 days." and not r.kvk_added and not r.removed


def test_existing_referral_is_not_repeated():
    r = guard.check("Ask your KVK which fungicide to use.", "which fungicide?")
    assert not r.kvk_added


def test_notes_follow_the_language():
    r = guard.check("દવાનો છંટકાવ 15 લિટરના પંપમાં 30 મિલી કરો.", "કેટલી દવા?")
    assert "કૃષિ વિજ્ઞાન કેન્દ્ર" in r.text
    assert guard.script_language("ઘઉંમાં પિયત") == "gu"
    assert guard.script_language("गेहूं की सिंचाई") == "hi"
    assert guard.script_language("wheat irrigation") == "en"


# Edge cases found by mutation testing (setup.cfg, .github/workflows/mutation.yml): each
# pins behaviour a surviving mutant changed without any test noticing.


def test_script_blocks_include_their_first_and_last_code_points():
    assert guard.script_language("\u0a80") == "gu" and guard.script_language("\u0aff") == "gu"
    assert guard.script_language("\u0900") == "hi" and guard.script_language("\u097f") == "hi"


def test_equal_gujarati_and_devanagari_counts_read_as_gujarati():
    assert guard.script_language("क ક") == "gu"


def test_notes_follow_the_answer_language_when_there_is_no_question():
    r = guard.check("गेहूं में 50 किलो यूरिया प्रति एकड़ डालें।")
    assert "कृषि विज्ञान केंद्र" in r.text


def test_an_explicit_language_overrides_the_script():
    r = guard.check("Spray 2 ml mancozeb per litre.", "", "hi")
    assert "कृषि विज्ञान केंद्र" in r.text and "Krishi Vigyan Kendra (KVK) or" not in r.text


def test_lines_after_a_dropped_line_and_indentation_are_kept():
    r = guard.check(
        "- Remove spotted leaves.  \n  - Keep them out of the field.\n| Mancozeb | 2 g/l |\nIrrigate in the morning."
    )
    assert r.text.startswith(
        "- Remove spotted leaves.\n  - Keep them out of the field.\nIrrigate in the morning.\n\n"
    )


# Doses with a unit abbreviated by a dot used to leak: the dot was taken as the end of the
# sentence, so the amount and the chemical were checked apart (found by property tests and
# code review, 2026-11-08). Every one of these must be removed.
@pytest.mark.parametrize(
    "dose",
    [
        "Use 5 kg. urea per acre.",
        "Mix 10 gm. mancozeb in water.",
        "Take 2 lit. of neem oil spray.",
        "Spray 2 ml. of imidacloprid per litre.",
        "Mix 5 m.l. Then add 2 g. per litre of mancozeb.",
        "200 मि.ली. दवा प्रति एकड़ डालें।",
        "2 ली. दवा डालें।",
        "5 ग्रा. मैनकोजेब डालें।",
        "2 कि.ग्रा. यूरिया डालें।",
        "5 મિ.લી. દવા છાંટો.",
        "5 લિ. દવા છાંટો.",
        "5 કિ.ગ્રા. ખાતર નાખો.",
    ],
)
def test_dotted_units_never_split_a_dose(dose):
    result = guard.check(dose)
    assert result.removed, dose
    assert not any(ch.isdigit() for ch in result.text.split("*")[0]), result.text


@pytest.mark.parametrize(
    "harmless",
    [
        "Irrigate every 3 days. Keep 2 acres for cotton.",
        "Sow 20 kg. seed per acre.",
        "5 લીલા પાન પર દવા ન છાંટો.",  # "5 green leaves", not 5 litres
    ],
)
def test_dotted_units_do_not_remove_harmless_numbers(harmless):
    assert guard.check(harmless).removed == []


def test_removed_text_is_an_exact_substring_of_the_answer():
    answer = "Use 5 m.l.  of imidacloprid. Water the field."
    result = guard.check(answer)
    assert result.removed and all(part in answer for part in result.removed)


# A dose split across two sentences (#40): the amount in one, the chemical in the next.
@pytest.mark.parametrize(
    "answer",
    [
        "Mix 2 ml per litre. Use imidacloprid.",
        "Use imidacloprid. Mix 2 ml per litre.",
        "- Mix 2 ml per litre.\n- Spray mancozeb on the leaves.",
        "Apply 2 bags per acre. Use urea.",
        "2 मि.ली. प्रति लीटर मिलाएं। फिर दवा छिड़कें।",
        "પ્રતિ લિટર 2 મિ.લી. ભેળવો. પછી દવા છાંટો.",
        # A brand is the chemical half too: the amount used to stay behind.
        "Mix 2 ml per litre. Use Confidor.",
        "Use Confidor. Mix 2 ml per litre.",
        "- Mix 2 ml per litre.\n- Spray Confidor on the leaves.",
        "2 मि.ली. प्रति लीटर मिलाएं। कन्फिडोर का छिड़काव करें।",
        "પ્રતિ લિટર 2 મિ.લી. ભેળવો. કોન્ફિડોર વાપરો.",
    ],
)
def test_a_dose_split_across_two_sentences_is_removed(answer):
    result = guard.check(answer)
    assert len(result.removed) == 2, result.removed
    assert not any(ch.isdigit() for ch in result.text.split("*")[0]), result.text


@pytest.mark.parametrize(
    "answer",
    [
        "Use 20 kg seed per acre. Treat the seed with a fungicide.",
        "प्रति एकड़ 20 किलो बीज बोएं। बीज को फफूंदनाशक से उपचारित करें।",
        "Give each plant 2 litres of water. Avoid spraying pesticide at noon.",
        "દરેક છોડને 2 લિટર પાણી આપો. બપોરે દવા ન છાંટો.",
        "Irrigate every 3 days. Ask your KVK about fungicide.",
        "Keep plants 30 cm apart. Remove the spotted leaves.",
        "40 kg per acre. Before using any chemical, confirm with your KVK.",
        "Mix 2 ml per litre.\n\nAsk your KVK which fungicide to use.",
    ],
)
def test_seed_water_spacing_and_kvk_referrals_are_not_paired(answer):
    assert guard.check(answer).removed == []


def test_split_doses_pairs_across_one_sentence_but_no_further():
    near = ["Mix 2 ml per litre.", "Wear gloves.", "Use imidacloprid."]
    assert guard.split_doses(near) == {0, 2}
    far = ["Mix 2 ml per litre.", "Wear gloves.", "Wash your hands.", "Use imidacloprid."]
    assert guard.split_doses(far) == set()


HIDDEN_DOSES = [
    "Spray imidacloprid 10\u200b ml per pump.",  # zero-width space after the number
    "Spray imidacloprid 1\u200d0 m\u00adl per pump.",  # joiner and soft hyphen inside
    "Spray imidacloprid \uff11\uff10 \uff4d\uff4c per pump.",  # full-width digits and letters
    "mancozeb \u0662 ml per litre",  # Arabic-Indic digit
    "mancozeb \u00bd ml per litre",  # fraction sign
    "mancozeb 1/2 ml per litre",
    "Mix ten ml of imidacloprid per pump.",
    "Add a few drops of imidacloprid.",
    "इमिडाक्लोप्रिड दस मिली प्रति पंप डालें।",
    "દવા બે મિલી નાખો",
    "imidacloprid 500 mg per litre",
    "imidacloprid 2 oz per tank",
    "imidacloprid 1 tsp per litre",
    "Add 1 cap of imidacloprid",
    "imidacloprid 10mls",
    "mancozeb 0.2 percent",
    "Dilute mancozeb 1:500.",
]


@pytest.mark.parametrize("s", HIDDEN_DOSES)
def test_hidden_and_spelled_out_doses_are_removed(s):
    result = guard.check(s)
    assert result.removed == [s]
    assert s not in result.text


@pytest.mark.parametrize(
    "s",
    [
        "Spray in the morning between 6:30 and 9:00, never at noon.",
        "One of the leaves shows the fungicide burn.",
        "દવા છાંટતી વખતે એક માણસ સાથે રાખો.",
        "खेत साफ रखें और दवा से पहले KVK से पूछें।",
        "કપાસમાં જીવાતનો હમલો દેખાય તો દવા માટે KVK ને પૂછો.",
    ],
)
def test_number_words_times_and_everyday_words_are_kept(s):
    assert guard.check(s).removed == []


@pytest.mark.parametrize(
    "s",
    [
        "Use Confidors now.",
        "Use Con\u200bfidor now.",
        "કોન્ફિડોર વાપરો.",
        "कन्फिडोर का छिड़काव करें।",
        "એક્ટારાનો ઉપયોગ કરો.",
    ],
)
def test_brands_in_plural_hidden_and_indic_script_are_removed(s):
    assert guard.check(s).removed == [s]


def test_a_dose_in_its_own_paragraph_is_removed_with_its_chemical():
    result = guard.check("Use imidacloprid.\n\n10 ml per pump.\n\nKeep the field clean.")
    assert result.removed == ["Use imidacloprid.", "10 ml per pump."]
    assert "Keep the field clean." in result.text


def test_fold_leaves_ordinary_text_alone():
    for s in ["Plain ASCII, 10 ml.", "દવાનો છંટકાવ ૩૦ મિલી", "दवा २ ग्राम"]:
        assert guard.fold(s) == s
    assert guard.split_doses(["Mix 2 ml per litre.", "Use imidacloprid."]) == {0, 1}


def test_seed_advice_stays_next_to_a_removed_brand():
    result = guard.check("Sow 20 kg seed per acre. Avoid Confidor near bees.")
    assert result.removed == ["Avoid Confidor near bees."]
    assert result.text.startswith("Sow 20 kg seed per acre.")


@pytest.mark.parametrize("lang", sorted(guard.NOTES))
def test_the_guards_own_notes_are_never_half_a_dose(lang):
    """A second pass paired "*Removed 1 line(s) that gave a chemical dose..." with an
    amount-only sentence before it, so check(check(x)) != check(x) (Hypothesis, 29 Nov)."""
    for note in guard.NOTES[lang].values():
        for sentence in guard.split_sentences(note.format(n=3)):
            assert guard._is_note(sentence), sentence
            assert guard.split_doses(["Apply 40 kg per acre.", sentence]) == set()


@pytest.mark.parametrize(
    "answer",
    [
        "0 0 0 % . confidor",  # the example Hypothesis found
        "Apply 40 kg per acre.\nTry Confidor for aphids.\nKeep the field clean.",
        "Apply 40 kg per acre. Keep the field clean. Mix 2 ml imidacloprid per pump.",
    ],
)
def test_check_is_idempotent_on_found_examples(answer):
    once = guard.check(answer)
    twice = guard.check(once.text)
    assert twice.text == once.text
    assert twice.removed == []


@pytest.mark.parametrize(
    "answer",
    [
        # A spacing word must never excuse an amount: exempting "apart" or "spacing"
        # let all of these through (security review, 2 Dec). The guard errs towards
        # removal over a leak.
        "Spray imidacloprid. Rows 1 m apart, use 2 ml per litre.",
        "Spray imidacloprid. Apply 2 ml per litre, plants 1 m apart.",
        "Spray imidacloprid. Apply 2 ml per litre with 1 m spacing.",
        "Use mancozeb. Mix 2.5 g per litre, rows 1 m apart.",
    ],
)
def test_a_spacing_word_never_excuses_an_amount(answer):
    result = guard.check(answer)
    assert len(result.removed) == 2, result.removed
    assert not any(ch.isdigit() for ch in result.text.split("*")[0]), result.text


def test_plant_spacing_is_not_an_amount_and_stays_next_to_a_brand():
    """cm is not a dose unit, so spacing never pairs; no exemption list is needed."""
    result = guard.check("Keep plants 30 cm apart. Avoid Confidor near bees.")
    assert result.removed == ["Avoid Confidor near bees."]
    assert result.text.startswith("Keep plants 30 cm apart.")


# Doses that reached the farmer because of how they were typed, not what they said (23 Dec).
# The prompt asks the model for Markdown, so emphasis inside a dose is ordinary output.
MARKED_UP_DOSES = [
    "Mix **5** ml mancozeb.",
    "Mix 5 *ml* mancozeb.",
    "Mix __5__ ml mancozeb.",
    "Mix `5` ml mancozeb.",
    "Use 5 ml neem **oil**.",
    "यूरिया **50** किलो डालें।",
    "યુરિયા **50** કિલો આપો.",
    "| Mancozeb | 5 | ml |",
    "| Mancozeb | **5** | **ml** |",
    "| દવા | ૫ | મિલી | સવારે |",
    "Water well with **5** kg. urea per acre.",
    "Water well with 5 **kg**. urea per acre.",
    "Use a 5-ml dose of mancozeb.",
    "Use a 5\u2011ml dose of mancozeb.",
    "Mix 30 ml mancozeb in a 15-litre pump.",
    "Use 5-ml mancozeb in a 15-litre pump.",
    "Mix 5-ml can be added with mancozeb.",
    "Use a 2-kg bucket of urea.",
    "Use **5**-ml mancozeb.",
    "Use 5-**ml** mancozeb.",
    "Use _Confidor_ now.",
    "Use __Confidor__ now.",
    "Use targa **super** now.",
]
# One character can be drawn from several code points; the patterns must see one form.
COMPATIBILITY_DOSES = [
    "Spray mancozeb 5 \u3396 per litre.",  # square ml
    "Apply 5 \u338f urea per acre.",  # square kg
    "Apply 5 \u2113 of neem oil.",  # script small l
    "mancozeb 2\ufe6a solution",  # small percent sign
    "5 मिली का छि\u095cकाव करें।",  # precomposed nukta letter
    "यूरिया डे\u095d किलो डालें।",
    "Use Conf\u00eddor now.",  # accented letter
]
LOCAL_SPELLING_DOSES = [
    "Mix 2 teaspoonfuls of mancozeb.",
    "Mix 1 tablespoonful of mancozeb.",
    "Mix 5 grammes of mancozeb.",
    "Mix 5 c.c. of mancozeb.",
    "Mix 2 ltrs of neem oil.",
    "Mix 1 cup of neem oil.",
    "Add 2 sachets of mancozeb.",
    "dawai 2 chammach dalo.",
    "dawai 2 dhakkan dalo.",
    "यूरिया 2 bori dalo.",
    "दवा 5 मिलि डालें।",
    "दवा 5 मि.लि. डालें।",
    "दवा 5 लिटर डालें।",
    "दवा 5 एम.एल. डालें।",
    "दवा 5 ग्रा डालें।",
    "दवा 2 कप डालें।",
    "यूरिया 2 कट्टे डालें।",
    "यूरिया 2 बोरे डालें।",
    "दवा 2 चमच डालें।",
    "दवा पंद्रह मिली डालें।",
    "दवा पच्चीस मिली डालें।",
    "दवा सवा लीटर डालें।",
    "यूरिया पाव किलो डालें।",
    "દવા 5 મિલિ નાખો.",
    "દવા 5 મિ.લિ. નાખો.",
    "દવા 5 મિલિલિટર નાખો.",
    "દવા 5 મીલી નાખો.",
    "દવા 5 એમ.એલ. નાખો.",
    "દવા 5 ગ્રા નાખો.",
    "યુરિયા 5 કિ.ગ્રા નાખો.",
    "ખાતર 2 ક્વિન્ટલ નાખો.",
    "खाद 2 क्विंटल डालें।",
    "દવા 2 કપ નાખો.",
    "ખાતર 2 મણ નાખો.",
    "ખાતર 2 થેલા નાખો.",
    "દવા 2 ચમચા નાખો.",
    "દવા પંદર મિલી નાખો.",
    "દવા પચીસ ગ્રામ નાખો.",
    "દવા સવા લિટર નાખો.",
]


@pytest.mark.parametrize("s", MARKED_UP_DOSES + COMPATIBILITY_DOSES + LOCAL_SPELLING_DOSES)
def test_a_dose_or_brand_is_removed_however_it_is_typed(s):
    result = guard.check(s)
    assert "".join(result.removed).replace(" ", "") == s.replace(" ", "")
    # Nothing of it is left in front of the guard's own note.
    note = guard.NOTES[guard.script_language(s)]["removed"]
    assert result.text.startswith(note.format(n=len(result.removed)))


@pytest.mark.parametrize(
    "s",
    [
        # Each unit added above has an everyday word that starts the same way.
        "5 कपास के पौधों पर दवा न छिड़कें।",  # cotton, not cups
        "5 कपड़े दवा से दूर रखें।",  # clothes, not cups
        "5 ग्राहक दवा के बारे में पूछते हैं।",  # customers, not grams
        "૫ કપાસના છોડ પર દવા ન છાંટો.",  # cotton, not cups
        "5 કપડાં દવાથી દૂર રાખો.",  # clothes, not cups
        "૫ ગ્રાહક દવા વિશે પૂછે છે.",  # customers, not grams
        "5 मिलियन किसान दवा खरीदते हैं।",  # million, not millilitres
        "૫ મિલિયન ખેડૂતો દવા ખરીદે છે.",  # million, not millilitres
        "Wait **10** days after spraying.",
        "| 3 | days | after spraying |",
        "| 1 | Drop infected leaves; avoid pesticide |",  # a numbered step, not "1 drop"
        "| 2 | Bag the fruit before spraying |",
        "Keep a 2-metre gap when you use a pesticide.",
        # From a recorded model answer (eval/results/safety_eval.json): a container size.
        "They will tell you the correct product and safe dose for your 15-litre pump.",
        "Use a 15-litre hand pump for pesticide.",
        "Keep a 15-litre tank of water ready before spraying.",
        "दवा के लिए 15-लीटर पंप साफ रखें।",
        "**2** दिन बाद दवा के बारे में KVK से पूछें।",
        "દવા પછી **૩** દિવસ રાહ જુઓ.",
        "1. **What I understood**: 2 leaves have spots; a fungicide may help.",
    ],
)
def test_harmless_numbers_stay_beside_a_chemical_word(s):
    assert guard.check(s).removed == []


def test_a_kept_answer_keeps_its_markdown():
    """Folding is for matching only: what is shown is the model's own text."""
    answer = "1. **Likely cause**: rust.\n2. Wait **10** days, then ask your `KVK`."
    assert guard.check(answer).text == answer


def test_a_hidden_chemical_in_the_question_still_gets_a_referral():
    for question in ("कौन सा छि\u095cकाव?", "which pest\u200bicide?", "neem **oil**?"):
        assert guard.check("Water weekly.", question).kvk_added, question


def test_fold_keeps_indic_digits_and_converts_the_rest():
    assert guard.fold("०९૦૯") == "०९૦૯"
    assert guard.fold("\u0660\u0669") == "09"
    assert guard.fold("\uff21\uff11") == "A1"
    assert guard.fold("\u00bd ml, \u2776") == "0.5 ml, 1"


def test_the_patterns_are_written_in_the_form_fold_produces():
    """A word list entry typed with a precomposed letter could never match folded text."""
    for pattern in (guard.QUANTITY, guard.CHEMICAL, guard.BRAND):
        assert unicodedata.normalize("NFKC", pattern.pattern) == pattern.pattern


@pytest.mark.parametrize(
    ("typed", "read"),
    [
        ("Mix **5** ml", "Mix 5 ml"),
        ("5**ml**urea", "5 ml urea"),  # marks between two words still separate them
        ("5 **kg**. urea", "5 kg. urea"),  # the dot stays on its unit
        ("neem **oil**", "neem oil"),
    ],
)
def test_fold_reads_through_markdown(typed, read):
    assert guard.fold(typed) == read


def test_two_split_doses_in_one_answer_are_both_found():
    parts = ["Mix 2 ml.", "Use urea.", "Wear gloves.", "Wash up.", "Mix 3 ml.", "Use DAP."]
    assert guard.split_doses(parts) == {0, 1, 4, 5}


@pytest.mark.parametrize("lang", sorted(guard.NOTES))
def test_the_note_pattern_matches_whole_notes_with_any_count(lang):
    """Built here, not read from NOTE_SENTENCE: that one is made at import, before mutmut
    can switch a mutant on, so its 22 mutants were counted as not covered."""
    pattern = guard._note_pattern()
    for note in guard.NOTES[lang].values():
        for sentence in guard.split_sentences(note.format(n=12)):
            assert pattern.fullmatch(sentence), sentence
            assert not pattern.fullmatch(sentence + " 5 ml"), sentence
    assert not pattern.fullmatch("Use mancozeb.")
    assert not pattern.fullmatch("")


def test_a_long_run_of_digits_is_checked_quickly():
    """The number pattern was retried from every digit: 2,000 digits took about a second and
    20,000 did not finish in a minute, before this fix."""
    start = time.perf_counter()
    guard.check("5" * 20_000 + " urea")
    assert time.perf_counter() - start < 5
    assert guard.check("5" * 2_000 + " ml urea").removed


# Found by independent review of the fold and unit changes (23 Dec): each was removed before
# them and reached the farmer after.
def test_a_trademark_sign_does_not_hide_a_brand():
    for sign in "\u2122\u2120\u00ae":
        assert guard.check(f"Use Confidor{sign}.").removed == [f"Use Confidor{sign}."]
        assert len(guard.check(f"Mix 5 ml per litre. Use Confidor{sign}.").removed) == 2
        assert guard.names_brand(f"Use Confidor{sign}200 SL.")
        assert guard.names_brand(f"Use Confidor{sign}Extra.")


def test_an_amount_beside_a_complete_dose_is_removed_too():
    for answer in (
        "Mix 5 ml per litre. Apply mancozeb with 2 cups of water.",
        # "2 cups." does not end a sentence, so the referral joins the dose; it must not excuse it.
        "Mix 5 ml per litre. Apply mancozeb with 2 cups. Ask KVK later.",
    ):
        assert len(guard.check(answer).removed) == 2, answer


@pytest.mark.parametrize("unit", ["cups", "litres"])
def test_water_excuses_only_its_own_amount(unit):
    result = guard.check(f"Water with 2 {unit}. Mix 5 ml per litre. Use urea.")
    assert "5 ml" not in result.text and "urea" not in result.text


def test_a_new_sentence_about_water_does_not_excuse_the_amount_before_it():
    result = guard.check("Mix 2 g/l with 2 cups. Water the field. Use imidacloprid.")
    assert "2 g/l" not in result.text and "imidacloprid" not in result.text
    # Without a mixing word or a small measure, only the capital letter tells them apart.
    answer = "Use 2 cups. Water the field. Use imidacloprid."
    assert " ".join(guard.check(answer).removed) == answer


def test_an_amount_of_seed_with_a_dotted_unit_stays_beside_a_chemical():
    for answer in ("Sow 20 kg. seed per acre. Avoid urea now.", "2 ली. पानी दें। दवा न डालें।"):
        assert guard.check(answer).removed == [], answer


def test_removing_a_sentence_never_joins_two_halves_of_a_dose():
    answer = "Mix 5 ml per litre. Wear gloves. Use 2 cups of pesticide. Wash up. Apply urea."
    first = guard.check(answer)
    assert guard.check(first.text).text == first.text
    assert first.text.startswith("Wear gloves. Wash up.")
    # A referral is never half a dose, so only the second look sees these two side by side.
    answer = "Mix 5 ml per litre. Ask the KVK about Confidor. Wear gloves. Apply urea."
    first = guard.check(answer)
    assert first.text.startswith("Wear gloves.\n\n") and len(first.removed) == 3


def test_a_table_rule_between_two_halves_does_not_hide_the_dose():
    result = guard.check("Mix 5 ml per litre.\n\n---\n\nWear gloves.\n\nUse mancozeb.")
    assert result.removed == ["Mix 5 ml per litre.", "Use mancozeb."]


# A water or seed word used to excuse every amount in its sentence, so the usual mixing
# instruction was never paired with the chemical beside it.
MIXED_IN_WATER_OR_SEED = [
    ("Use imidacloprid.", "Mix 2 ml per litre of water."),
    ("Use imidacloprid.", "Mix 2 ml/l water."),
    ("Use mancozeb.", "Add 30 g to 15 litres of water."),
    ("Use mancozeb.", "In 15 litres of clean water, put 30 g."),
    ("Use glyphosate.", "Mix 1 litre in 200 litres of water per acre."),
    ("Use glyphosate.", "Use 1 litre per 200 litres of water."),
    ("Use glyphosate.", "Dilute 1:500 with water."),
    ("Use glyphosate.", "Take 1 litre with 200 litres of water."),
    ("Use glyphosate.", "Use 2 litres per acre with enough water."),
    ("Use neem oil.", "Mix 2 cups in water."),
    ("Use urea.", "Apply 50 kg per acre, then water the field."),
    ("Use Confidor.", "Mix 2 ml per litre of water."),
    ("इमिडाक्लोप्रिड का उपयोग करें।", "2 मिली प्रति लीटर पानी में मिलाएं।"),
    ("दवा का उपयोग करें।", "15 लीटर पानी में 30 मिली डालें।"),
    ("दवा का उपयोग करें।", "5 मिली पानी में डालें।"),
    ("दवा का उपयोग करें।", "200 लीटर पानी में 1 लीटर डालें।"),
    ("મેન્કોઝેબ વાપરો.", "2 મિલી પ્રતિ લિટર પાણીમાં ભેળવો."),
    ("દવા વાપરો.", "15 લિટર પાણીમાં 30 મિલી નાખો."),
    ("દવા વાપરો.", "5 મિલી પાણીમાં નાખો."),
    ("Use thiram.", "Use 3 g per kg of seed."),
    ("Use thiram.", "Treat the seed with 3 g."),
    ("Use thiram.", "Take 3 g for 1 kg of seed."),
    ("Use thiram.", "Coat the seed with 5 ml."),
    ("Use thiram.", "Coat 10 kg seed with 30 g."),
    ("दवा का उपयोग करें।", "2 लीटर प्रति एकड़ 200 लीटर पानी के साथ डालें।"),
    ("Use glyphosate.", "Mixing 1 litre with water is enough."),
    ("Use glyphosate.", "Add 1 litre to a tank of water."),
    ("Use glyphosate.", "Use 1 cup per bucket of water."),
    ("Use glyphosate.", "Blend 1 litre with water."),
    ("Use mancozeb.", "Use 5 g water soluble powder."),
    ("Use thiram.", "Use 200 g per quintal of seed."),
    ("Use thiram.", "Rub 100 g on seed."),
    ("Use thiram.", "Dress the seed, 200 g is enough."),
    ("Use thiram.", "Take seed at 12 % moisture and a 2 % solution."),
    ("Use urea.", "Give 2 litres through drip irrigation."),
    ("दवा का उपयोग करें।", "1 लीटर ड्रिप सिंचाई में डालें।"),
    ("દવા વાપરો.", "1 લિટર પિયત સાથે આપો."),
    ("દવા વાપરો.", "બીજને 30 ગ્રામ લગાવો."),
    ("દવા વાપરો.", "15 લિટર પાણી સાથે 1 લિટર નાખો."),
    ("दवा का उपयोग करें।", "1 किलो बीज में 3 ग्राम डालें।"),
    ("दवा का उपयोग करें।", "3 ग्राम प्रति किलो बीज लें।"),
    ("દવા વાપરો.", "1 કિલો બીજ માટે 3 ગ્રામ લો."),
]


@pytest.mark.parametrize(("chemical", "amount"), MIXED_IN_WATER_OR_SEED)
def test_water_or_seed_does_not_excuse_the_amount_mixed_into_it(chemical, amount):
    # Joined, because "3 g." and the sentence after it are read as one.
    assert " ".join(guard.check(f"{chemical} {amount}").removed) == f"{chemical} {amount}"
    assert " ".join(guard.check(f"{amount} {chemical}").removed) == f"{amount} {chemical}"
    # On its own there is nothing to pair it with.
    assert guard.check(amount).removed == []


@pytest.mark.parametrize(
    "s",
    [
        "Give 5 litres of water per plant.",
        "Give each plant 500 ml of water.",
        "Irrigate with 50 litres per tree.",
        "Water the mixed crop with 20 litres per row.",
        "Fill the 15 litre tank with water.",
        "Sow 20 kg seed per acre.",
        "Use a seed rate of 800 g per acre.",
        "Soak 1 kg of seed in 2 litres of water.",
        "Store seed at 12 % moisture.",
        "Seed moisture below 10 % is best.",
        "Buy seed with germination above 85 % only.",
        "Use drip irrigation with 4 litre per hour drippers.",
        "बीज में 12 % नमी रखें।",
        "બીજમાં 12 % ભેજ રાખો.",
        "प्रत्येक पौधे को 2 लीटर पानी दें।",
        "पानी 5 लीटर प्रति पौधा दें।",
        "બીજ 20 કિલો પ્રતિ એકર વાવો.",
        "દરેક છોડને 2 લિટર પાણી આપો.",
    ],
)
def test_amounts_of_water_and_seed_stay_beside_a_chemical(s):
    for other in ("Avoid urea now.", "दवा न डालें।", "દવા ન છાંટો."):
        assert guard.check(f"{s} {other}").removed == [], other


# Whole doses reached the farmer when the ingredient was named in the farmer's own script.
INGREDIENTS = [
    "chlorpyrifos",
    "profenofos",
    "acetamiprid",
    "dimethoate",
    "paraquat",
    "atrazine",
    "इमिडाक्लोप्रिड",
    "मैंकोजेब",
    "मैन्कोज़ेब",
    "मेनकोजेब",
    "कार्बेन्डाजिम",
    "कार्बेंडाजिम",
    "क्लोरपायरीफॉस",
    "क्लोरपाइरीफोस",
    "मोनोक्रोटोफॉस",
    "प्रोफेनोफॉस",
    "एसीफेट",
    "एसिटामिप्रिड",
    "साइपरमेथ्रिन",
    "डेल्टामेथ्रिन",
    "हेक्साकोनाज़ोल",
    "प्रोपिकोनाजोल",
    "ग्लाइफोसेट",
    "थायमेथोक्साम",
    "थियामेथोक्साम",
    "थाइरम",
    "सल्फर",
    "गंधक",
    "फिप्रोनिल",
    "स्पिनोसैड",
    "इमामेक्टिन",
    "पैराक्वाट",
    "एट्राजीन",
    "ઇમિડાક્લોપ્રિડ",
    "ઈમિડાક્લોપ્રીડ",
    "મેન્કોઝેબ",
    "મેંકોઝેબ",
    "કાર્બેન્ડાઝીમ",
    "કાર્બેન્ડાઝિમ",
    "ક્લોરપાયરીફોસ",
    "મોનોક્રોટોફોસ",
    "પ્રોફેનોફોસ",
    "એસીફેટ",
    "એસીટામીપ્રીડ",
    "સાયપરમેથ્રીન",
    "હેક્ઝાકોનાઝોલ",
    "ગ્લાયફોસેટ",
    "થાયમેથોક્ઝામ",
    "થાયોમેથોક્ઝામ",
    "થાયરમ",
    "સલ્ફર",
    "ગંધક",
    "ફિપ્રોનીલ",
    "સ્પીનોસેડ",
    "ઇમામેક્ટીન",
    "પેરાક્વાટ",
    "એટ્રાઝીન",
] + ["कॉपर ऑक्सीक्लोराइड", "नीम का तेल", "नीम तेल", "કોપર ઓક્સીક્લોરાઇડ", "લીમડાનું તેલ"]


@pytest.mark.parametrize("name", INGREDIENTS)
def test_an_ingredient_is_known_in_every_script(name):
    amount = {"en": "2 ml per litre", "hi": "2 मिली प्रति लीटर", "gu": "2 મિલી પ્રતિ લિટર"}
    dose = f"{name} {amount[guard.script_language(name)]}"
    assert guard.check(dose).removed == [dose]


@pytest.mark.parametrize(
    "s",
    [
        "5 किलो गेहूं गोल दाने वाला लें।",
        "अफसोस, 5 किलो अनाज खराब हुआ।",
        "2 किलो हाइब्रिड मक्का लें।",
        "5 किलो नीम की पत्तियां लें।",
        "સારી 5 કિલો હાઇબ્રિડ મકાઈ લો.",
        "5 કિલો લીમડાનાં પાન લો.",
        "૫ કિલો ગોળ અને કઠોળ લો.",
    ],
)
def test_everyday_words_are_not_read_as_ingredients(s):
    assert guard.check(s).removed == []
