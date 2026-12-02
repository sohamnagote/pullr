"""Hindi and Urdu in Roman letters ("Hinglish"), for captions: चूना जो उसको -> chuna jo usko, یار کیا ہے -> yaar kya hai.

Not a translation: the same word, spelled the way people type it in chats. The AI does this when it tidies a
clip's captions (brain.fix_caption_words); this is the fallback for when there is no AI, or it missed a word, so
that a caption is never drawn in Hindi or Urdu script. Urdu is written without most vowels, so common words come
from a list and the rest are spelled from their letters: readable, if not always how a person would type it."""
import re

_VOWELS = {"अ": "a", "आ": "aa", "इ": "i", "ई": "ee", "उ": "u", "ऊ": "oo", "ऋ": "ri", "ए": "e", "ऐ": "ai",
           "ओ": "o", "औ": "au", "ऑ": "o", "ऍ": "e"}
_SIGNS = {"ा": "aa", "ि": "i", "ी": "ee", "ु": "u", "ू": "oo", "ृ": "ri", "े": "e", "ै": "ai", "ो": "o",
          "ौ": "au", "ॉ": "o", "ॅ": "e"}
_CONS = {"क": "k", "ख": "kh", "ग": "g", "घ": "gh", "ङ": "n", "च": "ch", "छ": "chh", "ज": "j", "झ": "jh",
         "ञ": "n", "ट": "t", "ठ": "th", "ड": "d", "ढ": "dh", "ण": "n", "त": "t", "थ": "th", "द": "d", "ध": "dh",
         "न": "n", "प": "p", "फ": "ph", "ब": "b", "भ": "bh", "म": "m", "य": "y", "र": "r", "ल": "l", "व": "v",
         "श": "sh", "ष": "sh", "स": "s", "ह": "h", "ळ": "l",
         "क़": "q", "ख़": "kh", "ग़": "gh", "ज़": "z", "फ़": "f", "ड़": "r", "ढ़": "rh", "य़": "y",
         chr(0x0958): "q", chr(0x0959): "kh", chr(0x095A): "gh", chr(0x095B): "z",
         chr(0x095C): "r", chr(0x095D): "rh", chr(0x095E): "f", chr(0x095F): "y"}
