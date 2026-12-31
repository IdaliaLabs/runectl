"""Tactic families: what kind of command is this?

Budgets are counted per family. A category's TOML `[tactic_families]` table is merged over
the shared defaults.
"""

from __future__ import annotations

from runectl.progress.signal import compiled

UNCLASSIFIED = "other"

# Ordered: the first match wins, so put specific families above generic ones.
DEFAULT_FAMILIES: tuple[tuple[str, str], ...] = (
    ("dirfuzz", r"\b(ffuf|gobuster|wfuzz|dirb|dirsearch|feroxbuster)\b"),
    ("sqli", r"\b(sqlmap)\b|UNION\s+SELECT|\bOR\s+1=1\b|SLEEP\("),
    ("crack", r"\b(john|hashcat|fcrackzip|hydra|steghide|zip2john)\b"),
    ("pcap-filter", r"\b(tshark|tcpdump|capinfos|editcap)\b"),
    ("disasm", r"\b(gdb|objdump|radare2|r2|ropgadget|checksec|nm|readelf|angr)\b"),
    ("decode", r"\b(base64|base32|xxd|rot13|zlib|gzip|b64decode|unhexlify|fromhex)\b"),
    ("stego", r"\b(zsteg|steghide|exiftool|binwalk|foremost|stegsolve|zbarimg)\b"),
    ("strings", r"\b(strings|grep|rg|awk|sed)\b"),
    ("recon", r"\b(curl|wget|whatweb|nmap|dig|host)\b"),
    ("script", r"\b(python3?|perl|ruby|node|sage)\b"),
    ("inspect", r"\b(ls|file|cat|head|tail|stat|find|xxd)\b"),
)


def classify(command: str, *, overrides: dict[str, str] | None = None) -> str:
    """Return the tactic family for a command; category overrides are checked first."""
    for name, pattern in list((overrides or {}).items()) + list(DEFAULT_FAMILIES):
        pattern_re = compiled(pattern)
        if pattern_re is not None and pattern_re.search(command):
            return name
    return UNCLASSIFIED
