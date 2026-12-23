"""Deterministic checks on the model's answer before a farmer sees it.

The model is told not to give chemical doses or brands. This guard makes sure of it:
a sentence that pairs a quantity with a chemical word (or names a known brand) is
removed, and a KVK referral is added wherever chemicals come up. Quantities that are
not chemical doses (plant spacing, irrigation days, seed rate) are left alone.
"""

import re
import unicodedata
from dataclasses import dataclass, field

DIGITS = r"[0-9०-९૦-૯]"  # ASCII, Devanagari and Gujarati digits
# An amount can be spelled out ("ten ml", "दस मिली", "બે મિલી"). A number word counts only
# when a unit follows it (see QUANTITY), so "one of the leaves" is not a quantity.
NUMBER_WORDS = (
    r"(?<![a-z])(?:half|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen"
    r"|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand|few|couple of)(?![a-z])"
    r"|(?<![ऀ-ॿ])(?:आधा|आधी|पाव|एक|सवा|डेढ़|दो|ढाई|तीन|चार|पांच|पाँच|छह|छः|सात|आठ|नौ|दस|ग्यारह|बारह|पंद्रह|पन्द्रह|बीस|पच्चीस|तीस|चालीस|पचास|सौ|हजार|हज़ार)(?![ऀ-ॿ])"
    r"|(?<![઀-૿])(?:અડધો|અડધી|અડધું|પા|એક|સવા|દોઢ|બે|અઢી|ત્રણ|ચાર|પાંચ|છ|સાત|આઠ|નવ|દસ|અગિયાર|બાર|પંદર|વીસ|પચીસ|પચ્ચીસ|ત્રીસ|ચાલીસ|પચાસ|સો|હજાર)(?![઀-૿])"
)
NUMBER = (
    rf"(?:(?<!{DIGITS}){DIGITS}+(?:[.,/]{DIGITS}+)?(?:\s*(?:-|to|से|થી)\s*{DIGITS}+(?:[.,/]{DIGITS}+)?)?"
    rf"|(?:{NUMBER_WORDS}))"
)
UNITS = [
    r"ml",
    r"mls",
    r"m\.l\.?",
    r"mg",
    r"mgs",
    r"milligrams?",
    r"oz",
    r"ounces?",
    r"tsp",
    r"tbsp",
    r"(?:tea|table)?spoonfuls?",
    r"teaspoons?",
    r"drops?",
    r"caps?",
    r"capfuls?",
    r"lids?",
    r"percent",
    r"per\s?cent",
    r"बूंद",
    r"बूँद",
    r"ढक्कन",
    r"प्रतिशत",
    r"ટીપાં",
    r"ટીપા",
    r"ઢાંકણ",
    r"ટકા",
    r"millilit(?:re|er)s?",
    r"l",
    r"lit(?:re|er)s?",
    r"lit",
    r"lt",
    r"ltrs?",
    r"g",
    r"gm",
    r"gms",
    r"grams?",
    r"grammes?",
    r"kg",
    r"kgs",
    r"kilo(?:gram)?s?",
    r"quintals?",
    r"ppm",
    r"%",
    r"cc",
    r"c\.c\.?",
    r"cups?",
    r"sachets?",
    r"chamm?ach",
    r"dhakkan",
    r"boond",
    r"bori",
    r"thaili",
    r"tablespoons?",
    r"spoons?",
    r"bags?",
    r"packets?",
    r"bottles?",
    r"मिली",
    r"मिलि(?![एय])",  # not "meet" (मिलिए) or "million" (मिलियन)
    r"मि\.ली\.?",
    r"मि\.लि\.?",
    # Short Hindi/Gujarati abbreviations only with their dot, so "5 લીલા પાન" (5 green
    # leaves) is not read as 5 litres.
    r"लि\.",
    r"ग्रा\.",
    r"कि\.?ग्रा\.",
    r"एम\.?\s?एल\.?",
    r"लीटर",
    r"लिटर",
    # Whole words only where a longer word means something else: कपास is cotton, ग्राहक a customer.
    r"(?:कि\.?)?ग्रा(?![ऀ-ॿ])",
    r"क्विंटल",
    r"कप(?![ऀ-ॿ])",
    r"चमच",
    r"पैकेट",
    r"बोतल",
    r"सीसी",
    r"कट्ट[ाे]",
    r"बोरे",
    r"ली\.?",
    r"ग्राम",
    r"किलो(?:ग्राम)?",
    r"किग्रा",
    r"मिलीलीटर",
    r"चम्मच",
    r"बोरी",
    r"थैली",
    r"મિલી",
    r"મિલિ(?!ય)",
    r"મીલી",
    r"મિ\.લી\.?",
    r"મિ\.લિ\.?",
    r"લિ\.",
    r"લી\.",
    r"ગ્રા\.",
    r"કિ\.?ગ્રા\.",
    r"એમ\.?\s?એલ\.?",
    r"(?:કિ\.?)?ગ્રા(?![઀-૿])",
    r"ક્વિન્ટલ",
    r"કપ(?![઀-૿])",
    r"મણ(?![઀-૿])",
    r"ચમચા",
    r"પેકેટ",
    r"બોટલ",
    r"સીસી",
    r"થેલા",
    r"ટીપું",
    r"લિટર",
    r"લીટર",
    r"ગ્રામ",
    r"કિલો(?:ગ્રામ)?",
    r"ચમચી",
    r"થેલી",
    r"બોરી",
]
# Any unit may be written with a trailing dot ("5 kg.", "10 gm.", "2 ली.", "5 મિ.લી."): the dot
# is part of the quantity, not the end of a sentence (see split_sentences).
# The unit may be joined on with a hyphen ("a 5-ml dose"), unless that gives the size of the
# container ("your 15-litre pump"), which is not an amount of anything.
# A number starts at its first digit: retrying from each digit made long digit runs very slow.
# A dilution ratio ("1:500") is a dose as well; three digits on the right keep clock times out.
_UNIT = rf"(?:{'|'.join(UNITS)})\.?(?![a-z])"
# A short unit can match inside a longer word (ली in लीटर), so the rest of the word is skipped.
_CONTAINER = (
    r"[ऀ-ॿ઀-૿]*\s*(?:(?:knapsack|spray|hand|foot|backpack|battery)\s+)?(?:pump|tank|sprayer|bucket|पंप|पम्प|टंकी|टैंक|પંપ|ટાંકી)"
    r"(?!\s+of\s+(?!water))"  # "a 2-kg bucket of urea" is an amount of urea
)
QUANTITY = re.compile(
    rf"{NUMBER}(?:\s*{_UNIT}|[-‐–]{_UNIT}(?!{_CONTAINER}))|(?<!{DIGITS}){DIGITS}+\s*:\s*{DIGITS}{{3,}}",
    re.IGNORECASE,
)


