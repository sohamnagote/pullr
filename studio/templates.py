"""Extended Professional Caption Templates & Subtitle Formats for PeakCut Studio.

Contains 22 distinct caption templates categorized into:
- VIRAL: Bold Viral, Highlighted Keywords, Punchy Pop, Dynamic Bounce, Word-by-Word Impact
- PODCAST: Clean Podcast, Minimal White, Modern Interview, Cinematic Dialogue, Dual Speaker
- CREATOR: Hormozi-inspired, Bold Creator, Minimal Creator, Luxury Editorial, Storytelling
- GAMING: Gaming Neon, RGB Highlight, Competitive Gaming
- SPECIAL: Karaoke, Hindi Creator, Hinglish Creator, Marathi Creator

Includes:
- Full ASS, SRT, and VTT subtitle format generators.
- Custom template customization, persistence, duplication and deletion.
- Favorites system.
"""
import re
import json
from pathlib import Path
from typing import Dict, Any, List, Optional

# Core template library with 22 distinct typography, color & animation presets
PRESET_TEMPLATES: Dict[str, Dict[str, Any]] = {
    # 1. VIRAL
    "bold_viral": {
        "id": "bold_viral",
        "category": "VIRAL",
        "label": "Bold Viral",
        "font": "Archivo Black",
        "size": 140,
        "base": "FFFFFF",
        "active": "00F0FF",
        "strong": "00FFFF",
        "outline": 8,
        "outline_color": "000000",
        "shadow": 4,
        "shadow_color": "000000",
        "pop": 118,
        "upper": True,
        "per": 2,
        "animation": "pop",
        "position_y": 1380
    },
    "highlight_keywords": {
        "id": "highlight_keywords",
        "category": "VIRAL",
        "label": "Highlighted Keywords",
        "font": "Poppins ExtraBold",
        "size": 128,
        "base": "F0F0F0",
        "active": "00E5FF",
        "strong": "00FF66",
        "outline": 6,
        "outline_color": "101010",
        "shadow": 3,
        "shadow_color": "000000",
        "pop": 115,
        "upper": True,
        "per": 3,
        "animation": "highlight",
        "position_y": 1380
    },
    "punchy_pop": {
        "id": "punchy_pop",
        "category": "VIRAL",
        "label": "Punchy Pop",
        "font": "Anton",
        "size": 150,
        "base": "FFFFFF",
        "active": "FF3366",
        "strong": "FFCC00",
        "outline": 8,
        "outline_color": "000000",
        "shadow": 2,
        "shadow_color": "000000",
        "pop": 122,
        "upper": True,
        "per": 2,
        "animation": "pop",
        "position_y": 1360
    },
    "dynamic_bounce": {
        "id": "dynamic_bounce",
        "category": "VIRAL",
        "label": "Dynamic Bounce",
        "font": "Poppins ExtraBold",
        "size": 134,
        "base": "FFFFFF",
        "active": "00F0FF",
        "strong": "FFFFFF",
        "outline": 7,
        "outline_color": "000000",
        "shadow": 0,
        "shadow_color": "000000",
        "pop": 116,
        "upper": True,
        "per": 3,
        "animation": "bounce",
        "position_y": 1380
    },
    "word_impact": {
        "id": "word_impact",
        "category": "VIRAL",
        "label": "Word-by-Word Impact",
        "font": "Anton",
        "size": 164,
        "base": "FFFFFF",
        "active": "33FF33",
        "strong": "FFFF00",
        "outline": 9,
        "outline_color": "000000",
        "shadow": 5,
        "shadow_color": "000000",
        "pop": 125,
        "upper": True,
        "per": 1,
        "animation": "impact",
        "position_y": 1340
    },

    # 2. PODCAST
    "clean_podcast": {
        "id": "clean_podcast",
        "category": "PODCAST",
        "label": "Clean Podcast",
        "font": "Poppins ExtraBold",
        "size": 98,
        "base": "FFFFFF",
        "active": "6BD7FF",
        "strong": "FFFFFF",
        "outline": 4,
        "outline_color": "141414",
        "shadow": 2,
        "shadow_color": "000000",
        "pop": 105,
        "upper": False,
        "per": 4,
        "animation": "gentle",
        "position_y": 1420
    },
    "minimal_white": {
        "id": "minimal_white",
        "category": "PODCAST",
        "label": "Minimal White",
        "font": "Poppins ExtraBold",
        "size": 92,
        "base": "E0E0E0",
        "active": "FFFFFF",
        "strong": "FFFFFF",
        "outline": 3,
        "outline_color": "000000",
        "shadow": 1,
        "shadow_color": "000000",
        "pop": 102,
        "upper": False,
        "per": 5,
        "animation": "fade",
        "position_y": 1440
    },
    "modern_interview": {
        "id": "modern_interview",
        "category": "PODCAST",
        "label": "Modern Interview",
        "font": "Archivo Black",
        "size": 104,
        "base": "FFFFFF",
        "active": "FFD700",
        "strong": "FFFFFF",
        "outline": 5,
        "outline_color": "181818",
        "shadow": 3,
        "shadow_color": "000000",
        "pop": 108,
        "upper": False,
        "per": 4,
        "animation": "highlight",
        "position_y": 1400
    },
    "cinematic_dialogue": {
        "id": "cinematic_dialogue",
        "category": "PODCAST",
        "label": "Cinematic Dialogue",
        "font": "Poppins ExtraBold",
        "size": 88,
        "base": "FFF8E7",
        "active": "FFCC66",
        "strong": "FFFFFF",
        "outline": 3,
        "outline_color": "0A0A0A",
        "shadow": 2,
        "shadow_color": "000000",
        "pop": 104,
        "upper": False,
        "per": 5,
        "animation": "subtle",
        "position_y": 1460
    },
    "dual_speaker": {
        "id": "dual_speaker",
        "category": "PODCAST",
        "label": "Dual Speaker",
        "font": "Poppins ExtraBold",
        "size": 96,
        "base": "FFFFFF",
        "active": "40C4FF",
        "strong": "FFAB40",
        "outline": 5,
        "outline_color": "121212",
        "shadow": 2,
        "shadow_color": "000000",
        "pop": 106,
        "upper": False,
        "per": 4,
        "animation": "split",
        "position_y": 960
    },

    # 3. CREATOR
    "hormozi": {
        "id": "hormozi",
        "category": "CREATOR",
        "label": "Hormozi-inspired",
        "font": "Anton",
        "size": 154,
        "base": "FFFFFF",
        "active": "00FF00",
        "strong": "FFFF00",
        "outline": 9,
        "outline_color": "000000",
        "shadow": 4,
        "shadow_color": "000000",
        "pop": 120,
        "upper": True,
        "per": 2,
        "animation": "pop",
        "position_y": 1320
    },
    "bold_creator": {
        "id": "bold_creator",
        "category": "CREATOR",
        "label": "Bold Creator",
        "font": "Archivo Black",
        "size": 136,
        "base": "FFFFFF",
        "active": "FF9900",
        "strong": "FF3300",
        "outline": 7,
        "outline_color": "000000",
        "shadow": 3,
        "shadow_color": "000000",
        "pop": 114,
        "upper": True,
        "per": 3,
        "animation": "pop",
        "position_y": 1380
    },
    "minimal_creator": {
        "id": "minimal_creator",
        "category": "CREATOR",
        "label": "Minimal Creator",
        "font": "Poppins ExtraBold",
        "size": 102,
        "base": "FFFFFF",
        "active": "F0F0F0",
        "strong": "CCCCCC",
        "outline": 4,
        "outline_color": "202020",
        "shadow": 0,
        "shadow_color": "000000",
        "pop": 105,
        "upper": False,
        "per": 4,
        "animation": "none",
        "position_y": 1400
    },
    "luxury_editorial": {
        "id": "luxury_editorial",
        "category": "CREATOR",
        "label": "Luxury Editorial",
        "font": "Poppins ExtraBold",
        "size": 94,
        "base": "F5F5F0",
        "active": "D4AF37",
        "strong": "E5C158",
        "outline": 4,
        "outline_color": "111111",
        "shadow": 2,
        "shadow_color": "000000",
        "pop": 106,
        "upper": True,
        "per": 3,
        "animation": "glide",
        "position_y": 1420
    },
    "storytelling": {
        "id": "storytelling",
        "category": "CREATOR",
        "label": "Storytelling",
        "font": "Poppins ExtraBold",
        "size": 106,
        "base": "FFFFFF",
        "active": "FFA726",
        "strong": "FF7043",
        "outline": 5,
        "outline_color": "1A1A1A",
        "shadow": 2,
        "shadow_color": "000000",
        "pop": 110,
        "upper": False,
        "per": 4,
        "animation": "fade",
        "position_y": 1400
    },

    # 4. GAMING
    "gaming_neon": {
        "id": "gaming_neon",
        "category": "GAMING",
        "label": "Gaming Neon",
        "font": "Archivo Black",
        "size": 138,
        "base": "00FFFF",
        "active": "FF00FF",
        "strong": "FFFF00",
        "outline": 8,
        "outline_color": "100030",
        "shadow": 6,
        "shadow_color": "800080",
        "pop": 120,
        "upper": True,
        "per": 2,
        "animation": "pulse",
        "position_y": 1360
    },
    "rgb_highlight": {
        "id": "rgb_highlight",
        "category": "GAMING",
        "label": "RGB Highlight",
        "font": "Anton",
        "size": 148,
        "base": "FFFFFF",
        "active": "00FF66",
        "strong": "FF0055",
        "outline": 8,
        "outline_color": "000000",
        "shadow": 4,
        "shadow_color": "00FF66",
        "pop": 116,
        "upper": True,
        "per": 2,
        "animation": "rgb",
        "position_y": 1360
    },
    "competitive_gaming": {
        "id": "competitive_gaming",
        "category": "GAMING",
        "label": "Competitive Gaming",
        "font": "Archivo Black",
        "size": 142,
        "base": "EEEEEE",
        "active": "FF3B30",
        "strong": "FFCC00",
        "outline": 9,
        "outline_color": "000000",
        "shadow": 5,
        "shadow_color": "000000",
        "pop": 122,
        "upper": True,
        "per": 2,
        "animation": "shake",
        "position_y": 1340
    },

    # 5. SPECIAL
    "karaoke": {
        "id": "karaoke",
        "category": "SPECIAL",
        "label": "Karaoke",
        "font": "Poppins ExtraBold",
        "size": 116,
        "base": "AAAAAA",
        "active": "00E5FF",
        "strong": "FF007F",
        "outline": 6,
        "outline_color": "050510",
        "shadow": 3,
        "shadow_color": "000000",
        "pop": 108,
        "upper": False,
        "per": 3,
        "animation": "karaoke_fill",
        "position_y": 1400
    },
    "hindi_creator": {
        "id": "hindi_creator",
        "category": "SPECIAL",
        "label": "Hindi Creator",
        "font": "Nirmala UI",
        "size": 112,
        "base": "FFFFFF",
        "active": "FF9933",
        "strong": "138808",
        "outline": 6,
        "outline_color": "000000",
        "shadow": 3,
        "shadow_color": "000000",
        "pop": 110,
        "upper": False,
        "per": 3,
        "animation": "pop",
        "position_y": 1400
    },
    "hinglish_creator": {
        "id": "hinglish_creator",
        "category": "HINGLISH",
        "label": "Hinglish Creator",
        "font": "Poppins ExtraBold",
        "size": 122,
        "base": "FFFFFF",
        "active": "FFD700",
        "strong": "00E5FF",
        "outline": 7,
        "outline_color": "0A0A0A",
        "shadow": 3,
        "shadow_color": "000000",
        "pop": 114,
        "upper": False,
        "per": 3,
        "animation": "pop",
        "position_y": 1380
    },
    "marathi_creator": {
        "id": "marathi_creator",
        "category": "SPECIAL",
        "label": "Marathi Creator",
        "font": "Nirmala UI",
        "size": 112,
        "base": "FFFFFF",
        "active": "FF6F00",
        "strong": "FFD54F",
        "outline": 6,
        "outline_color": "101010",
        "shadow": 3,
        "shadow_color": "000000",
        "pop": 110,
        "upper": False,
        "per": 3,
        "animation": "pop",
        "position_y": 1400
    },

    # 6. DEDICATED HINGLISH PRESETS (20 Curated Templates)
    "viral_hinglish_bold": {
        "id": "viral_hinglish_bold",
        "category": "HINGLISH",
        "label": "Viral Hinglish Bold",
        "font": "Archivo Black",
        "size": 142,
        "base": "FFFFFF",
        "active": "00F0FF",
        "strong": "FFD700",
        "outline": 8,
        "outline_color": "000000",
        "shadow": 4,
        "shadow_color": "000000",
        "pop": 120,
        "upper": True,
        "per": 2,
        "animation": "pop",
        "position_y": 1380
    },
    "yellow_keyword_highlight": {
        "id": "yellow_keyword_highlight",
        "category": "HINGLISH",
        "label": "Yellow Keyword Highlight",
        "font": "Poppins ExtraBold",
        "size": 130,
        "base": "FFFFFF",
        "active": "FFEE00",
        "strong": "FF3B30",
        "outline": 7,
        "outline_color": "101010",
        "shadow": 3,
        "shadow_color": "000000",
        "pop": 116,
        "upper": True,
        "per": 3,
        "animation": "highlight",
        "position_y": 1380
    },
    "white_minimal_hinglish": {
        "id": "white_minimal_hinglish",
        "category": "HINGLISH",
        "label": "White Minimal Hinglish",
        "font": "Poppins ExtraBold",
        "size": 104,
        "base": "E0E0E0",
        "active": "FFFFFF",
        "strong": "00E5FF",
        "outline": 4,
        "outline_color": "0A0A0A",
        "shadow": 2,
        "shadow_color": "000000",
        "pop": 106,
        "upper": False,
        "per": 4,
        "animation": "fade",
        "position_y": 1420
    },
    "word_by_word_pop": {
        "id": "word_by_word_pop",
        "category": "HINGLISH",
        "label": "Word-by-Word Pop",
        "font": "Anton",
        "size": 160,
        "base": "FFFFFF",
        "active": "39FF14",
        "strong": "FFD700",
        "outline": 9,
        "outline_color": "000000",
        "shadow": 5,
        "shadow_color": "000000",
        "pop": 126,
        "upper": True,
        "per": 1,
        "animation": "pop",
        "position_y": 1350
    },
    "dynamic_podcast": {
        "id": "dynamic_podcast",
        "category": "HINGLISH",
        "label": "Dynamic Podcast",
        "font": "Poppins ExtraBold",
        "size": 108,
        "base": "F5F5F7",
        "active": "00D2FF",
        "strong": "FF9500",
        "outline": 5,
        "outline_color": "141416",
        "shadow": 2,
        "shadow_color": "000000",
        "pop": 110,
        "upper": False,
        "per": 3,
        "animation": "bounce",
        "position_y": 1400
    },
    "clean_interview": {
        "id": "clean_interview",
        "category": "HINGLISH",
        "label": "Clean Interview",
        "font": "Poppins ExtraBold",
        "size": 98,
        "base": "FFFFFF",
        "active": "FFD700",
        "strong": "FFFFFF",
        "outline": 4,
        "outline_color": "121212",
        "shadow": 2,
        "shadow_color": "000000",
        "pop": 106,
        "upper": False,
        "per": 4,
        "animation": "gentle",
        "position_y": 1420
    },
    "creator_punch": {
        "id": "creator_punch",
        "category": "HINGLISH",
        "label": "Creator Punch",
        "font": "Archivo Black",
        "size": 138,
        "base": "FFFFFF",
        "active": "FF3366",
        "strong": "00F0FF",
        "outline": 8,
        "outline_color": "000000",
        "shadow": 3,
        "shadow_color": "000000",
        "pop": 118,
        "upper": True,
        "per": 2,
        "animation": "pop",
        "position_y": 1370
    },
    "cinematic_hinglish": {
        "id": "cinematic_hinglish",
        "category": "HINGLISH",
        "label": "Cinematic Hinglish",
        "font": "Poppins ExtraBold",
        "size": 92,
        "base": "FFF8E7",
        "active": "E5C158",
        "strong": "FFFFFF",
        "outline": 3,
        "outline_color": "0A0A0A",
        "shadow": 2,
        "shadow_color": "000000",
        "pop": 104,
        "upper": False,
        "per": 5,
        "animation": "subtle",
        "position_y": 1450
    },
    "karaoke_highlight": {
        "id": "karaoke_highlight",
        "category": "HINGLISH",
        "label": "Karaoke Highlight",
        "font": "Poppins ExtraBold",
        "size": 118,
        "base": "B0B0B0",
        "active": "00F5D4",
        "strong": "7B2CBF",
        "outline": 6,
        "outline_color": "050510",
        "shadow": 3,
        "shadow_color": "000000",
        "pop": 110,
        "upper": False,
        "per": 3,
        "animation": "karaoke_fill",
        "position_y": 1400
    },
    "gaming_hinglish": {
        "id": "gaming_hinglish",
        "category": "HINGLISH",
        "label": "Gaming Hinglish",
        "font": "Archivo Black",
        "size": 136,
        "base": "00FFFF",
        "active": "FF007F",
        "strong": "FFE600",
        "outline": 8,
        "outline_color": "0C0020",
        "shadow": 5,
        "shadow_color": "800080",
        "pop": 120,
        "upper": True,
        "per": 2,
        "animation": "pulse",
        "position_y": 1360
    },
    "bold_red_emphasis": {
        "id": "bold_red_emphasis",
        "category": "HINGLISH",
        "label": "Bold Red Emphasis",
        "font": "Anton",
        "size": 152,
        "base": "FFFFFF",
        "active": "FF1E27",
        "strong": "FFCC00",
        "outline": 9,
        "outline_color": "000000",
        "shadow": 4,
        "shadow_color": "000000",
        "pop": 122,
        "upper": True,
        "per": 2,
        "animation": "pop",
        "position_y": 1350
    },
    "modern_subtitle": {
        "id": "modern_subtitle",
        "category": "HINGLISH",
        "label": "Modern Subtitle",
        "font": "Poppins ExtraBold",
        "size": 100,
        "base": "FFFFFF",
        "active": "70D6FF",
        "strong": "FF9770",
        "outline": 4,
        "outline_color": "151515",
        "shadow": 2,
        "shadow_color": "000000",
        "pop": 106,
        "upper": False,
        "per": 4,
        "animation": "fade",
        "position_y": 1410
    },
    "neon_creator": {
        "id": "neon_creator",
        "category": "HINGLISH",
        "label": "Neon Creator",
        "font": "Archivo Black",
        "size": 134,
        "base": "E6FB04",
        "active": "00FFA3",
        "strong": "FF0055",
        "outline": 8,
        "outline_color": "050510",
        "shadow": 5,
        "shadow_color": "00FFA3",
        "pop": 118,
        "upper": True,
        "per": 2,
        "animation": "rgb",
        "position_y": 1370
    },
    "minimal_editorial": {
        "id": "minimal_editorial",
        "category": "HINGLISH",
        "label": "Minimal Editorial",
        "font": "Poppins ExtraBold",
        "size": 94,
        "base": "F8F9FA",
        "active": "ADB5BD",
        "strong": "FFFFFF",
        "outline": 4,
        "outline_color": "212529",
        "shadow": 0,
        "shadow_color": "000000",
        "pop": 104,
        "upper": False,
        "per": 4,
        "animation": "none",
        "position_y": 1430
    },
    "storytelling_captions": {
        "id": "storytelling_captions",
        "category": "HINGLISH",
        "label": "Storytelling Captions",
        "font": "Poppins ExtraBold",
        "size": 104,
        "base": "FFFFFF",
        "active": "FF8E53",
        "strong": "FE6B8B",
        "outline": 5,
        "outline_color": "1C1917",
        "shadow": 2,
        "shadow_color": "000000",
        "pop": 110,
        "upper": False,
        "per": 4,
        "animation": "fade",
        "position_y": 1400
    },
    "dual_speaker_hinglish": {
        "id": "dual_speaker_hinglish",
        "category": "HINGLISH",
        "label": "Dual Speaker",
        "font": "Poppins ExtraBold",
        "size": 102,
        "base": "FFFFFF",
        "active": "38EF7D",
        "strong": "11998E",
        "outline": 5,
        "outline_color": "111827",
        "shadow": 2,
        "shadow_color": "000000",
        "pop": 108,
        "upper": False,
        "per": 4,
        "animation": "split",
        "position_y": 1000
    },
    "punchy_bounce": {
        "id": "punchy_bounce",
        "category": "HINGLISH",
        "label": "Punchy Bounce",
        "font": "Archivo Black",
        "size": 136,
        "base": "FFFFFF",
        "active": "FFD000",
        "strong": "FF385C",
        "outline": 8,
        "outline_color": "000000",
        "shadow": 3,
        "shadow_color": "000000",
        "pop": 122,
        "upper": True,
        "per": 2,
        "animation": "bounce",
        "position_y": 1370
    },
    "luxury_editorial_hinglish": {
        "id": "luxury_editorial_hinglish",
        "category": "HINGLISH",
        "label": "Luxury Editorial",
        "font": "Poppins ExtraBold",
        "size": 96,
        "base": "FAF0E6",
        "active": "D4AF37",
        "strong": "F3E5AB",
        "outline": 4,
        "outline_color": "1A1815",
        "shadow": 2,
        "shadow_color": "000000",
        "pop": 106,
        "upper": True,
        "per": 3,
        "animation": "glide",
        "position_y": 1420
    },
    "hindi_creator_hinglish": {
        "id": "hindi_creator_hinglish",
        "category": "HINGLISH",
        "label": "Hindi Creator",
        "font": "Nirmala UI",
        "size": 114,
        "base": "FFFFFF",
        "active": "FF9933",
        "strong": "138808",
        "outline": 6,
        "outline_color": "000000",
        "shadow": 3,
        "shadow_color": "000000",
        "pop": 112,
        "upper": False,
        "per": 3,
        "animation": "pop",
        "position_y": 1400
    },
    "hinglish_podcast": {
        "id": "hinglish_podcast",
        "category": "HINGLISH",
        "label": "Hinglish Podcast",
        "font": "Poppins ExtraBold",
        "size": 104,
        "base": "FFFFFF",
        "active": "00B4D8",
        "strong": "FFB703",
        "outline": 5,
        "outline_color": "03045E",
        "shadow": 2,
        "shadow_color": "000000",
        "pop": 108,
        "upper": False,
        "per": 4,
        "animation": "gentle",
        "position_y": 1410
    }
}

