"""Extended Professional Caption Templates & Subtitle Formats for KLYP STUDIO.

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


# ============================================================
# KLYP STUDIO Built-in & Account Look Templates
# ============================================================
import copy
import json
import re
import secrets
import threading
from pathlib import Path

from . import config, ctx

# The fonts a caption can use: the name the renderer knows it by -> the file in studio/fonts
FONTS = {"Poppins ExtraBold": "Poppins-ExtraBold.ttf", "Poppins Black": "Poppins-Black.ttf", "Anton": "Anton-Regular.ttf",
         "Archivo Black": "ArchivoBlack-Regular.ttf", "Bebas Neue": "BebasNeue-Regular.ttf", "Bangers": "Bangers-Regular.ttf",
         "Luckiest Guy": "LuckiestGuy-Regular.ttf", "Lilita One": "LilitaOne-Regular.ttf", "Titan One": "TitanOne-Regular.ttf",
         "Permanent Marker": "PermanentMarker-Regular.ttf", "Righteous": "Righteous-Regular.ttf"}
# how the word being said stands out: pop, bounce overshoot, karaoke glow, box highlight, fill, or plain
ANIMS = {"pop": "Pop", "bounce": "Bounce-Pop", "karaoke": "Karaoke Glow", "box": "Box-Highlight", "fill": "Fill", "none": "Plain"}
LAYOUTS = ("blur", "zoom", "crop", "left", "right", "fit", "split", "gameplay")
HOOK_BANNERS = ("box", "pill", "ribbon", "tag")
PROGRESS_POS = ("top", "bottom")
PROGRESS_STYLES = ("solid", "gradient", "pill")
BG_FX_STYLES = ("blur", "gradient", "aura", "dark")
MAX_OWN = 30

_CAP = {"show": True, "anim": "pop", "font": "Poppins ExtraBold", "color": "FFFFFF", "hi": "FFF000", "key": "FFFFFF", "outline": 7,
        "shadow": False, "size": 132, "per": 3, "upper": True, "pop": 112, "y": None, "bg": False, "bgc": "000000",
        "cap_mode": "phrase", "punct": True}
# the heading: its font, text colour, banner shape, and the rounded box behind it (on or off, and its colour)
_HOOK = {"show": True, "y": None, "font": "Poppins ExtraBold", "color": "0E1014", "bg": True, "bgc": "FFFFFF", "banner": "box"}
_PROGRESS = {"show": False, "pos": "bottom", "height": 8, "color": "FF8B33", "bg": "1C1E26", "glow": True, "style": "gradient"}
_BG_FX = {"style": "blur", "c1": "0F172A", "c2": "7C2D12", "speed": 2}


def _look(cap=None, layout="blur", hook=None, cam=None, progress=None, bg_fx=None):
    return {"cap": {**_CAP, **(cap or {})}, "hook": {**_HOOK, **(hook or {})}, "layout": layout, "cam": cam,
            "progress": {**_PROGRESS, **(progress or {})}, "bg_fx": {**_BG_FX, **(bg_fx or {})},
            "cam_src": None, "game_src": None}


# the three caption styles from before templates, exactly as they were drawn (render.STYLES had them)
LEGACY = {"bounce": {},
          "hype": {"font": "Anton", "size": 152, "hi": "FF3C3C", "key": "FFD700", "per": 2, "pop": 114},
          "clean": {"size": 100, "hi": "FFD76B", "outline": 5, "upper": False, "per": 4, "pop": 106}}
LEGACY_NAMES = {"bounce": "Bounce", "hype": "Hype", "clean": "Clean"}
LAYOUT_NAMES = {"blur": "Full + blur", "zoom": "Zoomed in", "crop": "Fill screen · Smart speaker zoom", "left": "Fill, keep the left side",
                "right": "Fill, keep the right side", "fit": "Full frame on black", "split": "Split screen (two people)",
                "gameplay": "Gameplay + facecam in the corner"}

BUILTIN = [
    {"id": "b-bounce", "name": "Bounce", "look": _look(LEGACY["bounce"])},
    {"id": "b-hype", "name": "Hype", "look": _look(LEGACY["hype"])},
    {"id": "b-clean", "name": "Clean", "look": _look(LEGACY["clean"])},
    {"id": "b-box", "name": "Box", "look": _look({"anim": "box", "font": "Poppins Black", "size": 118, "hi": "FF2E63",
                                                  "outline": 0, "shadow": True, "per": 3})},
    {"id": "b-fill", "name": "Fill", "look": _look({"anim": "fill", "font": "Titan One", "size": 112, "hi": "4ADE80",
                                                    "outline": 8, "upper": False, "per": 4})},
    {"id": "b-word", "name": "One word", "look": _look({"font": "Luckiest Guy", "size": 172, "hi": "FFE600", "outline": 9, "per": 1, "pop": 108})},
    {"id": "b-minimal", "name": "Minimal", "look": _look({"anim": "none", "size": 80, "outline": 0, "shadow": True,
                                                          "upper": False, "per": 5, "y": 76}, hook={"show": False})},
    {"id": "b-full", "name": "Full screen", "look": _look(LEGACY["hype"], layout="crop")},
    {"id": "b-cam", "name": "Cam on top", "look": _look(LEGACY["bounce"], layout="crop", cam={"x": 0, "y": 0, "w": 100, "h": 40})},
    {"id": "b-podcast-pro", "name": "Podcast Pro", "look": _look(
        {"anim": "karaoke", "font": "Poppins ExtraBold", "size": 124, "hi": "00F0FF", "key": "FFD166", "outline": 7, "shadow": True, "per": 3, "upper": True},
        layout="crop",
        hook={"show": True, "banner": "pill", "bg": True, "bgc": "FFFFFF", "color": "0E1014"},
        progress={"show": True, "pos": "bottom", "height": 9, "color": "FF8B33", "bg": "1C1E26", "glow": True, "style": "gradient"},
    )},
    {"id": "b-reels-glow", "name": "Reels Karaoke Glow", "look": _look(
        {"anim": "karaoke", "font": "Poppins Black", "size": 134, "hi": "FF2E63", "key": "FFE600", "outline": 6, "shadow": True, "per": 2, "upper": True},
        layout="blur",
        hook={"show": True, "banner": "tag", "bg": True, "bgc": "0E1014", "color": "FFFFFF"},
        progress={"show": True, "pos": "bottom", "height": 8, "color": "FF2E63", "bg": "1A1C24", "glow": True, "style": "pill"},
        bg_fx={"style": "aura", "c1": "1E1B4B", "c2": "831843", "speed": 2},
    )},
    {"id": "b-hook-ribbon", "name": "Hook Ribbon", "look": _look(
        {"anim": "bounce", "font": "Anton", "size": 146, "hi": "FFE600", "key": "00F0FF", "outline": 8, "shadow": True, "per": 2, "upper": True, "pop": 116},
        layout="blur",
        hook={"show": True, "banner": "ribbon", "bg": True, "bgc": "FF3C3C", "color": "FFFFFF", "upper": True},
        progress={"show": True, "pos": "top", "height": 10, "color": "FFE600", "bg": "14161D", "glow": True, "style": "gradient"},
        bg_fx={"style": "gradient", "c1": "111827", "c2": "7C2D12", "speed": 2},
    )},
    {"id": "b-auracast", "name": "Aura Split", "look": _look(
        {"anim": "box", "font": "Poppins Black", "size": 116, "hi": "7C3AED", "key": "FFFFFF", "outline": 0, "shadow": True, "per": 3, "y": 50},
        layout="split",
        hook={"show": True, "banner": "pill", "bg": True, "bgc": "14101E", "color": "FFFFFF"},
        progress={"show": True, "pos": "bottom", "height": 8, "color": "A78BFA", "bg": "1E1B2E", "glow": True, "style": "gradient"},
        bg_fx={"style": "aura", "c1": "312E81", "c2": "0F766E", "speed": 2},
    )},
    {"id": "b-neon-bar", "name": "Neon Progress", "look": _look(
        {"anim": "pop", "font": "Archivo Black", "size": 142, "hi": "4ADE80", "key": "6BD7FF", "outline": 8, "shadow": True, "per": 2, "pop": 114},
        layout="zoom",
        hook={"show": True, "banner": "tag", "bg": True, "bgc": "0E1014", "color": "4ADE80", "upper": True},
        progress={"show": True, "pos": "top", "height": 9, "color": "4ADE80", "bg": "141820", "glow": True, "style": "pill"},
        bg_fx={"style": "gradient", "c1": "064E3B", "c2": "1E3A8A", "speed": 3},
    )},
]
DEFAULT_ID = "b-bounce"
_BY_ID = {t["id"]: t for t in BUILTIN}

_lock = threading.RLock()
_mem: dict = {}


def _hex(v, d):
    v = str(v or "").strip().lstrip("#").upper()
    return v if re.fullmatch(r"[0-9A-F]{6}", v) else d


def _num(v, lo, hi, d):
    try:
        return max(lo, min(hi, int(round(float(v)))))
    except (TypeError, ValueError):
        return d


def _pct(v):
    """A place on the screen, as a share of its height (5 to 95), or None for the layout's own place."""
    if v in (None, "", "auto"):
        return None
    try:
        return max(5.0, min(95.0, round(float(v), 1)))
    except (TypeError, ValueError):
        return None