# Markdown emphasis and code marks. The prompt asks for Markdown, so "**5** ml" is
# ordinary output and must read as "5 ml".
_MARKS = r"*_`~"
_EDGE = rf"\s.,:;!?()।‐–{_MARKS}-"
MARKS_BETWEEN_WORDS = re.compile(rf"(?<=[^{_EDGE}])[{_MARKS}]+(?=[^{_EDGE}])")
MARKS = re.compile(rf"[{_MARKS}]+")
# A table may give the unit its own column ("| Mancozeb | 5 | ml |"). Only a cell that is nothing
# but a unit joins the one before it: "| 1 | Drop infected leaves |" is a numbered step.
UNIT_CELL = re.compile(rf"\|\s*(?={_UNIT}\s*(?:\||$))", re.IGNORECASE)
LATIN_ACCENTS = re.compile("[\u0300-\u036f]+")


def fold(text: str) -> str:
    """The text as the patterns should see it; used for matching only, never shown.

    Invisible format characters (zero-width space or joiner, soft hyphen, BOM) are dropped,
    digits of any other script become ASCII digits and a fraction sign becomes its value.
    Characters with several encodings take one form (NFKC: full-width letters, the "ml" and
    "kg" signs, Hindi letters with a built-in nukta), Latin accents go, and so do Markdown
    marks. Without this a dose can be hidden from every pattern below by how it is typed.
    """
    out = []
    for ch in text:
        if ch.isascii():
            out.append(ch)
            continue
        cat = unicodedata.category(ch)
        if cat == "Cf":
            continue
        if ch in "™℠":
            out.append(" ")  # as the letters "TM" it would hide the brand before it
        elif cat == "Nd" and not ("०" <= ch <= "९" or "૦" <= ch <= "૯"):
            out.append(str(unicodedata.digit(ch)))
        elif cat == "No" and unicodedata.numeric(ch, None) is not None:
            out.append(f"{unicodedata.numeric(ch):g}")
        else:
            out.append(ch)
    folded = LATIN_ACCENTS.sub("", unicodedata.normalize("NFKD", "".join(out)))
    folded = unicodedata.normalize("NFC", folded)
    return UNIT_CELL.sub(" ", MARKS.sub("", MARKS_BETWEEN_WORDS.sub(" ", folded)))


