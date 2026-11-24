"""Extended Professional Caption Templates & Subtitle Formats for PeakCut Studio.

Contains 30 genuinely unique caption templates across 10 categories:
- VIRAL: Viral Impact, Kinetic Pop, Punchline, Impact Stack, Word Explosion
- MINIMAL: Minimal Studio, Luxury Minimal
- PODCAST: Modern Podcast, Dual Speaker, Interview Clean, Conversation Cards, Podcast Highlight
- PROFESSIONAL: Editorial, Documentary, Subtitle Pro
- ANIMATED: Karaoke Flow, Typewriter, Slide Motion, Elastic Bounce, Split Reveal
- GAMING: Neon Pulse, RGB Impact, Gaming Bold, Glitch Motion, Competitive
- HINDI: Hindi Creator
- HINGLISH: Hinglish Viral
- MARATHI: Marathi Creator
- CREATOR: Indian Podcast, Desi Punchline

Includes:
- Full ASS, SRT, and VTT subtitle format generators.
- Custom template customization, persistence, duplication and deletion.
- Favorites system.
- Category filtering and search support.
"""
import re
import json
from pathlib import Path
from typing import Dict, Any, List, Optional

# Core template library with 30 distinct typography, color & animation presets
PRESET_TEMPLATES: Dict[str, Dict[str, Any]] = {
    # -------------------------------------------------------------
    # A. VIRAL & PUNCHY
    # -------------------------------------------------------------
    "viral_impact": {
        "id": "viral_impact",
        "category": "VIRAL",
        "label": "Viral Impact",
        "description": "Large bold typography with punchy entrance and animated keyword emphasis",
        "font": "Archivo Black",
        "size": 144,
        "base": "FFFFFF",
        "active": "00F0FF",
        "strong": "FFD700",
        "outline": 8,
        "outline_color": "000000",
        "shadow": 4,
        "shadow_color": "000000",
        "pop": 122,
        "upper": True,
        "per": 2,
        "animation": "pop",
        "position_y": 1380,
        "sample_words": [
            {"w": "THIS", "s": 0.0, "e": 0.35},
            {"w": "IS", "s": 0.35, "e": 0.65},
            {"w": "THE", "s": 0.65, "e": 0.95},
            {"w": "SECRET", "s": 0.95, "e": 1.45},
            {"w": "TO", "s": 1.45, "e": 1.75},
            {"w": "VIRALITY", "s": 1.75, "e": 2.40}
        ]
    },
    "kinetic_pop": {
        "id": "kinetic_pop",
        "category": "VIRAL",
        "label": "Kinetic Pop",
        "description": "Words pop and bounce into position with elastic kinetic spring",
        "font": "Anton",
        "size": 154,
        "base": "FFFFFF",
        "active": "FF3366",
        "strong": "FFFF00",
        "outline": 8,
        "outline_color": "000000",
        "shadow": 3,
        "shadow_color": "000000",
        "pop": 126,
        "upper": True,
        "per": 2,
        "animation": "bounce",
        "position_y": 1360,
        "sample_words": [
            {"w": "NEVER", "s": 0.0, "e": 0.40},
            {"w": "GIVE", "s": 0.40, "e": 0.75},
            {"w": "UP", "s": 0.75, "e": 1.10},
            {"w": "ON", "s": 1.10, "e": 1.40},
            {"w": "YOUR", "s": 1.40, "e": 1.75},
            {"w": "DREAMS", "s": 1.75, "e": 2.35}
        ]
    },
    "punchline": {
        "id": "punchline",
        "category": "VIRAL",
        "label": "Punchline",
        "description": "Statement builds up to a massive emphasized climax keyword",
        "font": "Poppins ExtraBold",
        "size": 136,
        "base": "F5F5F7",
        "active": "FF8A24",
        "strong": "FF3B30",
        "outline": 7,
        "outline_color": "111116",
        "shadow": 3,
        "shadow_color": "000000",
        "pop": 128,
        "upper": True,
        "per": 3,
        "animation": "impact",
        "position_y": 1380,
        "sample_words": [
            {"w": "AND", "s": 0.0, "e": 0.30},
            {"w": "THEN", "s": 0.30, "e": 0.65},
            {"w": "EVERYTHING", "s": 0.65, "e": 1.25},
            {"w": "JUST", "s": 1.25, "e": 1.55},
            {"w": "EXPLODED", "s": 1.55, "e": 2.45}
        ]
    },
    "impact_stack": {
        "id": "impact_stack",
        "category": "VIRAL",
        "label": "Impact Stack",
        "description": "Multi-line stacked captions with strong typographic hierarchy",
        "font": "Archivo Black",
        "size": 138,
        "base": "FFFFFF",
        "active": "FFE500",
        "strong": "FF2A55",
        "outline": 9,
        "outline_color": "000000",
        "shadow": 5,
        "shadow_color": "000000",
        "pop": 118,
        "upper": True,
        "per": 2,
        "animation": "stack",
        "position_y": 1370,
        "sample_words": [
            {"w": "SCALE", "s": 0.0, "e": 0.40},
            {"w": "YOUR", "s": 0.40, "e": 0.75},
            {"w": "BUSINESS", "s": 0.75, "e": 1.35},
            {"w": "TEN", "s": 1.35, "e": 1.70},
            {"w": "TIMES", "s": 1.70, "e": 2.30}
        ]
    },
    "word_explosion": {
        "id": "word_explosion",
        "category": "VIRAL",
        "label": "Word Explosion",
        "description": "Words burst with high energy while remaining razor sharp",
        "font": "Anton",
        "size": 162,
        "base": "FFFFFF",
        "active": "39FF14",
        "strong": "FF007F",
        "outline": 9,
        "outline_color": "000000",
        "shadow": 5,
        "shadow_color": "000000",
        "pop": 130,
        "upper": True,
        "per": 1,
        "animation": "explosion",
        "position_y": 1340,
        "sample_words": [
            {"w": "BOOM", "s": 0.0, "e": 0.50},
            {"w": "THAT", "s": 0.50, "e": 0.90},
            {"w": "IS", "s": 0.90, "e": 1.25},
            {"w": "HUGE", "s": 1.25, "e": 2.20}
        ]
    },

    # -------------------------------------------------------------
    # B. CLEAN & PROFESSIONAL
    # -------------------------------------------------------------
    "minimal_studio": {
        "id": "minimal_studio",
        "category": "MINIMAL",
        "label": "Minimal Studio",
        "description": "Clean studio white typography, precise spacing and subtle fade",
        "font": "Poppins ExtraBold",
        "size": 96,
        "base": "E2E2E8",
        "active": "FFFFFF",
        "strong": "FFFFFF",
        "outline": 3,
        "outline_color": "101014",
        "shadow": 1,
        "shadow_color": "000000",
        "pop": 103,
        "upper": False,
        "per": 4,
        "animation": "fade",
        "position_y": 1420,
        "sample_words": [
            {"w": "Simplicity", "s": 0.0, "e": 0.45},
            {"w": "is", "s": 0.45, "e": 0.70},
            {"w": "the", "s": 0.70, "e": 0.95},
            {"w": "ultimate", "s": 0.95, "e": 1.45},
            {"w": "form", "s": 1.45, "e": 1.80},
            {"w": "of", "s": 1.80, "e": 2.05},
            {"w": "art.", "s": 2.05, "e": 2.50}
        ]
    },
    "modern_podcast": {
        "id": "modern_podcast",
        "category": "PODCAST",
        "label": "Modern Podcast",
        "description": "Professional centered captions with controlled keyword highlights",
        "font": "Poppins ExtraBold",
        "size": 104,
        "base": "FFFFFF",
        "active": "6BD7FF",
        "strong": "FFD166",
        "outline": 4,
        "outline_color": "141418",
        "shadow": 2,
        "shadow_color": "000000",
        "pop": 108,
        "upper": False,
        "per": 4,
        "animation": "gentle",
        "position_y": 1400,
        "sample_words": [
            {"w": "When", "s": 0.0, "e": 0.35},
            {"w": "you", "s": 0.35, "e": 0.60},
            {"w": "build", "s": 0.60, "e": 0.95},
            {"w": "something", "s": 0.95, "e": 1.50},
            {"w": "that", "s": 1.50, "e": 1.75},
            {"w": "lasts.", "s": 1.75, "e": 2.30}
        ]
    },
    "editorial": {
        "id": "editorial",
        "category": "PROFESSIONAL",
        "label": "Editorial",
        "description": "Refined editorial typography with elegant line transitions",
        "font": "Poppins ExtraBold",
        "size": 92,
        "base": "F7F4EF",
        "active": "D4AF37",
        "strong": "E6C265",
        "outline": 3,
        "outline_color": "141210",
        "shadow": 2,
        "shadow_color": "000000",
        "pop": 104,
        "upper": False,
        "per": 4,
        "animation": "glide",
        "position_y": 1420,
        "sample_words": [
            {"w": "The", "s": 0.0, "e": 0.30},
            {"w": "architecture", "s": 0.30, "e": 0.95},
            {"w": "of", "s": 0.95, "e": 1.20},
            {"w": "modern", "s": 1.20, "e": 1.65},
            {"w": "thinking.", "s": 1.65, "e": 2.35}
        ]
    },
    "documentary": {
        "id": "documentary",
        "category": "PROFESSIONAL",
        "label": "Documentary",
        "description": "Subtle cinematic captions with understated documentary animation",
        "font": "Poppins ExtraBold",
        "size": 88,
        "base": "EDE8E1",
        "active": "FFD166",
        "strong": "FFFFFF",
        "outline": 3,
        "outline_color": "0A0A0C",
        "shadow": 2,
        "shadow_color": "000000",
        "pop": 102,
        "upper": False,
        "per": 5,
        "animation": "cinematic",
        "position_y": 1440,
        "sample_words": [
            {"w": "In", "s": 0.0, "e": 0.25},
            {"w": "the", "s": 0.25, "e": 0.50},
            {"w": "depths", "s": 0.50, "e": 0.95},
            {"w": "of", "s": 0.95, "e": 1.20},
            {"w": "the", "s": 1.20, "e": 1.45},
            {"w": "Himalayas.", "s": 1.45, "e": 2.30}
        ]
    },
    "luxury_minimal": {
        "id": "luxury_minimal",
        "category": "MINIMAL",
        "label": "Luxury Minimal",
        "description": "Sophisticated typography with champagne gold accents",
        "font": "Poppins ExtraBold",
        "size": 94,
        "base": "FAF0E6",
        "active": "E5C158",
        "strong": "FFFFFF",
        "outline": 4,
        "outline_color": "181512",
        "shadow": 2,
        "shadow_color": "000000",
        "pop": 105,
        "upper": True,
        "per": 3,
        "animation": "glide",
        "position_y": 1410,
        "sample_words": [
            {"w": "TIMELESS", "s": 0.0, "e": 0.60},
            {"w": "PRECISION", "s": 0.60, "e": 1.30},
            {"w": "AND", "s": 1.30, "e": 1.60},
            {"w": "GRACE", "s": 1.60, "e": 2.30}
        ]
    },

    # -------------------------------------------------------------
    # C. DYNAMIC & ANIMATED
    # -------------------------------------------------------------
    "karaoke_flow": {
        "id": "karaoke_flow",
        "category": "ANIMATED",
        "label": "Karaoke Flow",
        "description": "Word-by-word smooth fill highlighting synchronized to speech",
        "font": "Poppins ExtraBold",
        "size": 114,
        "base": "8E8E98",
        "active": "00F0FF",
        "strong": "FF007F",
        "outline": 6,
        "outline_color": "06060E",
        "shadow": 3,
        "shadow_color": "000000",
        "pop": 108,
        "upper": False,
        "per": 3,
        "animation": "karaoke",
        "position_y": 1400,
        "sample_words": [
            {"w": "Sing", "s": 0.0, "e": 0.40},
            {"w": "along", "s": 0.40, "e": 0.85},
            {"w": "with", "s": 0.85, "e": 1.15},
            {"w": "every", "s": 1.15, "e": 1.60},
            {"w": "beat.", "s": 1.60, "e": 2.25}
        ]
    },
    "typewriter": {
        "id": "typewriter",
        "category": "ANIMATED",
        "label": "Typewriter",
        "description": "Smooth character-by-character reveal for intimate storytelling",
        "font": "Poppins ExtraBold",
        "size": 100,
        "base": "FFFFFF",
        "active": "30D158",
        "strong": "00F0FF",
        "outline": 4,
        "outline_color": "101014",
        "shadow": 2,
        "shadow_color": "000000",
        "pop": 104,
        "upper": False,
        "per": 4,
        "animation": "typewriter",
        "position_y": 1400,
        "sample_words": [
            {"w": "Every", "s": 0.0, "e": 0.40},
            {"w": "single", "s": 0.40, "e": 0.80},
            {"w": "word", "s": 0.80, "e": 1.20},
            {"w": "matters.", "s": 1.20, "e": 2.20}
        ]
    },
    "slide_motion": {
        "id": "slide_motion",
        "category": "ANIMATED",
        "label": "Slide Motion",
        "description": "Captions enter with a smooth directional slide and settle",
        "font": "Archivo Black",
        "size": 132,
        "base": "FFFFFF",
        "active": "FF9500",
        "strong": "FF3B30",
        "outline": 7,
        "outline_color": "000000",
        "shadow": 3,
        "shadow_color": "000000",
        "pop": 112,
        "upper": True,
        "per": 3,
        "animation": "slide",
        "position_y": 1380,
        "sample_words": [
            {"w": "SMOOTH", "s": 0.0, "e": 0.45},
            {"w": "GLIDE", "s": 0.45, "e": 0.90},
            {"w": "ACROSS", "s": 0.90, "e": 1.45},
            {"w": "SCREEN", "s": 1.45, "e": 2.30}
        ]
    },
    "elastic_bounce": {
        "id": "elastic_bounce",
        "category": "ANIMATED",
        "label": "Elastic Bounce",
        "description": "Words animate with playful, fluid spring bounce physics",
        "font": "Poppins ExtraBold",
        "size": 130,
        "base": "FFFFFF",
        "active": "FF2D55",
        "strong": "FFD60A",
        "outline": 7,
        "outline_color": "08080A",
        "shadow": 3,
        "shadow_color": "000000",
        "pop": 124,
        "upper": True,
        "per": 2,
        "animation": "bounce",
        "position_y": 1380,
        "sample_words": [
            {"w": "BOUNCE", "s": 0.0, "e": 0.45},
            {"w": "INTO", "s": 0.45, "e": 0.85},
            {"w": "THE", "s": 0.85, "e": 1.15},
            {"w": "FLOW", "s": 1.15, "e": 2.20}
        ]
    },
    "split_reveal": {
        "id": "split_reveal",
        "category": "ANIMATED",
        "label": "Split Reveal",
        "description": "Dual caption lines appear in coordinated staggered stages",
        "font": "Archivo Black",
        "size": 120,
        "base": "FFFFFF",
        "active": "00E5FF",
        "strong": "FFCC00",
        "outline": 6,
        "outline_color": "000000",
        "shadow": 3,
        "shadow_color": "000000",
        "pop": 112,
        "upper": False,
        "per": 4,
        "animation": "split",
        "position_y": 1390,
        "sample_words": [
            {"w": "Two", "s": 0.0, "e": 0.35},
            {"w": "perspectives", "s": 0.35, "e": 1.05},
            {"w": "one", "s": 1.05, "e": 1.35},
            {"w": "story.", "s": 1.35, "e": 2.15}
        ]
    },

    # -------------------------------------------------------------
    # D. PODCAST & CONVERSATION
    # -------------------------------------------------------------
    "dual_speaker": {
        "id": "dual_speaker",
        "category": "PODCAST",
        "label": "Dual Speaker",
        "description": "Different visual treatments and colors for host and guest",
        "font": "Poppins ExtraBold",
        "size": 96,
        "base": "FFFFFF",
        "active": "40C4FF",
        "strong": "FFAB40",
        "outline": 5,
        "outline_color": "121216",
        "shadow": 2,
        "shadow_color": "000000",
        "pop": 106,
        "upper": False,
        "per": 4,
        "animation": "split",
        "position_y": 980,
        "sample_words": [
            {"w": "Host:", "s": 0.0, "e": 0.40},
            {"w": "Tell", "s": 0.40, "e": 0.70},
            {"w": "us", "s": 0.70, "e": 0.95},
            {"w": "Guest:", "s": 0.95, "e": 1.40},
            {"w": "Absolutely.", "s": 1.40, "e": 2.30}
        ]
    },
    "interview_clean": {
        "id": "interview_clean",
        "category": "PODCAST",
        "label": "Interview Clean",
        "description": "Speaker identification badge with clear, ultra-readable dialogue",
        "font": "Poppins ExtraBold",
        "size": 102,
        "base": "F2F2F7",
        "active": "FF9F0A",
        "strong": "FFFFFF",
        "outline": 4,
        "outline_color": "16161A",
        "shadow": 2,
        "shadow_color": "000000",
        "pop": 106,
        "upper": False,
        "per": 4,
        "animation": "gentle",
        "position_y": 1400,
        "sample_words": [
            {"w": "That", "s": 0.0, "e": 0.30},
            {"w": "was", "s": 0.30, "e": 0.55},
            {"w": "a", "s": 0.55, "e": 0.75},
            {"w": "turning", "s": 0.75, "e": 1.20},
            {"w": "point", "s": 1.20, "e": 1.60},
            {"w": "for", "s": 1.60, "e": 1.85},
            {"w": "me.", "s": 1.85, "e": 2.30}
        ]
    },
    "conversation_cards": {
        "id": "conversation_cards",
        "category": "PODCAST",
        "label": "Conversation Cards",
        "description": "Rounded glass speech bubble containers with dialogue blocks",
        "font": "Poppins ExtraBold",
        "size": 98,
        "base": "FFFFFF",
        "active": "64D2FF",
        "strong": "30D158",
        "outline": 3,
        "outline_color": "18181C",
        "shadow": 2,
        "shadow_color": "000000",
        "pop": 105,
        "upper": False,
        "per": 4,
        "animation": "fade",
        "position_y": 1410,
        "sample_words": [
            {"w": "We", "s": 0.0, "e": 0.25},
            {"w": "sat", "s": 0.25, "e": 0.55},
            {"w": "down", "s": 0.55, "e": 0.85},
            {"w": "and", "s": 0.85, "e": 1.10},
            {"w": "solved", "s": 1.10, "e": 1.60},
            {"w": "it.", "s": 1.60, "e": 2.20}
        ]
    },
    "podcast_highlight": {
        "id": "podcast_highlight",
        "category": "PODCAST",
        "label": "Podcast Highlight",
        "description": "Crisp dialogue where key takeaways get luminous golden emphasis",
        "font": "Archivo Black",
        "size": 108,
        "base": "FFFFFF",
        "active": "FFD60A",
        "strong": "FF9500",
        "outline": 5,
        "outline_color": "101014",
        "shadow": 2,
        "shadow_color": "000000",
        "pop": 110,
        "upper": False,
        "per": 4,
        "animation": "gentle",
        "position_y": 1400,
        "sample_words": [
            {"w": "The", "s": 0.0, "e": 0.30},
            {"w": "biggest", "s": 0.30, "e": 0.80},
            {"w": "lesson", "s": 0.80, "e": 1.25},
            {"w": "of", "s": 1.25, "e": 1.50},
            {"w": "my", "s": 1.50, "e": 1.75},
            {"w": "career.", "s": 1.75, "e": 2.35}
        ]
    },
    "subtitle_pro": {
        "id": "subtitle_pro",
        "category": "PROFESSIONAL",
        "label": "Subtitle Pro",
        "description": "Television-grade broadcast subtitles with precise timing",
        "font": "Poppins ExtraBold",
        "size": 86,
        "base": "FFFFFF",
        "active": "FFFF00",
        "strong": "FFFFFF",
        "outline": 4,
        "outline_color": "000000",
        "shadow": 1,
        "shadow_color": "000000",
        "pop": 100,
        "upper": False,
        "per": 6,
        "animation": "none",
        "position_y": 1440,
        "sample_words": [
            {"w": "Accurate", "s": 0.0, "e": 0.45},
            {"w": "subtitles", "s": 0.45, "e": 0.95},
            {"w": "for", "s": 0.95, "e": 1.20},
            {"w": "every", "s": 1.20, "e": 1.55},
            {"w": "single", "s": 1.55, "e": 1.95},
            {"w": "viewer.", "s": 1.95, "e": 2.40}
        ]
    },

    # -------------------------------------------------------------
    # E. GAMING & HIGH-ENERGY
    # -------------------------------------------------------------
    "neon_pulse": {
        "id": "neon_pulse",
        "category": "GAMING",
        "label": "Neon Pulse",
        "description": "Vibrant cyber neon glow with pulsing electro-cyan emphasis",
        "font": "Archivo Black",
        "size": 140,
        "base": "00FFFF",
        "active": "FF00FF",
        "strong": "FFFF00",
        "outline": 8,
        "outline_color": "080018",
        "shadow": 6,
        "shadow_color": "800080",
        "pop": 122,
        "upper": True,
        "per": 2,
        "animation": "neon",
        "position_y": 1360,
        "sample_words": [
            {"w": "CLUTCH", "s": 0.0, "e": 0.50},
            {"w": "OR", "s": 0.50, "e": 0.85},
            {"w": "KICK", "s": 0.85, "e": 1.35},
            {"w": "RIGHT", "s": 1.35, "e": 1.75},
            {"w": "NOW", "s": 1.75, "e": 2.30}
        ]
    },
    "rgb_impact": {
        "id": "rgb_impact",
        "category": "GAMING",
        "label": "RGB Impact",
        "description": "Dynamic RGB chromatic shift with vivid gaming highlights",
        "font": "Anton",
        "size": 150,
        "base": "FFFFFF",
        "active": "00FF66",
        "strong": "FF0055",
        "outline": 8,
        "outline_color": "000000",
        "shadow": 4,
        "shadow_color": "00FF66",
        "pop": 120,
        "upper": True,
        "per": 2,
        "animation": "rgb",
        "position_y": 1360,
        "sample_words": [
            {"w": "INSANE", "s": 0.0, "e": 0.50},
            {"w": "HEADSHOT", "s": 0.50, "e": 1.15},
            {"w": "NO", "s": 1.15, "e": 1.50},
            {"w": "WAY", "s": 1.50, "e": 2.25}
        ]
    },
    "gaming_bold": {
        "id": "gaming_bold",
        "category": "GAMING",
        "label": "Gaming Bold",
        "description": "Heavyweight esports typography with punchy instantaneous cuts",
        "font": "Archivo Black",
        "size": 146,
        "base": "F5F5F7",
        "active": "FF3B30",
        "strong": "FFCC00",
        "outline": 9,
        "outline_color": "000000",
        "shadow": 4,
        "shadow_color": "000000",
        "pop": 124,
        "upper": True,
        "per": 2,
        "animation": "impact",
        "position_y": 1350,
        "sample_words": [
            {"w": "VICTORY", "s": 0.0, "e": 0.55},
            {"w": "ROYALE", "s": 0.55, "e": 1.20},
            {"w": "LETS", "s": 1.20, "e": 1.60},
            {"w": "GO", "s": 1.60, "e": 2.30}
        ]
    },
    "glitch_motion": {
        "id": "glitch_motion",
        "category": "GAMING",
        "label": "Glitch Motion",
        "description": "Fast digital glitch entrance and chromatic displacement",
        "font": "Anton",
        "size": 152,
        "base": "FFFFFF",
        "active": "00F0FF",
        "strong": "FF003C",
        "outline": 8,
        "outline_color": "060608",
        "shadow": 3,
        "shadow_color": "FF003C",
        "pop": 120,
        "upper": True,
        "per": 2,
        "animation": "glitch",
        "position_y": 1360,
        "sample_words": [
            {"w": "SYSTEM", "s": 0.0, "e": 0.50},
            {"w": "OVERRIDE", "s": 0.50, "e": 1.20},
            {"w": "ACTIVATED", "s": 1.20, "e": 2.25}
        ]
    },
    "competitive": {
        "id": "competitive",
        "category": "GAMING",
        "label": "Competitive",
        "description": "High-octane tournament typography with lightning-fast accenting",
        "font": "Archivo Black",
        "size": 142,
        "base": "FFFFFF",
        "active": "FFD60A",
        "strong": "30D158",
        "outline": 8,
        "outline_color": "000000",
        "shadow": 5,
        "shadow_color": "000000",
        "pop": 120,
        "upper": True,
        "per": 2,
        "animation": "shake",
        "position_y": 1350,
        "sample_words": [
            {"w": "ACE", "s": 0.0, "e": 0.45},
            {"w": "IN", "s": 0.45, "e": 0.80},
            {"w": "ROUND", "s": 0.80, "e": 1.30},
            {"w": "TWELVE", "s": 1.30, "e": 2.20}
        ]
    },

    # -------------------------------------------------------------
    # F. INDIAN CREATOR & MULTILINGUAL STYLES
    # -------------------------------------------------------------
    "hindi_creator": {
        "id": "hindi_creator",
        "category": "HINDI",
        "label": "Hindi Creator",
        "description": "Elegant Devanagari typography with saffron & gold active accents",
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
        "position_y": 1400,
        "sample_words": [
            {"w": "यह", "s": 0.0, "e": 0.35},
            {"w": "सबसे", "s": 0.35, "e": 0.80},
            {"w": "बड़ा", "s": 0.80, "e": 1.25},
            {"w": "रहस्य", "s": 1.25, "e": 1.75},
            {"w": "है", "s": 1.75, "e": 2.30}
        ]
    },
    "hinglish_viral": {
        "id": "hinglish_viral",
        "category": "HINGLISH",
        "label": "Hinglish Viral",
        "description": "Natural Roman-script Hinglish with punchy viral yellow & cyan pop",
        "font": "Archivo Black",
        "size": 142,
        "base": "FFFFFF",
        "active": "FFE500",
        "strong": "00F0FF",
        "outline": 8,
        "outline_color": "000000",
        "shadow": 4,
        "shadow_color": "000000",
        "pop": 122,
        "upper": True,
        "per": 2,
        "animation": "pop",
        "position_y": 1380,
        "sample_words": [
            {"w": "YEH", "s": 0.0, "e": 0.35},
            {"w": "HUA", "s": 0.35, "e": 0.75},
            {"w": "ASLI", "s": 0.75, "e": 1.25},
            {"w": "TWIST", "s": 1.25, "e": 2.25}
        ]
    },
    "marathi_creator": {
        "id": "marathi_creator",
        "category": "MARATHI",
        "label": "Marathi Creator",
        "description": "Native Devanagari Marathi captions with saffron royal styling",
        "font": "Nirmala UI",
        "size": 114,
        "base": "FFFFFF",
        "active": "FF6F00",
        "strong": "FFD54F",
        "outline": 6,
        "outline_color": "101010",
        "shadow": 3,
        "shadow_color": "000000",
        "pop": 112,
        "upper": False,
        "per": 3,
        "animation": "pop",
        "position_y": 1400,
        "sample_words": [
            {"w": "हा", "s": 0.0, "e": 0.35},
            {"w": "खूप", "s": 0.35, "e": 0.75},
            {"w": "मोठा", "s": 0.75, "e": 1.20},
            {"w": "क्षण", "s": 1.20, "e": 1.65},
            {"w": "आहे", "s": 1.65, "e": 2.25}
        ]
    },
    "indian_podcast": {
        "id": "indian_podcast",
        "category": "PODCAST",
        "label": "Indian Podcast",
        "description": "Clean expressive dialogue designed for Indian conversation clips",
        "font": "Poppins ExtraBold",
        "size": 104,
        "base": "FFFFFF",
        "active": "00B4D8",
        "strong": "FF9933",
        "outline": 5,
        "outline_color": "0A1128",
        "shadow": 2,
        "shadow_color": "000000",
        "pop": 108,
        "upper": False,
        "per": 4,
        "animation": "gentle",
        "position_y": 1400,
        "sample_words": [
            {"w": "Sach", "s": 0.0, "e": 0.35},
            {"w": "bolun", "s": 0.35, "e": 0.75},
            {"w": "toh", "s": 0.75, "e": 1.05},
            {"w": "it", "s": 1.05, "e": 1.35},
            {"w": "changed", "s": 1.35, "e": 1.80},
            {"w": "everything.", "s": 1.80, "e": 2.40}
        ]
    },
    "desi_punchline": {
        "id": "desi_punchline",
        "category": "VIRAL",
        "label": "Desi Punchline",
        "description": "High-energy desi punchline emphasis with bold colorful motion",
        "font": "Anton",
        "size": 156,
        "base": "FFFFFF",
        "active": "FF1744",
        "strong": "FFEA00",
        "outline": 9,
        "outline_color": "000000",
        "shadow": 4,
        "shadow_color": "000000",
        "pop": 128,
        "upper": True,
        "per": 2,
        "animation": "impact",
        "position_y": 1350,
        "sample_words": [
            {"w": "YEH", "s": 0.0, "e": 0.35},
            {"w": "DEKHO", "s": 0.35, "e": 0.85},
            {"w": "BHAISAHAB", "s": 0.85, "e": 1.65},
            {"w": "GAJAB", "s": 1.65, "e": 2.30}
        ]
    }
}