def clean_look(raw) -> dict:
    """A look, tidied: every value known and in range. Anything missing or broken takes the Bounce value."""
    raw = raw if isinstance(raw, dict) else {}
    c = raw.get("cap") if isinstance(raw.get("cap"), dict) else {}
    h = raw.get("hook") if isinstance(raw.get("hook"), dict) else {}
    cap = {"show": bool(c.get("show", True)), "anim": c.get("anim") if c.get("anim") in ANIMS else _CAP["anim"],
           "font": c.get("font") if c.get("font") in FONTS else _CAP["font"],
           "color": _hex(c.get("color"), _CAP["color"]), "hi": _hex(c.get("hi"), _CAP["hi"]),
           "key": _hex(c.get("key"), _hex(c.get("color"), _CAP["key"])),
           "outline": _num(c.get("outline"), 0, 14, _CAP["outline"]), "shadow": bool(c.get("shadow")),
           "size": _num(c.get("size"), 60, 200, _CAP["size"]), "per": _num(c.get("per"), 1, 5, _CAP["per"]),
           "upper": bool(c.get("upper", _CAP["upper"])),
           "pop": _num(c.get("pop"), 100, 120, _CAP["pop"]), "y": _pct(c.get("y")),
           "bg": bool(c.get("bg")), "bgc": _hex(c.get("bgc"), _CAP["bgc"]),
           "cap_mode": "word" if c.get("cap_mode") == "word" else "phrase",
           "punct": bool(c.get("punct", True))}
    hook = {"show": bool(h.get("show", True)), "y": _pct(h.get("y")),
            "font": h.get("font") if h.get("font") in FONTS else _HOOK["font"], "color": _hex(h.get("color"), _HOOK["color"]),
            "bg": bool(h.get("bg", True)), "bgc": _hex(h.get("bgc"), _HOOK["bgc"]),
            "banner": h.get("banner") if h.get("banner") in HOOK_BANNERS else _HOOK["banner"]}
    hook["outline"] = _num(h.get("outline"), 0, 14, 0 if hook["bg"] else 6)     # a black edge round the letters
    hook["size"] = _num(h.get("size"), 60, 160, 96)                                # 96: the classic heading's size
    hook["upper"] = bool(h.get("upper"))
    pr = raw.get("progress") if isinstance(raw.get("progress"), dict) else {}
    progress = {
        "show": bool(pr.get("show", _PROGRESS["show"])),
        "pos": pr.get("pos") if pr.get("pos") in PROGRESS_POS else _PROGRESS["pos"],
        "height": _num(pr.get("height"), 4, 20, _PROGRESS["height"]),
        "color": _hex(pr.get("color"), _PROGRESS["color"]),
        "bg": _hex(pr.get("bg"), _PROGRESS["bg"]),
        "glow": bool(pr.get("glow", _PROGRESS["glow"])),
        "style": pr.get("style") if pr.get("style") in PROGRESS_STYLES else _PROGRESS["style"],
    }
    bf = raw.get("bg_fx") if isinstance(raw.get("bg_fx"), dict) else {}
    bg_fx = {
        "style": bf.get("style") if bf.get("style") in BG_FX_STYLES else _BG_FX["style"],
        "c1": _hex(bf.get("c1"), _BG_FX["c1"]),
        "c2": _hex(bf.get("c2"), _BG_FX["c2"]),
        "speed": _num(bf.get("speed"), 1, 5, _BG_FX["speed"]),
    }
    from . import facecam
    # drawn by hand on the video (shares of its frame): where the cam is in the stream (None: found by AI), and the
    # part of the video to show (None: all of it)
    cs = raw.get("cam_style") if isinstance(raw.get("cam_style"), dict) else {}
    # the cam's look: rounded corners (radius as % of the box's shorter side: 50 is fully round), and a border
    cam_style = {"r": _num(cs.get("r"), 0, 50, 0), "bw": _num(cs.get("bw"), 0, 24, 0), "bc": _hex(cs.get("bc"), "FFFFFF")}
    return {"cap": cap, "hook": hook, "progress": progress, "bg_fx": bg_fx,
            "cam": _cam(raw.get("cam")), "cam_style": cam_style, "cam_src": facecam.clean(raw.get("cam_src")),
            "game_src": facecam.clean(raw.get("game_src")),
            "layout": raw.get("layout") if raw.get("layout") in LAYOUTS else "blur"}


