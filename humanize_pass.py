import re
from texthumanize import humanize


def apply_deterministic_humanizer(md_text: str) -> str:
    """
    Offline deterministic pass: removes AI formatting tells (em-dashes, Bold-Label: bullets)
    and applies texthumanize to prose and list items while keeping code, tables, and images intact.
    """
    # Strip em-dashes and en-dashes outside code fences
    md_text = md_text.replace(" — ", ", ").replace("—", ", ").replace(" – ", "-")

    # Deterministic anti-slop patterns
    filler_openers = re.compile(
        r"(?im)^(?:furthermore|moreover|additionally|crucially|ultimately|notably|importantly|in conclusion|it is worth noting that|at its core|when it comes to [^,]+),\s*"
    )
    slop_phrases = [
        (re.compile(r"\b(?:is|are)\s+an?\s+[^.,;]+,\s+not\s+a\s+(?:magic|silver)\s+bullet\b", re.I), "has clear architectural limits"),
        (re.compile(r"\bnot\s+a\s+(?:magic|silver)\s+bullet\b", re.I), "no universal fix"),
        (re.compile(r"\bgame[- ]changer\b", re.I), "major shift"),
        (re.compile(r"\bparadigm\s+shift\b", re.I), "architectural change"),
        (re.compile(r"\bdelve\s+into\b", re.I), "examine"),
        (re.compile(r"\btapestry\s+of\b", re.I), "mix of"),
    ]

    blocks = md_text.split("\n\n")
    out_blocks: list[str] = []

    for block in blocks:
        stripped = block.strip()
        if not stripped:
            continue

        # Keep code fences, headings, tables, rules, images, blockquotes, and standalone links untouched
        if (
            stripped.startswith(("```", "#", "|", "---", "***", "![", ">"))
            or re.match(r"^\[[^\]]+\]\([^)]+\)$", stripped)
        ):
            out_blocks.append(block)
            continue

        # Strip "**Bold Label:** " AI bullet formatting on list blocks
        cleaned_block = re.sub(r"(?m)^([-*]\s+)\*\*([^*]+):\*\*\s*", r"\1\2: ", block)
        cleaned_block = filler_openers.sub(lambda m: "", cleaned_block)
        if cleaned_block and cleaned_block[0].islower():
            cleaned_block = cleaned_block[0].upper() + cleaned_block[1:]

        for pat, repl in slop_phrases:
            cleaned_block = pat.sub(repl, cleaned_block)

        try:
            parts = re.split(r"(`[^`]+`)", cleaned_block)
            rebuilt = [
                part if part.startswith("`") else humanize(part, lang="en", intensity=0.1)
                for part in parts
            ]
            out_blocks.append("".join(rebuilt))
        except Exception:
            out_blocks.append(cleaned_block)

    return "\n\n".join(out_blocks)