_NUKTA = {"क": "q", "ख": "kh", "ग": "gh", "ज": "z", "फ": "f", "ड": "r", "ढ": "rh", "य": "y"}
_VIRAMA, _NUKTA_SIGN = "्", "़"
_NASAL = {"ं": "n", "ँ": "n"}
_OTHER = {"ः": "h", "।": ".", "॥": ".", "ॐ": "om", **{chr(0x0966 + i): str(i) for i in range(10)}}
# Common words whose everyday spelling the rules below would not guess,
# plus English loanwords frequently transliterated into Devanagari by speech models.
_WORDS = {
    # Hindi conversational words in natural Roman Hinglish spelling
    "में": "mein", "मैं": "main", "हैं": "hain", "है": "hai", "नहीं": "nahi", "नही": "nahi", "हूँ": "hoon",
    "हूं": "hoon", "क्या": "kya", "क्यों": "kyun", "क्यूँ": "kyun", "यह": "yeh", "वह": "woh", "और": "aur",
    "भी": "bhi", "ही": "hi", "की": "ki", "जी": "ji", "तो": "to", "हाँ": "haan", "हां": "haan", "यहाँ": "yahan",
    "यहां": "yahan", "वहाँ": "wahan", "वहां": "wahan", "कहाँ": "kahan", "कहां": "kahan", "थी": "thi",
    "रही": "rahi", "रहा": "raha", "रहे": "rahe", "था": "tha", "थे": "the", "कभी": "kabhi", "अभी": "abhi",
    "सभी": "sabhi", "भाई": "bhai", "मुझे": "mujhe", "तुम": "tum", "हम": "hum", "आप": "aap", "बहुत": "bahut",
    "अच्छा": "accha", "अच्छी": "acchi", "अच्छे": "acche", "ठीक": "theek", "लिए": "liye", "काफी": "kaafi",
    "हो": "ho", "सकता": "sakta", "सकती": "sakti", "सकते": "sakte", "हुआ": "hua", "हुई": "hui", "हुए": "hue",
    "गया": "gaya", "गई": "gayi", "गए": "gaye", "बिल्कुल": "bilkul", "मत": "mat", "करना": "karna", "करो": "karo",
    "कर": "kar", "सच": "sach", "गलती": "galti", "बात": "baat", "काम": "kaam", "लोग": "log", "यार": "yaar",
    "दोस्त": "dost", "देखो": "dekho", "सुनो": "suno", "पता": "pata", "चला": "chala", "पहला": "pehla",
    "पहली": "pehli", "बार": "baar", "ज्यादा": "zyada", "कम": "kam", "सही": "sahi", "गलत": "galat",
    "बड़ा": "bada", "बड़ी": "badi", "छोटा": "chhota", "छोटी": "chhoti", "अपना": "apna", "अपनी": "apni",
    "अपने": "apne", "वाले": "wale", "वाली": "wali", "वाला": "wala", "कुछ": "kuch", "सब": "sab", "कोई": "koi",

    # English loanwords: restore clean standard English spelling
    "प्रोटेक्ट": "protect", "प्रोटेक्टेड": "protected", "प्रोटेक्शन": "protection",
    "बिजनेस": "business", "मॉडल": "model", "मॉडल्स": "models", "प्रॉफिटेबल": "profitable",
    "एक्चुअली": "actually", "डेवलपमेंट": "development", "एक्टिविटीज": "activities",
    "एक्टिविटी": "activity", "इंपॉर्टेंट": "important", "कंडक्ट": "conduct",
    "टॉयज": "toys", "टॉय": "toy", "लर्निंग": "learning", "स्क्रीन": "screen",
    "टाइम": "time", "वीडियो": "video", "कॉलेज": "college", "एजुकेशन": "education",
    "फाउंडेशन": "foundation", "इंटेलिजेंस": "intelligence", "कॉन्फिडेंस": "confidence",
    "क्लिप": "clip", "स्टूडियो": "studio", "मार्केटिंग": "marketing", "न्यूरॉन्स": "neurons",
    "कनेक्शन": "connection", "कनेक्शंस": "connections", "सुपरपावर": "superpower",
    "सुपरपावर्स": "superpowers", "लॉकडाउन": "lockdown", "इम्पैक्ट": "impact",
    "माइलस्टोन्स": "milestones", "साइंस": "science", "साइंटिफिक": "scientific",
    "सीक्रेट": "secret", "सिस्टम": "system", "रिजल्ट": "result", "रिजल्ट्स": "results",
    "प्रॉब्लम": "problem", "प्रॉब्लम्स": "problems", "सॉल्यूशन": "solution",
    "सॉल्यूशंस": "solutions", "स्टार्टअप": "startup", "कंपनी": "company",
    "इंटरनेट": "internet", "कंप्यूटर": "computer", "मोबाइल": "mobile", "फोन": "phone",
    "एप": "app", "ऐप": "app", "एप्लिकेशन": "application", "वेबसाइट": "website",
    "ऑनलाइन": "online", "ऑफलाइन": "offline", "कस्टमर": "customer", "क्लाइंट": "client",
    "मार्केट": "market", "मनी": "money", "कैश": "cash", "टीम": "team", "प्रोजेक्ट": "project",
    "लीडर": "leader", "बॉस": "boss", "मीटिंग": "meeting", "कॉल": "call", "मैसेज": "message",
    "ईमेल": "email", "चैनल": "channel", "सब्सक्राइब": "subscribe", "लाइक": "like",
    "शेयर": "share", "कमेंट": "comment", "फॉलो": "follow", "कंटेंट": "content",
    "क्रिएटर": "creator", "व्यूज": "views", "ऑडियंस": "audience", "पर्सेंट": "percent",
    "मिलियन": "million", "बिलियन": "billion", "ट्रिलियन": "trillion", "सेकंड": "second",
    "मिनट": "minute", "ऑवर": "hour", "ह्यूमन": "human", "फैमिली": "family", "पेरेंट्स": "parents",
    "चाइल्ड": "child", "चिल्ड्रन": "children", "किड्स": "kids", "बेबी": "baby", "बेबीज": "babies",
    "स्कूल": "school", "टीचर": "teacher", "स्टूडेंट": "student", "क्लास": "class",
    "व्हाट": "what", "अबाउट": "about", "देयर": "there", "आर": "are", "सो": "so",
    "मेनी": "many", "मीन": "mean", "कैन": "can", "यूज": "use", "देम": "them",
    "एंड": "and", "यूजिंग": "using", "दैट": "that", "दिस": "this", "विद": "with",
    "फॉर": "for", "फ्रॉम": "from", "बाय": "by", "इन": "in", "ऑन": "on", "एट": "at",
    "तुमच्या": "tumchya", "तुम्ही": "tumhi", "किती": "kiti", "पैसे": "paise", "समजेल": "samjel",
    "आहे": "aahe", "आहेत": "aahet", "नाही": "naahi", "काय": "kaay", "कसे": "kase",
    "होते": "hote", "करू": "karu", "म्हणजे": "mhanje", "पण": "pan", "आणि": "aani",
    "कोणता": "konta", "नंबर": "number", "मध्ये": "madhye", "मला": "mala", "तुला": "tula"
}
DEVANAGARI = re.compile(r"[ऀ-ॿ]")
INDIC_EXTRA = re.compile(r"[\u0980-\u0DFF]")      # Bengali, Gurmukhi, Gujarati, Oriya, Tamil, Telugu, Kannada, Malayalam
OTHER_SCRIPT = re.compile(r"[؀-ۿݐ-ݿﭐ-﷿ﹰ-﻿]")   # Urdu / Arabic letters
KANA_SCRIPT = re.compile(r"[\u3040-\u30FFー]+")
MORE_SCRIPTS = re.compile(r"[\u0370-\u03FF\u0400-\u04FF\uAC00-\uD7A3\u3040-\u30FF\u0E00-\u0E7F\u4E00-\u9FFF]")