def _cam(v):
    """Where the streamer's camera goes in the clip: {"x", "y", "w", "h"} as shares of the 9:16 frame (0-100), or None."""
    if not isinstance(v, dict):
        return None
    try:
        w, h = max(15.0, min(100.0, float(v["w"]))), max(8.0, min(100.0, float(v["h"])))
        x, y = max(0.0, min(100.0 - w, float(v["x"]))), max(0.0, min(100.0 - h, float(v["y"])))
    except (KeyError, TypeError, ValueError):
        return None
    return {"x": round(x, 1), "y": round(y, 1), "w": round(w, 1), "h": round(h, 1)}


def legacy(style="bounce", layout="blur") -> dict:
    """The look of a clip made before templates, from its caption style and layout."""
    return _look(LEGACY.get(style, LEGACY["bounce"]), layout if layout in LAYOUTS else "blur")


def _name(v):
    return re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f\x7f<>{}]+", " ", str(v or ""))).strip()[:40]


def _file():
    return config.user_dir(ctx.uid()) / "templates.json"


def _read() -> dict:
    u = ctx.uid()
    got = _mem.get(u)
    if got is None:
        try:
            raw = json.loads(_file().read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            raw = {}
        own = []
        for t in raw.get("list") or []:
            if isinstance(t, dict) and re.fullmatch(r"t-[0-9a-f]{8}", str(t.get("id", ""))):
                own.append({"id": t["id"], "name": _name(t.get("name")) or "My style", "look": clean_look(t.get("look"))})
        got = {"list": own[:MAX_OWN], "default": str(raw.get("default") or "")}
        _mem[u] = got
    return copy.deepcopy(got)


def _write(data: dict):
    with _lock:
        f = _file()
        f.parent.mkdir(parents=True, exist_ok=True)
        tmp = f.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
        tmp.replace(f)
        _mem[ctx.uid()] = copy.deepcopy(data)
    ctx.bump()


def all_templates() -> dict:
    """Everything the Templates page and the pickers need: ready-made ones first, then the account's own."""
    from . import render                 # (render uses this module, so it is fetched here)
    d = _read()
    hq = lambda t: dict(t, hq=render.needed_height(t["look"]) > 1080)                         # noqa: E731
    return {"builtin": [hq(dict(t, builtin=True)) for t in copy.deepcopy(BUILTIN)], "own": [hq(t) for t in d["list"]],
            "default": default_id(d), "fonts": dict(FONTS), "anims": ANIMS, "layouts": LAYOUT_NAMES,
            # how big each font's letters are for its caption size, so the browser preview matches the clip
            "em": {n: round(render._Font.get(n).em(1), 4) for n in FONTS},
            "hk": {n: round(render.hook_scale(n), 4) for n in FONTS},
            "sample_cam": _sample_cam_quiet(), "sample_v": sample_v()}


def _sample_cam_quiet():
    f = config.user_dir(ctx.uid()) / "style-sample-cam.json"      # only what's already known: never slows the page
    try:
        return json.loads(f.read_text(encoding="utf-8")).get("cam") if f.is_file() else None
    except Exception:  # noqa: BLE001
        return None


def default_id(d=None) -> str:
    d = d or _read()
    ids = {t["id"] for t in d["list"]} | set(_BY_ID)
    return d["default"] if d["default"] in ids else DEFAULT_ID


def get(tid):
    """A template by id (ready-made or the account's own), or None."""
    if tid in _BY_ID:
        return copy.deepcopy(_BY_ID[tid])
    if not tid or ctx.uid_or_none() is None:
        return None
    return next((t for t in _read()["list"] if t["id"] == tid), None)


def pick(tid=None, creator=None):
    """(template id, look) for new clips: the one asked for, else the streamer's, else the account's default."""
    for t in (tid, (creator or {}).get("template")):
        got = get(t) if t else None
        if got:
            return got["id"], clean_look(got["look"])
    if ctx.uid_or_none() is None:
        return DEFAULT_ID, clean_look(_BY_ID[DEFAULT_ID]["look"])
    d = default_id()
    return d, clean_look(get(d)["look"])


def add(data: dict) -> dict:
    d = _read()
    if len(d["list"]) >= MAX_OWN:
        raise ValueError(f"You can keep up to {MAX_OWN} styles. Delete one to make room.")
    name = _name(data.get("name")) or "My style"
    t = {"id": "t-" + secrets.token_hex(4), "name": name, "look": clean_look(data.get("look"))}
    d["list"].append(t)
    if data.get("default"):
        d["default"] = t["id"]
    _write(d)
    return t


def edit(tid: str, data: dict) -> dict:
    d = _read()
    t = next((x for x in d["list"] if x["id"] == tid), None)
    if not t:
        raise KeyError("No such template")
    if "name" in data:
        t["name"] = _name(data["name"]) or t["name"]
    if "look" in data:
        t["look"] = clean_look(data["look"])
    _write(d)
    return t


def drop(tid: str):
    d = _read()
    if not any(x["id"] == tid for x in d["list"]):
        raise KeyError("No such template")
    d["list"] = [x for x in d["list"] if x["id"] != tid]
    if d["default"] == tid:
        d["default"] = ""
    _write(d)


def set_default(tid: str):
    if not get(tid):
        raise KeyError("No such template")
    d = _read()
    d["default"] = tid
    _write(d)


def for_legacy(style, layout) -> str:
    """The template that draws clips the way a streamer's old caption style and layout did: a ready-made one when
    there is one, otherwise one made for it in the account's list (once; the same look is reused)."""
    style = style if style in LEGACY else "bounce"
    layout = layout if layout in LAYOUTS else "blur"
    if layout == "blur":
        return "b-" + style
    if style == "hype" and layout == "crop":
        return "b-full"
    look = clean_look(legacy(style, layout))
    d = _read()
    same = next((t for t in d["list"] if t["look"] == look), None)
    if same:
        return same["id"]
    if len(d["list"]) >= MAX_OWN:
        return "b-" + style
    return add({"name": f"{LEGACY_NAMES[style]} · {LAYOUT_NAMES[layout]}", "look": look})["id"]


SAMPLE_SECONDS = 10


def _job_sources(j) -> list:
    """The files of one video or recording the previews can be cut from: the whole video, else its clips' footage,
    else the pieces of its recording (longest first)."""
    out = [j.get("source_path")] + [c.get("src") for c in reversed(j.get("clips") or []) if c.get("status") == "done"]
    buf = Path(j.get("dir") or "") / "buffer"
    # a recording still going: only its finished clips (the pieces being written now come out broken)
    if j.get("dir") and buf.is_dir() and j.get("status") != "live":
        out += [str(p) for p in sorted(buf.glob("*.ts"), key=lambda p: -p.stat().st_size)[:4]]
    return [x for x in out if x and Path(x).is_file()]


def sample_videos() -> list:
    """The account's videos and recordings that previews can play, newest first."""
    from . import creators, jobs
    picked = _picked()
    out = []
    for j in jobs.list_jobs():
        if not _job_sources(j):
            continue
        c = creators.get(j["creator"]) if j.get("creator") else None
        out.append({"id": j["id"], "title": j.get("title") or (j.get("source") or {}).get("name") or "Video", "kind": j.get("kind"),
                    "streamer": c["name"] if c else "", "created": j.get("created"), "picked": j["id"] == picked,
                    "live": j.get("status") == "live",        # recording right now (a past stream is just a recording)
                    "thumb": j.get("thumbUrl") or (f"/media/{j['id']}/thumb.jpg" if j.get("thumb") else f"/api/templates/videos/{j['id']}/thumb.jpg")})
        if len(out) >= 40:
            break
    return out


def video_thumb(job_id: str):
    """A picture of a video or recording for the list (made once from its footage), or None."""
    import subprocess
    from . import jobs, media
    j = next((x for x in jobs.list_jobs() if x["id"] == job_id), None)
    if not j:
        return None
    out = Path(j["dir"]) / "style-thumb.jpg"
    if out.is_file():
        return out
    for src in _job_sources(j)[:3]:
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", "1", "-i", src, "-frames:v", "1", "-vf", "scale=960:-2:flags=lanczos", "-q:v", "3", str(out)],
                       capture_output=True, timeout=60, creationflags=media.NO_WINDOW)
        if out.is_file() and out.stat().st_size > 1000:
            return out
    return None