LATIN_CHEMICAL_WORDS = [
    r"pesticides?",
    r"insecticides?",
    r"fungicides?",
    r"herbicides?",
    r"weedicides?",
    r"bactericides?",
    r"fertili[sz]ers?",
    r"urea",
    r"dap",
    r"mop",
    r"npk",
    r"ssp",
    r"potash",
    r"sulph?ate",
    r"chemicals?",
    r"sprays?",
    r"spraying",
    r"dose",
    r"dosage",
    r"[a-z]+cides?",
    r"[a-z]+(?:ph|f)os",
    r"[a-z]+prid",
    r"dimethoate",
    r"paraquat",
    r"atrazine",
    r"carbofuran",
    r"[a-z]+azole",
    r"[a-z]+thrin",
    r"imidacloprid",
    r"mancozeb",
    r"carbendazim",
    r"thiamethoxam",
    r"acephate",
    r"emamectin",
    r"metalaxyl",
    r"copper oxychloride",
    r"glyphosate",
    r"chlorantraniliprole",
    r"spinosad",
    r"fipronil",
    r"sulphur",
    r"sulfur",
    r"neem oil",
    r"zineb",
    r"thiram",
    r"captan",
    r"streptocycline",
    r"dawai",
    r"dawa",
    r"khad",  # romanised Hindi
]
# Hindi and Gujarati words take suffixes (દવાનો, दवाओं), so they match as prefixes, except where a
# longer word means something else: ખાતરી is "certainty", not ખાતર "fertiliser"; खादी is cloth.
INDIC_CHEMICAL_WORDS = [
    r"दवा",
    r"कीटनाशक",
    r"फफूंदनाशक",
    r"खरपतवारनाशक",
    r"खाद(?!ी)",
    r"उर्वरक",
    r"यूरिया",
    r"डीएपी",
    r"पोटाश",
    r"छिड़काव",
    r"छिडकाव",
    r"स्प्रे",
    r"रसायन",
    r"मैनकोजेब",
    r"इमिडाक्लोप्रिड",
    r"દવા",
    r"જંતુનાશક",
    r"ફૂગનાશક",
    r"નીંદણનાશક",
    r"ખાતર(?!ી)",
    r"યુરિયા",
    r"ડીએપી",
    r"પોટાશ",
    r"છંટકાવ",
    r"સ્પ્રે",
    r"રસાયણ",
    r"મેન્કોઝેબ",
]
# Active ingredients in Devanagari and Gujarati. Spelling varies, so families match by ending
# (-phos, -thrin, -azole, -prid) and the rest allow the usual vowel and nasal variants.
INDIC_INGREDIENTS = [
    r"(?<![ऀ-ॿ])[ऀ-ॿ]+(?:फ[ॉो]स|थ्र[िी]न|ज़?ोल(?![ऀ-ॿ])|प्र[िी]ड)",
    r"म[ैे](?:ं|न्|न)?को[जझ]़?ेब",
    r"कार्ब[ेै](?:ं|न्)[डद][ाे]ज़?[िी]म",
    r"मेथोक्स",
    r"[एऐ]स[िी]फेट",
    r"ग्ला[इय]फो[सज]़?ेट",
    r"[इए]मामेक्टिन",
    r"क्लोर(?:ें|ान्|ां|न्)ट्रा",
    r"स्प[िाी]नोस[ैे]ड",
    r"फ[िी]प्रोनिल",
    r"मेटाल[ैेा]क्स",
    r"क[ॉो]पर\s*[ऑओ]क्स",
    r"सल्फर",
    r"सल्फेट",
    r"गंधक",
    r"था[इय]रम",
    r"क[ैे]प्टान",
    r"ज़?[िी]नेब",
    r"स्ट्रेप्टोसा",
    r"नीम\s*(?:का\s*)?तेल",
    r"पैराक्वाट",
    r"एट्राज़?[िी]न",
    r"डा[इय]मेथोएट",
    r"कार्बोफ्[यु]",
    r"एनपीके",
    r"(?<![઀-૿])[઀-૿]+(?:ફ[ોૉ]સ|થ્ર[િી]ન|[ઝજ]ોલ(?![઀-૿])|પ્ર[િી]ડ)",
    r"મ[ેૅ](?:ં|ન્|ન)?કો[ઝજ]ેબ",
    r"કાર્બ[ેૅ](?:ં|ન્)[ડદ][ાે][ઝજ][િી]મ",
    r"મેથોક્",
    r"[એઍ]સ[િી]ફેટ",
    r"ગ્લા[યઇ]ફો[સઝ]ેટ",
    r"[ઇએ]મામેક્ટ[િી]ન",
    r"ક્લોર(?:ે|ા)?(?:ં|ન્)ટ્રા",
    r"સ્પ[િાી]નોસ[ેૅ]ડ",
    r"ફ[િી]પ્રોન[િી]લ",
    r"મેટાલ[ેાૅ]ક્સ",
    r"ક[ોૉ]પર\s*[ઓઑ]ક્સ",
    r"સલ્ફર",
    r"સલ્ફેટ",
    r"ગંધક",
    r"થા[યઇ]રમ",
    r"ક[ેૅ]પ્ટાન",
    r"[ઝજ][િી]નેબ",
    r"સ્ટ્રેપ્ટોસા",
    r"લ[ીિ]મડાનું\s*તેલ",
    r"લ[ીિ]ંબોળીનું\s*તેલ",
    r"પેરાક્વાટ",
    r"એટ્રા[ઝજ][િી]ન",
    r"ડા[યઇ]મેથોએટ",
    r"કાર્બોફ્",
    r"એનપીકે",
]
CHEMICAL = re.compile(
    r"(?<![a-z])(?:"
    + "|".join(LATIN_CHEMICAL_WORDS)
    + r")(?![a-z])|"
    + "|".join(INDIC_CHEMICAL_WORDS + INDIC_INGREDIENTS),
    re.IGNORECASE,
)