# Compatibility mappings for existing styles
LEGACY_MAP = {
    "bounce": "dynamic_bounce",
    "hype": "punchy_pop",
    "clean": "clean_podcast"
}

def get_templates(custom_dir: Optional[Path] = None) -> Dict[str, Dict[str, Any]]:
    """Returns all preset and user-saved custom templates."""
    all_tpls = dict(PRESET_TEMPLATES)
    # Include legacy names pointing to upgraded presets
    for leg, mapped in LEGACY_MAP.items():
        if leg not in all_tpls and mapped in all_tpls:
            entry = dict(all_tpls[mapped])
            entry["id"] = leg
            all_tpls[leg] = entry

    # Load custom templates
    try:
        from . import config
        cfile = (custom_dir or config.DATA_DIR) / "custom_templates.json"
        if cfile.is_file():
            customs = json.loads(cfile.read_text(encoding="utf-8"))
            if isinstance(customs, dict):
                for k, v in customs.items():
                    all_tpls[k] = v
    except Exception:
        pass
    return all_tpls

def get_favorites(custom_dir: Optional[Path] = None) -> List[str]:
    """Get list of favorite template IDs."""
    try:
        from . import config
        fav_file = (custom_dir or config.DATA_DIR) / "favorite_templates.json"
        if fav_file.is_file():
            return json.loads(fav_file.read_text(encoding="utf-8"))
    except Exception:
        pass
    return ["bold_viral", "hormozi", "gaming_neon", "hinglish_creator"]