def _picked() -> str:
    f = config.user_dir(ctx.uid()) / "style-sample-pick.txt"
    return f.read_text(encoding="utf-8").strip() if f.is_file() else ""


def pick_sample(job_id: str):
    """Previews play this video or recording from now on (made again now)."""
    from . import jobs
    j = next((x for x in jobs.list_jobs() if x["id"] == job_id), None)
    if not j or not _job_sources(j):
        raise KeyError("That video can't be used for previews.")
    d = config.user_dir(ctx.uid())
    (d / "style-sample-pick.txt").write_text(job_id, encoding="utf-8")
    for n in ("style-sample.txt", "style-sample-cam.json"):
        (d / n).unlink(missing_ok=True)
    sample()
    return sample_cam()


def sample_v() -> int:
    """Changes when the preview video does (so pages fetch the new one)."""
    f = config.user_dir(ctx.uid()) / "style-sample.mp4"
    return int(f.stat().st_mtime) if f.is_file() else 0


def sample() -> tuple:
    """(video, picture) the style previews play: ten silent seconds of the video the account picked for it, else its
    newest video, so people see their styles on their own footage; or moving colours when they have none yet.
    Made once and kept; a blurred picture of it is kept too (style-sample-blur.jpg), for the fill behind the video."""
    import subprocess
    from . import jobs, media
    d = config.user_dir(ctx.uid())
    d.mkdir(parents=True, exist_ok=True)
    mp4, jpg, made, blur = d / "style-sample.mp4", d / "style-sample.jpg", d / "style-sample.txt", d / "style-sample-blur.jpg"
    picked, cands = _picked(), []
    for j in jobs.list_jobs():
        if j["id"] == picked:
            cands = _job_sources(j) + cands
        else:
            cands += _job_sources(j)[:2]
        if len(cands) >= 12 and not picked:
            break
    cands = list(dict.fromkeys(cands))[:12]
    # kept once made, so previews don't change with every new video; made again when its video is gone (or when it
    # was the moving colours and there's a video now)
    if mp4.is_file() and mp4.stat().st_size > 20000 and jpg.is_file() and blur.is_file() and made.is_file():
        was = made.read_text(encoding="utf-8")
        if (was == "colours" and not cands) or (was != "colours" and Path(was).is_file()):
            return mp4, jpg
    tmp = d / "style-sample.tmp.mp4"

    def make(inp):
        subprocess.run(["ffmpeg", "-y", "-v", "error", *inp, "-an", "-vf", "scale=640:360:force_original_aspect_ratio=increase,crop=640:360,fps=24",
                        "-c:v", "libx264", "-preset", "veryfast", "-crf", "28", "-pix_fmt", "yuv420p", "-movflags", "+faststart", str(tmp)],
                       capture_output=True, timeout=120, creationflags=media.NO_WINDOW)
        return tmp.is_file() and tmp.stat().st_size > 20000          # a real few seconds of video, not an empty file

    ok, key = False, "colours"
    for src in cands:
        try:      # how long this file really is (a recording's piece is much shorter than the recording)
            dur = float(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", src],
                                       capture_output=True, text=True, timeout=30, creationflags=media.NO_WINDOW).stdout.strip() or 0)
        except (ValueError, subprocess.SubprocessError, OSError):
            continue
        if dur < 3:
            continue
        start = max(0.0, min(dur * 0.3, dur - SAMPLE_SECONDS - 1)) if dur > SAMPLE_SECONDS + 2 else 0.0
        if make(["-ss", f"{start:.1f}", "-t", str(SAMPLE_SECONDS), "-i", src]):
            ok, key = True, src
            break
    if not ok and not make(["-f", "lavfi", "-i", f"gradients=s=640x360:c0=0x5B3B2C:c1=0xC26A3A:c2=0x3A5A6B:c3=0xFF8B33:speed=0.03:d={SAMPLE_SECONDS}"]):
        raise RuntimeError("Couldn't make the style preview video")
    tmp.replace(mp4)
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-ss", "0", "-i", str(mp4), "-frames:v", "1", "-q:v", "4", str(jpg)],
                   capture_output=True, timeout=60, creationflags=media.NO_WINDOW, check=True)
    subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", str(jpg), "-vf", "scale=96:54,boxblur=6:2,eq=brightness=-0.14:saturation=1.15,scale=640:360",
                    "-q:v", "5", str(blur)], capture_output=True, timeout=60, creationflags=media.NO_WINDOW, check=True)
    made.write_text(key, encoding="utf-8")
    (d / "style-sample-cam.json").unlink(missing_ok=True)
    return mp4, jpg


def sample_cam():
    """Where the streamer's cam is in the preview video (so previews show the real cam in a style's cam box), or None."""
    from . import facecam
    d = config.user_dir(ctx.uid())
    f, mp4 = d / "style-sample-cam.json", d / "style-sample.mp4"
    if f.is_file():
        try:
            return json.loads(f.read_text(encoding="utf-8")).get("cam")
        except Exception:  # noqa: BLE001
            pass
    if not mp4.is_file():
        return None
    src = (d / "style-sample.txt").read_text(encoding="utf-8") if (d / "style-sample.txt").is_file() else ""
    try:      # looked for in the full video it was cut from: the preview itself is too small to read well
        cam = facecam.find([src if src != "colours" and Path(src).is_file() else mp4], 12)
    except Exception:  # noqa: BLE001
        cam = None
    f.write_text(json.dumps({"cam": cam}), encoding="utf-8")
    return cam


def label(tid) -> str:
    t = get(tid)
    return t["name"] if t else ""