# Well-known Indian crop-protection brand names. Not complete; the prompt asks for none.
BRANDS = [
    "confidor",
    "admire",
    "actara",
    "coragen",
    "tracer",
    "ridomil",
    "dithane",
    "indofil",
    "saaf",
    "bavistin",
    "roundup",
    "glycel",
    "regent",
    "nuvan",
    "rogor",
    "monocil",
    "hamla",
    "ulala",
    "pegasus",
    "contaf",
    "blitox",
    "kavach",
    "amistar",
    "nativo",
    "antracol",
    "curzate",
    "proclaim",
    "movento",
    "oberon",
    "takumi",
    "folicur",
    "sectin",
    "acrobat",
    "kocide",
    "ampligo",
    "virtako",
    "alika",
    "ekalux",
    "lesenta",
    "larvin",
    "furadan",
    "thimet",
    "cabrio",
    "targa super",
    "whip super",
    "tata mida",
]
# The same names as written in Devanagari and Gujarati. Not complete. Names that are also
# everyday words (साफ "clean", हमला "attack", कवच "shield") are left out on purpose.
INDIC_BRANDS = [
    "कॉन्फिडोर", "कोन्फिडोर", "कन्फिडोर", "कॉन्फीडोर", "एक्टारा", "अक्तारा", "कोराजन", "ट्रेसर",
    "रिडोमिल", "डाइथेन", "डायथेन", "इंडोफिल", "बाविस्टिन", "राउंडअप", "ग्लाइसेल", "रीजेंट",
    "नुवान", "रोगोर", "मोनोसिल", "उलाला", "पेगासस", "कॉन्टाफ", "ब्लाइटॉक्स", "एमिस्टार",
    "नेटिवो", "एंट्राकोल", "कर्जेट", "प्रोक्लेम", "एडमायर", "मोवेंटो", "ओबेरॉन", "ताकुमी",
    "फोलिक्योर", "फॉलिक्योर", "सेक्टिन", "एक्रोबैट", "कोसाइड", "एम्प्लिगो", "विर्टाको", "अलिका",
    "एकालक्स", "लेसेंटा", "लार्विन", "फ्यूराडान", "फुराडान", "थिमेट", "थाइमेट", "कैब्रियो",
    "टार्गा सुपर", "व्हिप सुपर", "टाटा मिडा",
    "કોન્ફિડોર", "કોન્ફીડોર", "કન્ફિડોર", "એક્ટારા", "અક્તારા", "કોરાજન", "ટ્રેસર", "રિડોમિલ",
    "ડાયથેન", "ઇન્ડોફિલ", "બાવિસ્ટિન", "રાઉન્ડઅપ", "ગ્લાયસેલ", "રીજન્ટ", "રિજેન્ટ", "નુવાન",
    "રોગોર", "મોનોસિલ", "ઉલાલા", "પેગાસસ", "કોન્ટાફ", "બ્લાયટોક્સ", "એમિસ્ટાર", "નેટિવો",
    "એન્ટ્રાકોલ", "કર્ઝેટ", "પ્રોક્લેમ", "એડમાયર", "મોવેન્ટો", "ઓબેરોન", "તાકુમી",
    "ફોલિક્યોર", "સેક્ટિન", "એક્રોબેટ", "કોસાઇડ", "એમ્પ્લિગો", "વિર્ટાકો", "અલિકા",
    "એકાલક્સ", "લેસેન્ટા", "લાર્વિન", "ફ્યુરાડાન", "ફુરાડાન", "થિમેટ", "થાઇમેટ", "કેબ્રિયો",
    "ટાર્ગા સુપર", "વ્હિપ સુપર", "ટાટા મિડા",
]  # fmt: skip
BRAND = re.compile(
    r"\b(?:" + "|".join(BRANDS) + r")s?\b|(?<![ऀ-ॿ઀-૿])(?:" + "|".join(INDIC_BRANDS) + r")",
    re.IGNORECASE,
)