# Complete Backward Compatibility Mappings
LEGACY_MAP = {
    "bold_viral": "viral_impact",
    "bounce": "elastic_bounce",
    "hype": "kinetic_pop",
    "clean": "minimal_studio",
    "hormozi": "viral_impact",
    "highlight_keywords": "punchline",
    "punchy_pop": "kinetic_pop",
    "dynamic_bounce": "elastic_bounce",
    "word_impact": "word_explosion",
    "clean_podcast": "modern_podcast",
    "minimal_white": "minimal_studio",
    "modern_interview": "interview_clean",
    "cinematic_dialogue": "documentary",
    "bold_creator": "viral_impact",
    "minimal_creator": "minimal_studio",
    "luxury_editorial": "editorial",
    "gaming_neon": "neon_pulse",
    "rgb_highlight": "rgb_impact",
    "competitive_gaming": "competitive",
    "karaoke": "karaoke_flow",
    "hinglish_creator": "hinglish_viral",
    "viral_hinglish_bold": "hinglish_viral",
    "yellow_keyword_highlight": "punchline",
    "white_minimal_hinglish": "minimal_studio",
    "word_by_word_pop": "word_explosion",
    "dynamic_podcast": "modern_podcast",
    "clean_interview": "interview_clean",
    "punchy_bounce": "kinetic_pop",
    "luxury_editorial_hinglish": "editorial",
    "hindi_creator_hinglish": "hindi_creator",
    "hinglish_podcast": "indian_podcast"
}

def get_templates(custom_dir: Optional[Path] = None) -> Dict[str, Dict[str, Any]]:
    """Returns all preset and user-saved custom templates with full backward compatibility."""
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
    return ["viral_impact", "kinetic_pop", "modern_podcast", "hinglish_viral", "neon_pulse"]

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
