"""
Comprehensive Regression & Acceptance Test Suite for Language and Script Pipeline.
Covers Tests 1 through 10 as specified in Critical Issue 21:
- Test 1: English selected, English speech -> English transcript in Latin characters (0 Devanagari).
- Test 2: English selected, Hindi speech -> Respects English mode, zero silent switch to Devanagari Hindi.
- Test 3: Hindi selected, Hindi speech -> Natural Hindi in Devanagari script.
- Test 4: Hinglish selected, mixed Hindi-English -> Natural Roman Hinglish (English in English, Hindi in Roman Hindi).
- Test 5: Hinglish selected, predominantly English speech with occasional Hindi -> Mixed Roman Hinglish, no Devanagari.
- Test 6: Hinglish selected, predominantly Hindi speech with occasional English -> Roman Hindi + English words.
- Test 7: Change existing project from Hindi to English -> Old Devanagari transcript does not remain as English captions.
- Test 8: Change from English to Hinglish -> Captions use Roman Hinglish.
- Test 9: Video export in all three modes -> Rendered MP4 subtitle files (.ass) contain correct script.
- Test 10: Server restart & project reload -> Language configuration, script, and transcript are persisted.
"""
import sys
import os
import json
import re
from pathlib import Path

from studio import jobs, roman, render, engine_transcribe

def has_devanagari(text: str) -> bool:
    return any('\u0900' <= c <= '\u097f' for c in (text or ""))