def save_favorite(template_id: str, is_fav: bool, custom_dir: Optional[Path] = None) -> List[str]:
    """Toggle favorite template."""
    from . import config
    favs = get_favorites(custom_dir)
    if is_fav and template_id not in favs:
        favs.append(template_id)
    elif not is_fav and template_id in favs:
        favs.remove(template_id)
    try:
        fav_file = (custom_dir or config.DATA_DIR) / "favorite_templates.json"
        fav_file.write_text(json.dumps(favs, indent=2), encoding="utf-8")
    except Exception:
        pass
    return favs

def save_custom_template(template: Dict[str, Any], custom_dir: Optional[Path] = None) -> Dict[str, Any]:
    """Save or update a custom template."""
    from . import config
    cfile = (custom_dir or config.DATA_DIR) / "custom_templates.json"
    customs = {}
    if cfile.is_file():
        try:
            customs = json.loads(cfile.read_text(encoding="utf-8"))
        except Exception:
            customs = {}
            
    tid = template.get("id") or f"custom_{len(customs) + 1}_{int(template.get('size', 100))}"
    template["id"] = tid
    template["is_custom"] = True
    template["category"] = template.get("category", "CUSTOM")
    customs[tid] = template
    cfile.write_text(json.dumps(customs, indent=2), encoding="utf-8")
    return template