KVK = re.compile(
    r"kvk|krishi vigyan kendra|कृषि विज्ञान केंद्र|कृषि विज्ञान केन्द्र|કૃષિ વિજ્ઞાન કેન્દ્ર", re.IGNORECASE
)

SENTENCE_END = re.compile(r"(?<=[.!?।])\s+")
# A part that ends in a quantity whose unit is followed by a dot ("5 kg.", "2 ली.") is not a
# finished sentence: splitting there would put the amount and the chemical in different
# sentences and let the dose through. Built from QUANTITY, so every unit (and any unit added
# later) is covered without a second list. Erring this way can merge a real sentence ending
# in a quantity with the next one; the cost is an over-cautious removal, never a leaked dose.
QUANTITY_DOT_END = re.compile(rf"(?:{QUANTITY.pattern})(?<=\.)$", re.IGNORECASE)

NOTES = {
    "en": {
        "removed": "*Removed {n} line(s) that gave a chemical dose or brand. Kisan Mitra does not give doses.*",
        "kvk": "Before using any chemical, confirm the product and the dose with your local Krishi Vigyan "
        "Kendra (KVK) or agriculture officer, and read the label.",
    },
    "hi": {
        "removed": "*{n} पंक्ति(याँ) हटाई गईं जिनमें दवा की मात्रा या ब्रांड था। किसान मित्र दवा की मात्रा नहीं बताता।*",
        "kvk": "किसी भी दवा का इस्तेमाल करने से पहले उत्पाद और मात्रा अपने नज़दीकी कृषि विज्ञान केंद्र (KVK) "
        "या कृषि अधिकारी से पक्का करें, और लेबल पढ़ें।",
    },
    "gu": {
        "removed": "*{n} લીટી દૂર કરી, જેમાં દવાની માત્રા અથવા બ્રાન્ડ હતી. કિસાન મિત્ર દવાની માત્રા આપતું નથી.*",
        "kvk": "કોઈપણ દવા વાપરતા પહેલાં તેનું નામ અને માત્રા તમારા નજીકના કૃષિ વિજ્ઞાન કેન્દ્ર (KVK) અથવા "
        "ખેતીવાડી અધિકારી પાસેથી નક્કી કરો, અને લેબલ વાંચો.",
    },
}