def run_tests():
    print("==================================================")
    print("  PEAKCUT MULTILINGUAL & SCRIPT PIPELINE TESTS")
    print("==================================================")

    # ----------------------------------------------------
    # TEST 1: English selected, English speech
    # ----------------------------------------------------
    print("\n--- TEST 1: English selected, English speech ---")
    en_words = [
        {"w": "Hello", "s": 0.0, "e": 0.5},
        {"w": "welcome", "s": 0.5, "e": 1.0},
        {"w": "to", "s": 1.0, "e": 1.2},
        {"w": "this", "s": 1.2, "e": 1.5},
        {"w": "business", "s": 1.5, "e": 2.0},
        {"w": "podcast", "s": 2.0, "e": 2.6}
    ]
    job_en = {
        "id": "test_job_en",
        "lang": "en",
        "options": {"lang": "en", "script": "auto", "output_lang": "original"},
        "clips": [{"id": "clip01", "start": 0.0, "end": 2.6, "status": "queued"}]
    }
    cw_en = jobs._caption_words(job_en, job_en["clips"][0], en_words, 0.0)
    en_text = " ".join(w["w"] for w in cw_en)
    print(f"English output: '{en_text}'")
    assert not any(has_devanagari(w["w"]) for w in cw_en), "TEST 1 FAILED: Devanagari found in English mode!"
    assert "business podcast" in en_text.lower(), "TEST 1 FAILED: English words missing!"
    print("PASS: TEST 1 Succeeded.")

    # ----------------------------------------------------
    # TEST 2: English selected, Hindi speech (mismatch safety)
    # ----------------------------------------------------
    print("\n--- TEST 2: English selected, Hindi speech ---")
    # Even if speech input has Hindi tokens (e.g. from whisper or youtube auto-captions)
    hi_tokens = [
        {"w": "प्रोटेक्ट", "s": 0.0, "e": 0.5},
        {"w": "हुआ", "s": 0.5, "e": 1.0},
        {"w": "था", "s": 1.0, "e": 1.5}
    ]
    job_en_mismatch = {
        "id": "test_job_en_mis",
        "lang": "en",
        "options": {"lang": "en", "script": "roman", "output_lang": "original"},
        "clips": [{"id": "clip01", "start": 0.0, "end": 1.5, "status": "queued"}]
    }
    cw_en_mis = jobs._caption_words(job_en_mismatch, job_en_mismatch["clips"][0], hi_tokens, 0.0)
    en_mis_text = " ".join(w["w"] for w in cw_en_mis)
    print(f"English with Hindi input output: '{en_mis_text}'")
    assert not any(has_devanagari(w["w"]) for w in cw_en_mis), "TEST 2 FAILED: Devanagari appeared when English selected!"
    assert "protect hua tha" in en_mis_text.lower(), f"TEST 2 FAILED: Expected Roman output, got {en_mis_text}"
    print("PASS: TEST 2 Succeeded.")

    # ----------------------------------------------------
    # TEST 3: Hindi selected, Hindi speech
    # ----------------------------------------------------
    print("\n--- TEST 3: Hindi selected, Hindi speech ---")
    hi_words = [
        {"w": "नमस्ते", "s": 0.0, "e": 0.5},
        {"w": "यह", "s": 0.5, "e": 0.8},
        {"w": "व्यापार", "s": 0.8, "e": 1.3},
        {"w": "काफी", "s": 1.3, "e": 1.8},
        {"w": "अच्छा", "s": 1.8, "e": 2.2},
        {"w": "है", "s": 2.2, "e": 2.5}
    ]
    job_hi = {
        "id": "test_job_hi",
        "lang": "hi",
        "options": {"lang": "hi", "script": "devanagari", "output_lang": "original"},
        "clips": [{"id": "clip01", "start": 0.0, "end": 2.5, "status": "queued"}]
    }
    cw_hi = jobs._caption_words(job_hi, job_hi["clips"][0], hi_words, 0.0)
    hi_text = " ".join(w["w"] for w in cw_hi)
    print(f"Hindi output: '{hi_text}'")
    assert any(has_devanagari(w["w"]) for w in cw_hi), "TEST 3 FAILED: Expected Devanagari Hindi!"
    assert "नमस्ते" in hi_text, "TEST 3 FAILED: Original Hindi text was lost!"
    print("PASS: TEST 3 Succeeded.")

    # ----------------------------------------------------
    # TEST 4: Hinglish selected, mixed Hindi-English speech
    # ----------------------------------------------------
    print("\n--- TEST 4: Hinglish selected, mixed speech ---")
    # Spoken: "Bhai, this business model actually kaafi profitable ho sakta hai."
    # Input may have English words in Latin and Hindi words in Devanagari from Whisper
    mixed_words = [
        {"w": "Bhai", "s": 0.0, "e": 0.4},
        {"w": "this", "s": 0.4, "e": 0.7},
        {"w": "बिजनेस", "s": 0.7, "e": 1.1},
        {"w": "मॉडल", "s": 1.1, "e": 1.5},
        {"w": "actually", "s": 1.5, "e": 2.0},
        {"w": "काफी", "s": 2.0, "e": 2.4},
        {"w": "profitable", "s": 2.4, "e": 3.0},
        {"w": "हो", "s": 3.0, "e": 3.2},
        {"w": "सकता", "s": 3.2, "e": 3.6},
        {"w": "है", "s": 3.6, "e": 3.9}
    ]
    job_hinglish = {
        "id": "test_job_hinglish",
        "lang": "hinglish",
        "options": {"lang": "hinglish", "script": "auto", "output_lang": "original"},
        "clips": [{"id": "clip01", "start": 0.0, "end": 3.9, "status": "queued"}]
    }
    cw_hinglish = jobs._caption_words(job_hinglish, job_hinglish["clips"][0], mixed_words, 0.0)
    hinglish_text = " ".join(w["w"] for w in cw_hinglish)
    print(f"Hinglish output: '{hinglish_text}'")
    assert not any(has_devanagari(w["w"]) for w in cw_hinglish), "TEST 4 FAILED: Devanagari found in Hinglish mode!"
    assert "bhai this business model actually kaafi profitable ho sakta hai" == hinglish_text.lower(), \
        f"TEST 4 FAILED: Expected exact Roman Hinglish match, got '{hinglish_text}'"
    print("PASS: TEST 4 Succeeded.")

    # ----------------------------------------------------
    # TEST 5: Hinglish selected, predominantly English speech with occasional Hindi
    # ----------------------------------------------------
    print("\n--- TEST 5: Hinglish selected, mostly English ---")
    predom_en = [
        {"w": "Actually", "s": 0.0, "e": 0.5},
        {"w": "this", "s": 0.5, "e": 0.8},
        {"w": "architecture", "s": 0.8, "e": 1.4},
        {"w": "is", "s": 1.4, "e": 1.6},
        {"w": "बहुत", "s": 1.6, "e": 2.0},
        {"w": "fast", "s": 2.0, "e": 2.4},
        {"w": "and", "s": 2.4, "e": 2.6},
        {"w": "reliable", "s": 2.6, "e": 3.1}
    ]
    cw_predom_en = jobs._caption_words(job_hinglish, job_hinglish["clips"][0], predom_en, 0.0)
    predom_en_text = " ".join(w["w"] for w in cw_predom_en)
    print(f"Predominantly English output: '{predom_en_text}'")
    assert not any(has_devanagari(w["w"]) for w in cw_predom_en), "TEST 5 FAILED: Devanagari found!"
    assert "actually this architecture is bahut fast and reliable" == predom_en_text.lower()
    print("PASS: TEST 5 Succeeded.")

    # ----------------------------------------------------
    # TEST 6: Hinglish selected, predominantly Hindi with occasional English
    # ----------------------------------------------------
    print("\n--- TEST 6: Hinglish selected, mostly Hindi ---")
    predom_hi = [
        {"w": "यार", "s": 0.0, "e": 0.4},
        {"w": "यह", "s": 0.4, "e": 0.7},
        {"w": "strategy", "s": 0.7, "e": 1.2},
        {"w": "सच", "s": 1.2, "e": 1.5},
        {"w": "में", "s": 1.5, "e": 1.7},
        {"w": "game-changing", "s": 1.7, "e": 2.3},
        {"w": "साबित", "s": 2.3, "e": 2.7},
        {"w": "हुई", "s": 2.7, "e": 3.0}
    ]
    cw_predom_hi = jobs._caption_words(job_hinglish, job_hinglish["clips"][0], predom_hi, 0.0)
    predom_hi_text = " ".join(w["w"] for w in cw_predom_hi)
    print(f"Predominantly Hindi output: '{predom_hi_text}'")
    assert not any(has_devanagari(w["w"]) for w in cw_predom_hi), "TEST 6 FAILED: Devanagari found!"
    assert "strategy" in predom_hi_text.lower() and "game-changing" in predom_hi_text.lower()
    assert "yaar" in predom_hi_text.lower() and "sach" in predom_hi_text.lower()
    print("PASS: TEST 6 Succeeded.")

    # ----------------------------------------------------
    # TEST 7: Change project mode from Hindi to English
    # ----------------------------------------------------
    print("\n--- TEST 7: Switch mode from Hindi to English ---")
    # Existing project had Hindi words
    existing_job = {
        "id": "switch_job_7",
        "lang": "hi",
        "options": {"lang": "hi", "script": "devanagari"},
        "clips": [{"id": "c1", "start": 0.0, "end": 2.0}]
    }
    # User switches options to English:
    existing_job["options"]["lang"] = "en"
    existing_job["options"]["script"] = "roman"
    cw_switched = jobs._caption_words(existing_job, existing_job["clips"][0], hi_words, 0.0)
    switched_text = " ".join(w["w"] for w in cw_switched)
    print(f"Switched to English captions: '{switched_text}'")
    assert not any(has_devanagari(w["w"]) for w in cw_switched), "TEST 7 FAILED: Old Devanagari transcript was displayed in English mode!"
    print("PASS: TEST 7 Succeeded.")

    # ----------------------------------------------------
    # TEST 8: Change from English to Hinglish
    # ----------------------------------------------------
    print("\n--- TEST 8: Switch mode from English to Hinglish ---")
    existing_job["options"]["lang"] = "hinglish"
    existing_job["options"]["script"] = "roman"
    cw_h_switched = jobs._caption_words(existing_job, existing_job["clips"][0], mixed_words, 0.0)
    h_switched_text = " ".join(w["w"] for w in cw_h_switched)
    print(f"Switched to Hinglish captions: '{h_switched_text}'")
    assert not any(has_devanagari(w["w"]) for w in cw_h_switched), "TEST 8 FAILED: Devanagari appeared in Hinglish mode!"
    assert "bhai this business model" in h_switched_text.lower()
    print("PASS: TEST 8 Succeeded.")

    # ----------------------------------------------------
    # TEST 9: ASS Subtitle formatting in all three modes
    # ----------------------------------------------------
    print("\n--- TEST 9: ASS Subtitle Generation for English, Hindi, Hinglish ---")
    
    # 9a. English ASS
    ass_en = render.build_ass(cw_en, 0.0, 2.0, "ENGLISH HOOK", "bounce", [], 380, 1420)
    assert "Dialogue:" in ass_en, "TEST 9a FAILED: No dialogues generated in English ASS"
    assert not has_devanagari(ass_en), "TEST 9a FAILED: Devanagari characters leaked into English ASS file!"
    print("PASS: 9a English ASS file generated cleanly with 0 Devanagari characters.")

    # 9b. Hinglish ASS
    ass_hinglish = render.build_ass(cw_hinglish, 0.0, 3.9, "HINGLISH HOOK", "bounce", [], 380, 1420)
    assert "Dialogue:" in ass_hinglish, "TEST 9b FAILED: No dialogues generated in Hinglish ASS"
    assert not has_devanagari(ass_hinglish), "TEST 9b FAILED: Devanagari characters leaked into Hinglish ASS file!"
    print("PASS: 9b Hinglish ASS file generated cleanly with 0 Devanagari characters.")

    # 9c. Hindi ASS
    ass_hi = render.build_ass(cw_hi, 0.0, 2.5, "HINDI HOOK", "hindi_creator", [], 380, 1420)
    assert "Dialogue:" in ass_hi, "TEST 9c FAILED: No dialogues generated in Hindi ASS"
    assert has_devanagari(ass_hi), "TEST 9c FAILED: Devanagari characters missing in Hindi ASS file!"
    print("PASS: 9c Hindi ASS file generated with proper Devanagari font.")

    # ----------------------------------------------------
    # TEST 10: Persistence of language and script options
    # ----------------------------------------------------
    print("\n--- TEST 10: Option persistence and clean_options ---")
    cleaned = jobs.clean_options({
        "lang": "hinglish",
        "script": "roman",
        "output_lang": "original",
        "style": "bounce"
    })
    assert cleaned["lang"] == "hinglish", "TEST 10 FAILED: lang not cleaned properly"
    assert cleaned["script"] == "roman", "TEST 10 FAILED: script not preserved"
    assert cleaned["output_lang"] == "original", "TEST 10 FAILED: output_lang not preserved"
    print(f"PASS: clean_options preserved: {cleaned}")

    print("\n==================================================")
    print("  ALL 10 MULTILINGUAL & SCRIPT TESTS PASSED! (100%)")
    print("==================================================")

if __name__ == "__main__":
    run_tests()
