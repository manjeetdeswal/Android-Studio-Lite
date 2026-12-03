"""Syntax highlighting rules (one regex pass per language)."""

import re


CODE_KEYWORDS = """abstract annotation as break by catch class companion const constructor continue
data do else enum extends false final finally for fun if implements import in init inline interface
internal is lateinit new null object open operator out override package private protected public
return sealed static super suspend switch this throw throws true try typealias val var vararg void
when where while"""
GRADLE_KEYWORDS = """plugins dependencies android defaultConfig buildTypes buildFeatures compileOptions
kotlinOptions kotlin repositories google mavenCentral implementation api compileOnly runtimeOnly
testImplementation androidTestImplementation debugImplementation kapt ksp id alias apply namespace
applicationId minSdk targetSdk compileSdk versionCode versionName release debug signingConfigs"""


def _kw(words):
    return r"\b(?:" + "|".join(sorted(set(words.split()), key=len, reverse=True)) + r")\b"


_NUMBER = r"\b(?:0[xX][0-9a-fA-F_]+|\d[\d_]*(?:\.\d+)?(?:[eE][+-]?\d+)?)[fFdDlLuU]*\b"
_DQ = r'"(?:\\.|[^"\\\n])*"?'
_SQ = r"'(?:\\.|[^'\\\n])*'?"


def _code_re(keywords):
    return re.compile("|".join([
        r"(?P<comment>//[^\n]*|/\*[\s\S]*?(?:\*/|\Z))",
        r'(?P<string>"""[\s\S]*?(?:"""|\Z)|' + _DQ + "|" + _SQ + ")",
        r"(?P<annotation>@[A-Za-z_]\w*)",
        r"(?P<number>" + _NUMBER + ")",
        r"(?P<keyword>" + _kw(keywords) + ")",
    ]))


CODE_RE = _code_re(CODE_KEYWORDS)
GRADLE_RE = _code_re(CODE_KEYWORDS + " " + GRADLE_KEYWORDS)
XML_RE = re.compile("|".join([
    r"(?P<comment><!--[\s\S]*?(?:-->|\Z))",
    r"(?P<xml_tag><\?xml|\?>|</?[\w.:-]+|/?>)",
    r"(?P<attr>\b[\w.:-]+(?=\s*=\s*[\"']))",
    r"(?P<string>\"[^\"\n]*\"|'[^'\n<>]*')",
]))
PROPS_RE = re.compile(
    r"(?P<comment>^[ \t]*[#!][^\n]*)|(?P<attr>^[ \t]*[^\s=:#!][^=:\n]*?(?=[ \t]*[=:]))", re.M)
TOML_RE = re.compile("|".join([
    r"(?P<comment>#[^\n]*)",
    r"(?P<xml_tag>^[ \t]*\[[^\]\n]*\])",
    r"(?P<string>" + _DQ + "|" + _SQ + ")",
    r"(?P<attr>(?:^[ \t]*|(?<=[{,])[ \t]*)[\w.\-]+(?=[ \t]*=))",
    r"(?P<number>" + _NUMBER + ")",
    r"(?P<keyword>\b(?:true|false)\b)",
]), re.M)
JSON_RE = re.compile("|".join([
    r'(?P<attr>"(?:\\.|[^"\\\n])*"(?=\s*:))',
    r"(?P<string>" + _DQ + ")",
    r"(?P<number>-?" + _NUMBER + ")",
    r"(?P<keyword>\b(?:true|false|null)\b)",
]))
LANGS = {
    ".kt": CODE_RE, ".java": CODE_RE, ".groovy": CODE_RE, ".aidl": CODE_RE,
    ".c": CODE_RE, ".cpp": CODE_RE, ".cc": CODE_RE, ".h": CODE_RE, ".hpp": CODE_RE,
    ".kts": GRADLE_RE, ".gradle": GRADLE_RE,
    ".xml": XML_RE, ".properties": PROPS_RE, ".pro": PROPS_RE, ".cfg": PROPS_RE,
    ".toml": TOML_RE, ".json": JSON_RE,
}
HIGHLIGHT_TAGS = ("comment", "string", "annotation", "number", "keyword", "xml_tag", "attr")
NL_RE = re.compile("\n")
LOGCAT_RE = re.compile(r"^\d\d-\d\d\s+\d\d:\d\d:\d\d\.\d+\s+\d+\s+\d+\s+([VDIWEF])\s")


# ----- editing helpers per language -----
WORD_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]{2,}")
PREFIX_RE = re.compile(r"[A-Za-z_][A-Za-z0-9_]*$")
LINE_COMMENT = {CODE_RE: "//", GRADLE_RE: "//", PROPS_RE: "#", TOML_RE: "#", XML_RE: ("<!--", "-->")}
COMPLETION_KEYWORDS = {
    CODE_RE: sorted(set(CODE_KEYWORDS.split())),
    GRADLE_RE: sorted(set((CODE_KEYWORDS + " " + GRADLE_KEYWORDS).split())),
}
BRACKET_LANGS = {CODE_RE, GRADLE_RE, JSON_RE, TOML_RE}
OPEN_BRACKETS = {"(": ")", "[": "]", "{": "}"}
CLOSE_BRACKETS = {v: k for k, v in OPEN_BRACKETS.items()}


def scan_brackets(s):
    """(offset, char) of every bracket in s that is outside strings and comments."""
    out, i, n = [], 0, len(s)
    while i < n:
        c = s[i]
        if c == '"' or c == "'":
            j = i + 1
            while j < n and s[j] != c and s[j] != "\n":
                j += 2 if s[j] == "\\" else 1
            i = j + 1
            continue
        if c == "/" and i + 1 < n and s[i + 1] == "/":
            j = s.find("\n", i)
            i = n if j < 0 else j
            continue
        if c == "/" and i + 1 < n and s[i + 1] == "*":
            j = s.find("*/", i + 2)
            i = n if j < 0 else j + 2
            continue
        if c in "()[]{}":
            out.append((i, c))
        i += 1
    return out


def match_bracket(chunk, forward):
    """Offset of the bracket matching chunk[0] (forward) or chunk[-1] (backward), or None."""
    brackets = scan_brackets(chunk)
    stack = []
    if forward:
        for off, c in brackets:
            if c in OPEN_BRACKETS:
                stack.append((off, c))
            elif stack and OPEN_BRACKETS[stack[-1][1]] == c:
                start = stack.pop()
                if start[0] == 0:
                    return off
            else:
                return None
    else:
        last = len(chunk) - 1
        for off, c in reversed(brackets):
            if c in CLOSE_BRACKETS:
                stack.append((off, c))
            elif stack and CLOSE_BRACKETS[stack[-1][1]] == c:
                end = stack.pop()
                if end[0] == last:
                    return off
            else:
                return None
    return None