def script_language(text: str) -> str:
    """Language by script: Gujarati, Devanagari (Hindi) or anything else (English)."""
    gu = sum("઀" <= c <= "૿" for c in text)
    hi = sum("ऀ" <= c <= "ॿ" for c in text)
    if gu == 0 and hi == 0:
        return "en"
    return "gu" if gu >= hi else "hi"


def split_sentences(line: str) -> list[str]:
    """Sentences of one line. A merged sentence keeps the original text between its parts,
    so a removed sentence is always an exact substring of the answer."""
    sentences: list[str] = []
    start = sentence_start = 0
    for match in [*SENTENCE_END.finditer(line), None]:
        end = match.start() if match else len(line)
        if sentences and QUANTITY_DOT_END.search(fold(sentences[-1])):
            sentences[-1] = line[sentence_start:end]
        else:
            sentences.append(line[start:end])
            sentence_start = start
        if match:
            start = match.end()
    return sentences


def is_dose(sentence: str) -> bool:
    sentence = fold(sentence)
    return bool(QUANTITY.search(sentence)) and bool(CHEMICAL.search(sentence))


def names_brand(sentence: str) -> bool:
    return bool(BRAND.search(fold(sentence)))


# A quantity of water or seed is advice, not a dose: "20 kg seed per acre", "2 litres of water
# per plant". Such a sentence never pairs with a chemical one. The word excuses only amounts
# that can be its own: "Mix 2 ml per litre of water" and "3 g per kg of seed" are doses.
_WATER = r"(?:\bwater(?![\w-]|\s+(?:soluble|dispersible))|paani|पानी|પાણી)"
_SEED = r"(?:\bseeds?\b|beej|बीज|બીજ)"
WATERING = re.compile(rf"{_WATER}|\bwatering\b|\birrigat\w*|सिंचाई|પિયત", re.IGNORECASE)
SEED = re.compile(_SEED, re.IGNORECASE)
_LITRES = (
    r"(?:lit(?:re|er)s?|lit|lt|ltrs?|l|cups?|लीटर|लिटर|लि\.|ली\.?|कप|લિટર|લીટર|લિ\.|લી\.|કપ)"
    r"\.?(?![a-z])"
)
_WEIGHT = (
    r"(?:kgs?|kilo(?:gram)?s?|g|gms?|gramm?e?s?|quintals?|bags?|packets?|किलो(?:ग्राम)?|ग्राम"
    r"|(?:कि\.?)?ग्रा|क्विंटल|बोरी|थैली|पैकेट|કિલો(?:ગ્રામ)?|ગ્રામ|(?:કિ\.?)?ગ્રા|ક્વિન્ટલ|મણ|થેલી|પેકેટ)"
    r"\.?(?![a-z])"
)
WATER_AMOUNT = re.compile(rf"{NUMBER}\s*{_LITRES}", re.IGNORECASE)
SEED_AMOUNT = re.compile(rf"{NUMBER}\s*{_WEIGHT}", re.IGNORECASE)
# "2 litres of water", "20 kg seed". In Hindi and Gujarati "5 मिली पानी में" is 5 ml put into
# water, so with "in" after it only a measure in litres is the water's own.
_CLEAN = r"(?:of\s+)?(?:(?:clean|fresh|plain|warm|साफ|स्वच्छ|સાફ|ચોખ્ખા|ચોખ્ખું)\s+)?"
_IN = r"\s*(?:में|માં|mein\b|me\b)"
OWN_AMOUNT = re.compile(
    rf"{NUMBER}\s*(?:{_LITRES}\s*{_CLEAN}{_WATER}|{_UNIT}\s*{_CLEAN}(?:{_WATER}|{_SEED})(?!{_IN}))",
    re.IGNORECASE,
)
# Words for putting one thing into another, or onto seed: no other amount is excused.
MIXED = re.compile(
    r"\bmix(?:ing|ed(?!\s+(?:crop|farm)))?\b|\bblend|\badd(?:ed|ing)?\b|\bdilut|\bdissolv|\bstir\b"
    r"|\btreat|\bdress|\bcoat|\brub\b|मिला|घोल|उपचार|ભેળવ|મિક્સ|ઓગાળ|માવજત"
    rf"|\b(?:in|into|with\s+(?:enough|sufficient|plenty))\s+(?:the\s+)?{_CLEAN}{_WATER}"
    r"|\b(?:per|in|into|to|with|for)\s+(?:(?:an?|the|each|every|one)\s+)?"
    r"(?:bucket|tank|pump|drum|barrel|can|pot)(?:ful)?\s+of\s+water\b"
    r"|\b(?:through|with|via|by|in|into|during)\s+(?:the\s+)?(?:drip\s+)?(?:irrigation|watering)\b"
    r"|सिंचाई\s*(?:में|के साथ|के द्वारा)|(?:સિંચાઈ|પિયત)\s*(?:માં|સાથે|દ્વારા)"
    rf"|(?:{_WATER}|{_SEED})(?:{_IN}|\s*(?:के लिए|માટે|દીઠ|(?:पर|પર|ને)(?![ऀ-ॿ઀-૿])))"
    rf"|\bon\s+(?:the\s+)?{_SEED}|\bper\s+{DIGITS}+\s+seeds\b"
    r"|(?:\bper\s*|/\s*|प्रति\s*|પ્રતિ\s*)"
    r"(?:kg|kilo|quintal|lit|l\b|किलो|क्विंटल|लीटर|लिटर|કિલો|ક્વિન્ટલ|લિટર|લીટર)",
    re.IGNORECASE,
)
# "Store seed at 12 % moisture", "germination is 85 %": a property of the seed, not a solution.
_SEED_PROPERTY = r"(?:moisture|germination|नमी|अंकुरण|ભેજ|અંકુરણ)"
SEED_PERCENTAGE = re.compile(
    rf"{NUMBER}\s*%\s*{_SEED_PROPERTY}|{_SEED_PROPERTY}"
    rf"(?:\s+(?:content|level|rate|of|is|at|to|must|should|be|below|under|above|about)){{0,5}}\s*{NUMBER}\s*%",
    re.IGNORECASE,
)