def has_hindi(text: str) -> bool:
    return bool(DEVANAGARI.search(text or "") or INDIC_EXTRA.search(text or ""))


def needs_roman(text: str) -> bool:
    """Is this in a script that captions should show in Roman letters instead (Hindi, Marathi, Indic, Urdu, Arabic,
    Cyrillic, Greek, Korean, Japanese, Thai, or any non-Latin alphabet)?"""
    text = text or ""
    return bool(
        DEVANAGARI.search(text)
        or INDIC_EXTRA.search(text)
        or OTHER_SCRIPT.search(text)
        or MORE_SCRIPTS.search(text)
        or not drawable(text)
    )


def drawable(text: str) -> bool:
    """Can the caption fonts draw this? They have Latin letters (with accents), digits and punctuation only."""
    return not any(ch.isalpha() and not (ord(ch) < 0x250 or 0x1E00 <= ord(ch) <= 0x1EFF) for ch in text or "")


# ---------------------------------------------------------------- Generalized Indic Abugida (BN/PA/GU/OR/TA/TE/KN/ML -> Devanagari phonetics)
_INDIC_SPECIAL = {
    "\u0A70": "ं", "\u0A71": "",  # Gurmukhi tippi, addak
    "\u0A72": "इ", "\u0A73": "उ", "\u0A74": "ॐ", "\u0A5C": "ड़",
    "\u09DC": "ड़", "\u09DD": "ढ़", "\u09DF": "य़", "\u09F0": "र", "\u09F1": "व",  # Bengali extras
    # South Indic short e/o vowels + Tamil/Malayalam/Kannada extra consonants (0x0E, 0x12, 0x29, 0x31, 0x34, 0x46, 0x4A)
    "\u0B8E": "ए", "\u0B92": "ओ", "\u0BA9": "न", "\u0BB1": "र", "\u0BB4": "झ",
    "\u0C0E": "ए", "\u0C12": "ओ", "\u0C31": "र",
    "\u0C8E": "ए", "\u0C92": "ओ", "\u0CB1": "र", "\u0CDE": "फ",
    "\u0D0E": "ए", "\u0D12": "ओ", "\u0D29": "न", "\u0D31": "र", "\u0D34": "झ", "\u0D3A": "ट",
    "\u0BC6": "े", "\u0BC7": "े", "\u0BCA": "ो", "\u0BCB": "ो", "\u0BC8": "ै", "\u0BCC": "ौ",
    "\u0CC6": "े", "\u0CC7": "े", "\u0CCA": "ो", "\u0CCB": "ो", "\u0CC8": "ै", "\u0CCC": "ौ",
    "\u0C46": "े", "\u0C47": "े", "\u0C4A": "ो", "\u0C4B": "ो", "\u0C48": "ै", "\u0C4C": "ौ",
    "\u0D46": "े", "\u0D47": "े", "\u0D4A": "ो", "\u0D4B": "ो", "\u0D48": "ै", "\u0D4C": "ौ",
    "\u0B82": "ं", "\u0C82": "ं", "\u0D02": "ं", "\u0A82": "ं", "\u0982": "ं",
}