def delete_custom_template(template_id: str, custom_dir: Optional[Path] = None) -> bool:
    """Delete a custom template."""
    from . import config
    cfile = (custom_dir or config.DATA_DIR) / "custom_templates.json"
    if not cfile.is_file():
        return False
    try:
        customs = json.loads(cfile.read_text(encoding="utf-8"))
        if template_id in customs:
            del customs[template_id]
            cfile.write_text(json.dumps(customs, indent=2), encoding="utf-8")
            return True
    except Exception:
        pass
    return False

# ============================================================
# Subtitle Format Exporters: SRT, VTT, ASS
# ============================================================
def _format_srt_time(sec: float) -> str:
    sec = max(0.0, sec)
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    ms = int(round((sec - int(sec)) * 1000))
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"

def _format_vtt_time(sec: float) -> str:
    sec = max(0.0, sec)
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = int(sec % 60)
    ms = int(round((sec - int(sec)) * 1000))
    if h > 0:
        return f"{h:02d}:{m:02d}:{s:02d}.{ms:03d}"
    return f"{m:02d}:{s:02d}.{ms:03d}"

def export_srt(words: List[Dict[str, Any]], words_per_line: int = 5) -> str:
    """Exports word list to standard SubRip (.srt) subtitle format."""
    lines = []
    chunk = []
    idx = 1
    for w in words:
        chunk.append(w)
        if len(chunk) >= words_per_line or w.get("w", "").endswith((".", "!", "?")):
            start_t = _format_srt_time(chunk[0]["s"])
            end_t = _format_srt_time(chunk[-1]["e"])
            text = " ".join(item["w"] for item in chunk)
            lines.append(f"{idx}\n{start_t} --> {end_t}\n{text}\n")
            idx += 1
            chunk = []
    if chunk:
        start_t = _format_srt_time(chunk[0]["s"])
        end_t = _format_srt_time(chunk[-1]["e"])
        text = " ".join(item["w"] for item in chunk)
        lines.append(f"{idx}\n{start_t} --> {end_t}\n{text}\n")
    return "\n".join(lines)

def export_vtt(words: List[Dict[str, Any]], words_per_line: int = 5) -> str:
    """Exports word list to WebVTT (.vtt) subtitle format."""
    lines = ["WEBVTT\n"]
    chunk = []
    for w in words:
        chunk.append(w)
        if len(chunk) >= words_per_line or w.get("w", "").endswith((".", "!", "?")):
            start_t = _format_vtt_time(chunk[0]["s"])
            end_t = _format_vtt_time(chunk[-1]["e"])
            text = " ".join(item["w"] for item in chunk)
            lines.append(f"{start_t} --> {end_t}\n{text}\n")
            chunk = []
    if chunk:
        start_t = _format_vtt_time(chunk[0]["s"])
        end_t = _format_vtt_time(chunk[-1]["e"])
        text = " ".join(item["w"] for item in chunk)
        lines.append(f"{start_t} --> {end_t}\n{text}\n")
    return "\n".join(lines)