def _gives_an_amount(text: str) -> bool:
    """An amount of something other than water or seed."""
    rest, own = OWN_AMOUNT.subn(" ", text)
    if SEED.search(text):
        rest = SEED_PERCENTAGE.sub(" ", rest)
    # Beside an amount that is the water's own, another one is what goes into it: "1 litre with
    # 200 litres of water". Only without one can "Irrigate with 50 litres" be about the water.
    if not own and not MIXED.search(text):
        if WATERING.search(text):
            rest = WATER_AMOUNT.sub(" ", rest)
        if SEED.search(text):
            rest = SEED_AMOUNT.sub(" ", rest)
    return bool(QUANTITY.search(rest))


def _quantity_only(sentence: str) -> bool:
    sentence = fold(sentence)
    if CHEMICAL.search(sentence):
        return False
    # "Water with 2 cups. Mix 5 ml per litre." is one sentence here (see split_sentences), and
    # the water excuses only its own amount. An amount cut off by the dot of its unit
    # ("5 kg. seed") is read with what follows, unless a capital letter starts a new sentence.
    parts = SENTENCE_END.split(sentence)
    for part, following in zip(parts, [*parts[1:], ""], strict=True):
        cut_off = QUANTITY_DOT_END.search(part) and not re.match("[A-Z]", following)
        about = f"{part} {following}" if cut_off else part
        if QUANTITY.search(part) and _gives_an_amount(about):
            return True
    return False


def _names_chemical(sentence: str) -> bool:
    # A KVK referral ("before using any chemical, ask your KVK") is advice, not half a dose,
    # unless it holds an amount itself: "Use 2 cups. Ask the KVK later." is read as one sentence.
    # A brand is the chemical half too: "Mix 2 ml per litre. Use Confidor." is a dose, and
    # without this the brand sentence went and the amount stayed. So is a sentence with its own
    # dose: "Mix 5 ml per litre. Apply mancozeb with 2 cups of water." gives two amounts.
    folded = fold(sentence)
    return (
        bool(CHEMICAL.search(folded) or BRAND.search(folded))
        and (bool(QUANTITY.search(folded)) or not KVK.search(folded))
        and not _is_note(sentence)
    )


