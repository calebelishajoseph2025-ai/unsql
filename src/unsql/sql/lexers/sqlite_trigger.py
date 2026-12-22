"""Custom lexer for SQLite trigger statements and procedural bodies (D-119)."""

from __future__ import annotations

import re

from unsql.sql.lexers.base import BaseLexer, Token, TokenType

_SQLITE_KEYWORDS = {
    "AFTER",
    "BEFORE",
    "BEGIN",
    "CASE",
    "CHECK",
    "COLLATE",
    "CONFLICT",
    "CONSTRAINT",
    "CREATE",
    "CURRENT",
    "CURRENT_DATE",
    "CURRENT_TIME",
    "CURRENT_TIMESTAMP",
    "DEFAULT",
    "DELETE",
    "DISTINCT",
    "EACH",
    "ELSE",
    "END",
    "EXISTS",
    "FAIL",
    "FOR",
    "FROM",
    "IF",
    "IGNORE",
    "IN",
    "INSERT",
    "INSTEAD",
    "INTO",
    "IS",
    "NOT",
    "NULL",
    "OF",
    "ON",
    "OR",
    "RAISE",
    "REPLACE",
    "RETURN",
    "ROLLBACK",
    "ROW",
    "SELECT",
    "SET",
    "TEMPORARY",
    "TEMP",
    "THEN",
    "TRIGGER",
    "UNION",
    "UPDATE",
    "VALUES",
    "VIEW",
    "WHEN",
    "WHERE",
    "WITH",
}

_IDENT_PATTERN = re.compile(r"[a-zA-Z_][a-zA-Z0-9_]*")
_NUM_PATTERN = re.compile(r"[0-9]+(?:\.[0-9]+)?")
_WS_PATTERN = re.compile(r"\s+")


class SQLiteTriggerLexer(BaseLexer):
    """Crash-free lexer for SQLite trigger statements enforcing verbatim round-trip."""

    def tokenize(self, text: str) -> list[Token]:  # noqa: PLR0912, PLR0915
        tokens: list[Token] = []
        i = 0
        n = len(text)

        while i < n:
            start = i
            char = text[i]

            # 1. Whitespace
            if char.isspace():
                m = _WS_PATTERN.match(text, i)
                val = m.group(0) if m else char
                tokens.append(Token(TokenType.WHITESPACE, val, start, start + len(val)))
                i += len(val)
                continue

            # 2. Semicolon
            if char == ";":
                tokens.append(Token(TokenType.SEMICOLON, ";", start, start + 1))
                i += 1
                continue

            # 3. Line comment: --
            if char == "-" and i + 1 < n and text[i + 1] == "-":
                end_idx = text.find("\n", i + 2)
                if end_idx == -1:
                    end_idx = n
                val = text[i:end_idx]
                tokens.append(Token(TokenType.COMMENT, val, start, start + len(val)))
                i = end_idx
                continue

            # 4. Block comment: /* ... */
            if char == "/" and i + 1 < n and text[i + 1] == "*":
                end_idx = text.find("*/", i + 2)
                if end_idx == -1:
                    val = text[i:]
                    i = n
                else:
                    val = text[i : end_idx + 2]
                    i = end_idx + 2
                tokens.append(Token(TokenType.COMMENT, val, start, start + len(val)))
                continue

            # 5. Single-quoted string: '...' (with '' escape)
            if char == "'":
                curr = i + 1
                while curr < n:
                    if text[curr] == "'":
                        if curr + 1 < n and text[curr + 1] == "'":
                            curr += 2
                        else:
                            curr += 1
                            break
                    else:
                        curr += 1
                val = text[i:curr]
                tokens.append(Token(TokenType.STRING_LITERAL, val, start, start + len(val)))
                i = curr
                continue

            # 6. Quoted identifiers: "..." or `...` or [...]
            if char in ('"', "`"):
                quote_char = char
                curr = i + 1
                while curr < n:
                    if text[curr] == quote_char:
                        if curr + 1 < n and text[curr + 1] == quote_char:
                            curr += 2
                        else:
                            curr += 1
                            break
                    else:
                        curr += 1
                val = text[i:curr]
                tokens.append(Token(TokenType.IDENTIFIER, val, start, start + len(val)))
                i = curr
                continue

            if char == "[":
                close_idx = text.find("]", i + 1)
                if close_idx == -1:
                    val = text[i:]
                    i = n
                else:
                    val = text[i : close_idx + 1]
                    i = close_idx + 1
                tokens.append(Token(TokenType.IDENTIFIER, val, start, start + len(val)))
                continue

            # 7. Numeric literal
            if char.isdigit():
                num_match = _NUM_PATTERN.match(text, i)
                val = num_match.group(0) if num_match else char
                tokens.append(Token(TokenType.NUMBER, val, start, start + len(val)))
                i += len(val)
                continue

            # 8. Identifiers / Keywords
            ident_match = _IDENT_PATTERN.match(text, i)
            if ident_match:
                val = ident_match.group(0)
                is_kw = val.upper() in _SQLITE_KEYWORDS
                ttype = TokenType.KEYWORD if is_kw else TokenType.IDENTIFIER
                tokens.append(Token(ttype, val, start, start + len(val)))
                i += len(val)
                continue

            # 9. Multi-character operators
            if i + 1 < n and text[i : i + 2] in ("!=", "<=", ">=", "<>", "==", "||", "<<", ">>"):
                val = text[i : i + 2]
                tokens.append(Token(TokenType.OPERATOR, val, start, start + 2))
                i += 2
                continue

            if char in "(),.:=+-*/%<>^|&~":
                tokens.append(Token(TokenType.OPERATOR, char, start, start + 1))
                i += 1
                continue

            # 10. Fallback / Unknown
            tokens.append(Token(TokenType.UNKNOWN, char, start, start + 1))
            i += 1

        return tokens