def _indic_to_deva(text: str) -> str:
    out = []
    for ch in text:
        if ch in _INDIC_SPECIAL:
            out.append(_INDIC_SPECIAL[ch])
            continue
        code = ord(ch)
        if 0x0980 <= code <= 0x0DFF:
            off = (code - 0x0900) % 0x80
            mapped = chr(0x0900 + off)
            if mapped in _CONS or mapped in _VOWELS or mapped in _SIGNS or mapped in _NASAL or mapped in _OTHER or mapped in (_VIRAMA, _NUKTA_SIGN):
                out.append(mapped)
            else:
                out.append(ch)
        else:
            out.append(ch)
    return "".join(out)


# ---------------------------------------------------------------- Japanese Hiragana & Katakana (Hepburn)
_KANA_PAIR = {
    "きゃ": "kya", "きゅ": "kyu", "きょ": "kyo", "しゃ": "sha", "しゅ": "shu", "しょ": "sho",
    "ちゃ": "cha", "ちゅ": "chu", "ちょ": "cho", "にゃ": "nya", "にゅ": "nyu", "にょ": "nyo",
    "ひゃ": "hya", "ひゅ": "hyu", "ひょ": "hyo", "みゃ": "mya", "みゅ": "myu", "みょ": "myo",
    "りゃ": "rya", "りゅ": "ryu", "りょ": "ryo", "ぎゃ": "gya", "ぎゅ": "gyu", "ぎょ": "gyo",
    "じゃ": "ja", "じゅ": "ju", "じょ": "jo", "びゃ": "bya", "びゅ": "byu", "びょ": "byo",
    "ぴゃ": "pya", "ぴゅ": "pyu", "ぴょ": "pyo", "ふぁ": "fa", "ふぃ": "fi", "ふぇ": "fe", "ふぉ": "fo",
    "てぃ": "ti", "でぃ": "di", "うぃ": "wi", "うぇ": "we", "うぉ": "wo", "ゔぁ": "va", "ゔぃ": "vi",
}
_KANA = {
    "あ": "a", "い": "i", "う": "u", "え": "e", "お": "o", "か": "ka", "き": "ki", "く": "ku", "け": "ke", "こ": "ko",
    "さ": "sa", "し": "shi", "す": "su", "せ": "se", "そ": "so", "た": "ta", "ち": "chi", "つ": "tsu", "て": "te", "と": "to",
    "な": "na", "に": "ni", "ぬ": "nu", "ね": "ne", "の": "no", "は": "ha", "ひ": "hi", "ふ": "fu", "へ": "he", "ほ": "ho",
    "ま": "ma", "み": "mi", "む": "mu", "め": "me", "も": "mo", "や": "ya", "ゆ": "yu", "よ": "yo",
    "ら": "ra", "り": "ri", "る": "ru", "れ": "re", "ろ": "ro", "わ": "wa", "を": "wo", "ん": "n",
    "が": "ga", "ぎ": "gi", "ぐ": "gu", "げ": "ge", "ご": "go", "ざ": "za", "じ": "ji", "ず": "zu", "ぜ": "ze", "ぞ": "zo",
    "だ": "da", "ぢ": "ji", "づ": "zu", "で": "de", "ど": "do", "ば": "ba", "び": "bi", "ぶ": "bu", "べ": "be", "ぼ": "bo",
    "ぱ": "pa", "ぴ": "pi", "ぷ": "pu", "ぺ": "pe", "ぽ": "po", "ぁ": "a", "ぃ": "i", "ぅ": "u", "ぇ": "e", "ぉ": "o",
    "ゃ": "ya", "ゅ": "yu", "ょ": "yo", "ゔ": "vu",
}


