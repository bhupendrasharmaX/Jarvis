"""Screen text at persistent user-content boundaries, before SQL and embeddings."""

import re
import unicodedata

from ai.providers import AIError

_CREDENTIAL = re.compile(
    r"\b(?:password|passwd|passphrase|pwd|api[ _-]?key|access[ _-]?token|refresh[ _-]?token|"
    r"client[ _-]?secret|secret[ _-]?key|bearer|authorization|private[ _-]?key)\b"
    r"|(?:sk-(?:proj-)?|[sr]k_live_|glpat-|pypi-|npm_|gh[pousr]_|github_pat_|"
    r"xox[bpars]-|AKIA|ASIA|AIza)[\w-]{8,}"
    r"|-----BEGIN [A-Z ]*PRIVATE KEY-----|\w+://[^\s/@:]+:[^\s/@]+@"
    r"|\beyJ[\w-]+\.[\w-]+\.[\w-]+|\b[A-Fa-f0-9]{40,}\b"
    r"|(?:[A-Za-z0-9_-]+_)?(?:API_KEY|PASSWORD|SECRET|TOKEN)\s*[:=]",
    re.IGNORECASE,
)


def sensitive(value: str) -> bool:
    return bool(_CREDENTIAL.search(unicodedata.normalize("NFKC", value)))


def check_memory(*values: str) -> None:
    if any(sensitive(value) for value in values):
        raise AIError("Remove credential-related text before saving memory.")


def retained(value: str) -> str:
    return "[Credential-related text omitted]" if sensitive(value) else value


def retained_turn(prompt: str, reply: str) -> tuple[str, str]:
    if sensitive(prompt) or sensitive(reply):
        omitted = "[Sensitive turn omitted]"
        return omitted, omitted
    return prompt, reply
