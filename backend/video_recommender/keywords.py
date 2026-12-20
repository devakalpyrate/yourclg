"""Word lists for the rule-based detector and intent resolver (English + Hinglish)."""

VIDEO_WORDS = [
    "video", "videos", "youtube", "lecture", "lectures", "tutorial",
    "watch", "playlist", "yt",
]

EXPLAIN_WORDS = [
    "explain", "explained", "explanation", "how does", "how do", "how to",
    "derive", "derivation", "solve", "example", "examples", "visualize",
    "implement", "step by step", "what is", "what are", "define",
    "difference between", "understand", "concept", "samjhao", "kaise",
    "learn", "teach", "flowchart", "diagram",
]

SKIP_WORDS = [
    "hi", "hello", "hey", "thanks", "thank you", "ok", "okay", "bye",
    "who are you", "your name", "btechx", "login", "signup", "sign in",
    "pdf", "syllabus", "download", "notes download", "contact", "password",
]

SYNONYMS = {
    "kya hota hai": "what is",
    "kya hai": "what is",
    "kya hoti hai": "what is",
    "samjhao": "explain",
    "samjha do": "explain",
    "samjhaiye": "explain",
    "kaise karte hain": "how to",
    "kaise kare": "how to",
    "kaise": "how to",
    "batao": "explain",
    "video dikhao": "video",
    "vidio": "video",
    "vedio": "video",
}

INTENT_WORDS = {
    "concept": [
        "explain", "what is", "what are", "define", "concept", "meaning",
        "understand", "how does", "why",
    ],
    "numerical": [
        "solve", "numerical", "problem", "calculate", "derive", "derivation",
        "example problem", "sum", "question",
    ],
    "revision": [
        "revision", "revise", "quick", "exam", "important", "last minute",
        "short", "crash course", "summary", "overview",
    ],
    "practical": [
        "implement", "code", "program", "build", "project", "how to", "lab",
    ],
}

LEVEL_WORDS = {
    "beginner": ["beginner", "basics", "basic", "introduction", "intro", "from scratch"],
    "advanced": ["advanced", "in depth", "in-depth", "detailed", "deep dive", "gate"],
}

LANGUAGE_WORDS = {
    "en": ["english"], "hi": ["hindi"], "or": ["odia", "oriya"], "bn": ["bengali", "bangla"],
    "ta": ["tamil"], "te": ["telugu"], "mr": ["marathi"], "gu": ["gujarati"],
    "kn": ["kannada"], "ml": ["malayalam"], "pa": ["punjabi"],
}

SCRIPT_RANGES = [
    (0x0900, 0x097F, "hi"), (0x0980, 0x09FF, "bn"), (0x0A00, 0x0A7F, "pa"),
    (0x0A80, 0x0AFF, "gu"), (0x0B00, 0x0B7F, "or"), (0x0B80, 0x0BFF, "ta"),
    (0x0C00, 0x0C7F, "te"), (0x0C80, 0x0CFF, "kn"), (0x0D00, 0x0D7F, "ml"),
]

LANGUAGE_NAMES = {
    "en": "English", "hi": "Hindi", "or": "Odia", "bn": "Bengali",
    "ta": "Tamil", "te": "Telugu", "mr": "Marathi", "gu": "Gujarati",
    "kn": "Kannada", "ml": "Malayalam", "pa": "Punjabi",
}

STOPWORDS = {
    "a", "an", "the", "is", "are", "of", "in", "on", "to", "and", "or", "for",
    "with", "what", "how", "does", "do", "me", "my", "i", "it", "this", "that",
    "please", "explain", "about", "video", "videos", "youtube", "give", "show",
    "tell", "can", "you", "kya", "hai", "ka", "ki", "ke", "se", "mein",
}

CLICKBAIT_PATTERNS = [
    r"you won'?t believe",
    r"shocking",
    r"!!!+",
    r"\bgone wrong\b",
    r"\bmust watch\b.*!!",
]