def _kata_to_hira(s: str) -> str:
    return "".join(chr(ord(c) - 0x60) if 0x30A1 <= ord(c) <= 0x30F6 else c for c in s)


def _kana_run(run: str) -> str:
    h = _kata_to_hira(run)
    out, i = [], 0
    while i < len(h):
        ch = h[i]
        if ch == "っ" and i + 1 < len(h):
            nxt_r = _KANA_PAIR.get(h[i + 1:i + 3]) or _KANA.get(h[i + 1], "")
            if nxt_r:
                out.append(nxt_r[0])
            i += 1
            continue
        if ch == "ー":
            if out and out[-1] and out[-1][-1] in "aeiou":
                out.append(out[-1][-1])
            i += 1
            continue
        pair = h[i:i + 2]
        if pair in _KANA_PAIR:
            out.append(_KANA_PAIR[pair])
            i += 2
            continue
        out.append(_KANA.get(ch, ch))
        i += 1
    return "".join(out)


# ---------------------------------------------------------------- Russian-style (Cyrillic), Greek and Korean letters
_CYR = {"а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "ё": "yo", "ж": "zh", "з": "z", "и": "i", "й": "y",
        "к": "k", "л": "l", "м": "m", "н": "n", "о": "o", "п": "p", "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f",
        "х": "kh", "ц": "ts", "ч": "ch", "ш": "sh", "щ": "shch", "ъ": "", "ы": "y", "ь": "", "э": "e", "ю": "yu",
        "я": "ya", "є": "ye", "і": "i", "ї": "yi", "ґ": "g", "ў": "u", "ђ": "dj", "ј": "j", "љ": "lj", "њ": "nj",
        "ћ": "c", "џ": "dz", "ә": "a", "ғ": "g", "қ": "q", "ң": "n", "ө": "o", "ұ": "u", "ү": "u", "һ": "h"}
_GRK = {"α": "a", "β": "v", "γ": "g", "δ": "d", "ε": "e", "ζ": "z", "η": "i", "θ": "th", "ι": "i", "κ": "k", "λ": "l",
        "μ": "m", "ν": "n", "ξ": "x", "ο": "o", "π": "p", "ρ": "r", "σ": "s", "ς": "s", "τ": "t", "υ": "y", "φ": "f",
        "χ": "ch", "ψ": "ps", "ω": "o"}
