import re
from texthumanize import humanize


def apply_deterministic_humanizer(md_text: str) -> str:
    """
    Offline deterministic pass: removes AI formatting tells (em-dashes, Bold-Label: bullets)
    and applies texthumanize to prose and list items while keeping code, tables, and images intact.
    """
    # Strip em-dashes and en-dashes outside code fences
    md_text = md_text.replace(" — ", ", ").replace("—", ", ").replace(" – ", "-")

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

        try:
            parts = re.split(r"(`[^`]+`)", cleaned_block)
            rebuilt = [
                part if part.startswith("`") else humanize(part, lang="en", intensity=0.2)
                for part in parts
            ]
            out_blocks.append("".join(rebuilt))
        except Exception:
            out_blocks.append(cleaned_block)

    return "\n\n".join(out_blocks)