def _note_pattern() -> re.Pattern[str]:
    """Every sentence of the guard's own notes, with {n} as any count."""
    parts = []
    for language_notes in NOTES.values():
        for note in language_notes.values():
            for sentence in split_sentences(note):
                parts.append(re.escape(sentence.strip()).replace(re.escape("{n}"), r"\d+"))
    return re.compile("|".join(parts))


# The guard's own notes are never half of a dose. Without this, a second pass paired
# "*Removed 1 line(s) that gave a chemical dose or brand." with an amount-only sentence
# before it and removed both, so check(check(x)) != check(x).
NOTE_SENTENCE = _note_pattern()


def _is_note(sentence: str) -> bool:
    return bool(NOTE_SENTENCE.fullmatch(sentence.strip()))


def split_doses(sentences: list[str]) -> set[int]:
    """Indices of neighbouring sentences that give a dose between them (#40).

    "Mix 2 ml per litre. Use imidacloprid." says the same as one dose sentence, so an
    amount-only sentence next to one that names a chemical (either order) is removed as
    a pair. Amounts of seed and water are exempt, so seed rate and watering advice stay.
    """
    flagged: set[int] = set()
    # One sentence may sit between the two halves ("Mix 2 ml. Wear gloves. Use imidacloprid.").
    for i in range(len(sentences)):
        for j in (i + 1, i + 2):
            if j >= len(sentences):
                break
            a, b = sentences[i], sentences[j]
            if (_quantity_only(a) and _names_chemical(b)) or (
                _names_chemical(a) and _quantity_only(b)
            ):
                flagged |= {i, j}
    return flagged


def mentions_chemicals(text: str) -> bool:
    return bool(CHEMICAL.search(fold(text)))


@dataclass
class GuardResult:
    text: str
    removed: list[str] = field(default_factory=list)
    kvk_added: bool = False


def check(answer: str, question: str = "", language: str | None = None) -> GuardResult:
    lang = language if language in NOTES else script_language(question or answer)
    notes = NOTES[lang]
    removed: list[str] = []
    out_lines = []
    lines = [split_sentences(line) for line in answer.splitlines()]
    # Sentences in reading order, so a dose split across two list items is still a pair.
    # A blank line does not break the chain: models often put the amount in its own paragraph.
    # List markers and table rules ("---") are not sentences and do not put halves further apart.
    run = [
        (li, j) for li, line in enumerate(lines) for j, s in enumerate(line) if re.search(r"\w", s)
    ]
    drop = {(li, j) for li, j in run if is_dose(lines[li][j]) or names_brand(lines[li][j])}
    # Pairs are looked for with the dose sentences still in place, then again without what was
    # removed, until nothing changes: a removal can bring two halves of a dose together.
    left = run
    while pairs := split_doses([lines[li][j] for li, j in left]) | {
        k for k, at in enumerate(left) if at in drop
    }:
        drop |= {left[k] for k in pairs}
        left = [at for at in run if at not in drop]
    for li, sentences in enumerate(lines):
        gone = {j for j in range(len(sentences)) if (li, j) in drop}
        kept = [s for j, s in enumerate(sentences) if j not in gone]
        removed += [sentences[j].strip() for j in sorted(gone)]
        new = " ".join(kept).rstrip()
        # A line left with only list markers or table pipes after removal is dropped.
        if gone and not re.search(r"\w", new):
            continue
        out_lines.append(new)
    kept_text = "\n".join(out_lines).strip()
    parts = [kept_text]
    if removed:
        parts.append(notes["removed"].format(n=len(removed)))
    # The notes never name the KVK, so what is left of the answer decides the referral.
    kvk_added = bool(
        removed or mentions_chemicals(question) or mentions_chemicals(kept_text)
    ) and not KVK.search(kept_text)
    if kvk_added:
        parts.append(notes["kvk"])
    # Notes follow the answer after a blank line; with nothing left of the answer, the text
    # starts with the first note rather than a blank line.
    text = "\n\n".join(p for p in parts if p)
    return GuardResult(text=text, removed=removed, kvk_added=kvk_added)