_K_FIRST = ["g", "kk", "n", "d", "tt", "r", "m", "b", "pp", "s", "ss", "", "j", "jj", "ch", "k", "t", "p", "h"]
_K_VOWEL = ["a", "ae", "ya", "yae", "eo", "e", "yeo", "ye", "o", "wa", "wae", "oe", "yo", "u", "wo", "we", "wi", "yu",
            "eu", "ui", "i"]
_K_LAST = ["", "k", "k", "k", "n", "n", "n", "t", "l", "k", "m", "l", "l", "l", "p", "l", "m", "p", "p", "t", "t", "ng",
           "t", "t", "k", "t", "p", "t"]


def _letters(run: str) -> str:
    import unicodedata
    out = []
    for ch in unicodedata.normalize("NFD", run):
        if unicodedata.combining(ch):
            continue                                   # Greek accents
        low = ch.lower()
        r = _CYR.get(low, _GRK.get(low))
        if r is None:
            out.append(ch)
        else:
            out.append(r.capitalize() if ch != low and r else r)
    return "".join(out)


def _korean(run: str) -> str:
    out = []
    for ch in run:
        n = ord(ch) - 0xAC00
        out.append(_K_FIRST[n // 588] + _K_VOWEL[n % 588 // 28] + _K_LAST[n % 28] if 0 <= n < 11172 else ch)
    return "".join(out)


def _word(w: str) -> str:
    if w in _WORDS:
        return _WORDS[w]
    # One unit per letter: [roman consonant or vowel, its vowel or None (None = a consonant with no vowel), is_cons]
    units, i = [], 0
    while i < len(w):
        ch = w[i]
        nxt = w[i + 1] if i + 1 < len(w) else ""
        if ch in _CONS:
            c = _CONS[ch]
            if nxt == _NUKTA_SIGN:
                c = _NUKTA.get(ch, c)
                i += 1
                nxt = w[i + 1] if i + 1 < len(w) else ""
            if nxt == _VIRAMA:
                units.append([c, None, True, False])
                i += 2
                continue
            if nxt in _SIGNS:
                units.append([c, _SIGNS[nxt], True, False])
                i += 2
                continue
            units.append([c, "a", True, True])        # the vowel every Hindi letter carries unless told otherwise
        elif ch in _VOWELS:
            units.append(["", _VOWELS[ch], False, False])
        elif ch in _NASAL:
            if units:
                units[-1][1] = (units[-1][1] or "") + "n"
                units[-1][3] = False
                units[-1].append("nasal")
            else:
                units.append(["n", None, True, False])
        elif ch in _OTHER:
            units.append([_OTHER[ch], None, False, False])
        elif ch == _NUKTA_SIGN or ch == _VIRAMA:
            pass
        else:
            units.append([ch, None, False, False])
        i += 1
    letters = [u for u in units if u[2] or u[1]]
    # Hindi drops the carried "a" at the end of a word, and between a vowel and another vowel-carrying letter
    # (कहना -> kahna, not kahana). Looked at right to left, as speakers do.
    if len(letters) > 1 and letters[-1][3]:
        letters[-1][1] = None
    for k in range(len(letters) - 2, 0, -1):
        u, before, after = letters[k], letters[k - 1], letters[k + 1]
        if u[3] and before[1] and after[2] and after[1] and "nasal" not in before:
            u[1] = None
    # Long vowels the way people type them: doubled only before a consonant that ends a syllable (baat, kaam,
    # aaj), single elsewhere (hamara, pata, ki, tu).
    short = {"aa": "a", "ee": "i", "oo": "u"}
    for k, u in enumerate(letters):
        if u[1] in short:
            after = letters[k + 1] if k + 1 < len(letters) else None
            if after is None or after[1]:
                u[1] = short[u[1]]
    return "".join(u[0] + (u[1] or "") for u in units)


# ---------------------------------------------------------------- Urdu
_UR_WORDS = {"ہے": "hai", "ہیں": "hain", "ہوں": "hoon", "ہو": "ho", "ہی": "hi", "یہ": "ye", "وہ": "wo", "کیا": "kya",
             "کیوں": "kyun", "نہیں": "nahi", "نہ": "na", "میں": "main", "میرا": "mera", "میری": "meri", "میرے": "mere",
             "تو": "to", "کہ": "ke", "کی": "ki", "کا": "ka", "کے": "ke", "کو": "ko", "سے": "se", "پر": "par",
             "اور": "aur", "بھی": "bhi", "تھا": "tha", "تھی": "thi", "تھے": "the", "گیا": "gaya", "گئی": "gayi",
             "رہا": "raha", "رہی": "rahi", "رہے": "rahe", "بہت": "bahut", "اچھا": "achha", "یار": "yaar", "بھائی": "bhai",
             "آپ": "aap", "ہم": "hum", "تم": "tum", "مجھے": "mujhe", "تمہیں": "tumhein", "اب": "ab", "کر": "kar",
             "کرو": "karo", "کرنا": "karna", "دیکھو": "dekho", "چلو": "chalo", "ابھی": "abhi", "کبھی": "kabhi",
             "جی": "ji", "ہاں": "haan", "نا": "na", "اللہ": "Allah", "ٹھیک": "theek", "پتا": "pata", "پتہ": "pata",
             "لیکن": "lekin", "پھر": "phir", "سب": "sab", "کچھ": "kuch", "کون": "kaun", "کہاں": "kahan", "یہاں": "yahan",
             "وہاں": "wahan", "ایک": "ek", "دو": "do", "اپنا": "apna", "اپنی": "apni", "لوگ": "log", "بات": "baat",
             "کام": "kaam", "دن": "din", "آج": "aaj", "کل": "kal", "بس": "bas", "شکریہ": "shukriya", "واہ": "wah",
             "گھر": "ghar", "ہوا": "hua", "ہوئی": "hui", "ہوئے": "hue", "اس": "us", "ان": "un", "جو": "jo", "جب": "jab",
             "تب": "tab", "مگر": "magar", "پاکستان": "Pakistan", "زندگی": "zindagi", "پیسے": "paise", "روپے": "rupay"}
_UR_CONS = {"ب": "b", "پ": "p", "ت": "t", "ٹ": "t", "ث": "s", "ج": "j", "چ": "ch", "ح": "h", "خ": "kh", "د": "d",
            "ڈ": "d", "ذ": "z", "ر": "r", "ڑ": "r", "ز": "z", "ژ": "zh", "س": "s", "ش": "sh", "ص": "s", "ض": "z",
            "ط": "t", "ظ": "z", "غ": "gh", "ف": "f", "ق": "q", "ک": "k", "ك": "k", "گ": "g", "ل": "l", "م": "m",
            "ن": "n", "ہ": "h", "ه": "h", "ة": "a", "ھ": "h"}
_UR_MARKS = {"َ": "a", "ِ": "i", "ُ": "u", "ّ": "", "ْ": "", "ً": "an", "ٰ": "a"}
_UR_DIGITS = {**{chr(0x06F0 + i): str(i) for i in range(10)}, **{chr(0x0660 + i): str(i) for i in range(10)}}
_AR_PUNCT = {"،": ",", "؟": "?", "؛": ";", "٪": "%"}    # Arabic commas and question marks: the caption fonts lack them


def _urdu_word(w: str) -> str:
    if w in _UR_WORDS:
        return _UR_WORDS[w]
    out, prev_cons = [], False
    for i, ch in enumerate(w):
        first, last = i == 0, i == len(w) - 1
        nxt = w[i + 1] if i + 1 < len(w) else ""
        if ch in _UR_MARKS:
            out.append(_UR_MARKS[ch])
            prev_cons = False
            continue
        if ch in _UR_DIGITS:
            out.append(_UR_DIGITS[ch])
            prev_cons = False
            continue
        if ch == "ھ":                     # do chashmi he: the "h" of bh, ph, kh, chh...
            out.append("h")
            continue
        if ch in _AR_PUNCT:
            out.append(_AR_PUNCT[ch])
            prev_cons = False
            continue
        if ch in "اآأإٱ":                 # alef, and alef with hamza or wasla (أنا, إن): Arabic writes these often
            out.append("aa" if ch == "آ" else "i" if ch == "إ" else "a")
            prev_cons = False
            continue
        if ch in "وؤ":
            if first or not prev_cons:
                out.append("w" if nxt not in "اآ" else "w")
                prev_cons = True
            else:
                out.append("o")
                prev_cons = False
            continue
        if ch in "یيئى":
            if first:
                out.append("y")
                prev_cons = True
            else:
                out.append("i" if last else "ee" if prev_cons and nxt not in "اآوؤ" else "y")
                prev_cons = out[-1] == "y"
            continue
        if ch == "ے":
            out.append("e")
            prev_cons = False
            continue
        if ch in "ںن" and ch == "ں":
            out.append("n")
            continue
        if ch in "عء":
            continue
        c = _UR_CONS.get(ch)
        if c is None:
            out.append(ch)
            prev_cons = False
            continue
        if ch in "ہه" and last and prev_cons:
            out.append("a")               # a final ہ after a consonant is a vowel: کہ, بچہ -> bacha
            prev_cons = False
            continue
        if prev_cons and i == 1 or (prev_cons and i == 2 and w[1] == "ھ"):
            out.append("a")               # the short "a" Urdu does not write after a word's first letter: گھر -> ghar
        out.append(c)
        prev_cons = True
    s = "".join(out)
    if re.fullmatch(r"[a-z]{2,}", s) and not re.search(r"[aeiou]", s):
        s = s[:-1] + "a" + s[-1]          # no vowel at all: give it the one Urdu leaves out
    return s


_HINDI_RUN = r"[ऀ-ॿ]+"
_URDU_RUN = r"[؀-ۿݐ-ݿﭐ-﷿ﹰ-﻿]+"


def to_roman(text: str) -> str:
    """Every non-Latin word in the text spelled in Roman English letters. Anything Latin is left as it is."""
    text = text or ""
    if INDIC_EXTRA.search(text):
        text = re.sub(r"[\u0980-\u0DFF]+", lambda m: _word(_indic_to_deva(m.group(0))), text)
    if DEVANAGARI.search(text):
        text = re.sub(_HINDI_RUN, lambda m: _word(m.group(0)), text)
    if OTHER_SCRIPT.search(text):
        text = text.replace("،", ",").replace("؟", "?").replace("۔", ".")
        text = re.sub(_URDU_RUN, lambda m: _urdu_word(m.group(0)), text)
    if KANA_SCRIPT.search(text):
        text = KANA_SCRIPT.sub(lambda m: _kana_run(m.group(0)), text)
    if MORE_SCRIPTS.search(text):
        import unicodedata
        text = "".join(unicodedata.normalize("NFD", ch) if "\u0370" <= ch <= "\u04FF" or "\u1F00" <= ch <= "\u1FFF" else ch for ch in text)
        text = re.sub(r"[\uAC00-\uD7A3]+", lambda m: _korean(m.group(0)), text)
        text = unicodedata_nfc(re.sub(r"[\u0370-\u03FF\u0400-\u04FF\u0300-\u036F]+", lambda m: _letters(m.group(0)), text))
    return text


def unicodedata_nfc(s: str) -> str:
    import unicodedata
    return unicodedata.normalize("NFC", s)


def words(ws: list) -> list:
    """Caption words ({'w', 's', 'e'}) with any Hindi or Urdu in Roman letters. Timings are untouched."""
    return [dict(w, w=to_roman(w["w"])) if needs_roman(w.get("w", "")) else w for w in ws]
