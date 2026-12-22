"""Custom lexer for PostgreSQL PL/pgSQL procedural code (D-119)."""

from __future__ import annotations

import re

from unsql.sql.lexers.base import BaseLexer, Token, TokenType

_PLPGSQL_KEYWORDS = {
    "ALL",
    "ALTER",
    "ANALYZE",
    "AND",
    "ANY",
    "AS",
    "ASC",
    "BEGIN",
    "BY",
    "CALL",
    "CASE",
    "CAST",
    "CHECK",
    "COLLATE",
    "COLUMN",
    "COMMIT",
    "CONSTRAINT",
    "CREATE",
    "CROSS",
    "CURRENT_DATE",
    "CURRENT_TIME",
    "CURRENT_TIMESTAMP",
    "CURRENT_USER",
    "CURSOR",
    "DATABASE",
    "DECLARE",
    "DEFAULT",
    "DELETE",
    "DESC",
    "DISTINCT",
    "DO",
    "DROP",
    "ELSE",
    "ELSIF",
    "END",
    "EXCEPTION",
    "EXECUTE",
    "EXISTS",
    "EXIT",
    "FETCH",
    "FOR",
    "FOREIGN",
    "FROM",
    "FULL",
    "FUNCTION",
    "GRANT",
    "GROUP",
    "HAVING",
    "IF",
    "IN",
    "INDEX",
    "INNER",
    "INSERT",
    "INTERSECT",
    "INTO",
    "IS",
    "JOIN",
    "LANGUAGE",
    "LEFT",
    "LIKE",
    "LIMIT",
    "LOOP",
    "NOT",
    "NULL",
    "ON",
    "OR",
    "ORDER",
    "OUTER",
    "PERFORM",
    "PLPGSQL",
    "PRIMARY",
    "PROCEDURE",
    "RAISE",
    "REFERENCES",
    "RETURN",
    "RETURNS",
    "REVOKE",
    "RIGHT",
    "ROLLBACK",
    "ROW",
    "SELECT",
    "SET",
    "TABLE",
    "THEN",
    "TO",
    "TRIGGER",
    "UNION",
    "UNIQUE",
    "UPDATE",
    "VALUES",
    "VIEW",
    "WHEN",
    "WHERE",
    "WHILE",
    "WINDOW",
    "WITH",
}

_DOLLAR_TAG_PATTERN = re.compile(r"\$(?:[a-zA-Z_][a-zA-Z0-9_]*)?\$")
_IDENT_PATTERN = re.compile(r"[a-zA-Z_][a-zA-Z0-9_]*")
_NUM_PATTERN = re.compile(r"[0-9]+(?:\.[0-9]+)?")
_WS_PATTERN = re.compile(r"\s+")
_BIND_PATTERN = re.compile(r"\$[0-9]+")


class PLpgSQLLexer(BaseLexer):
    """Crash-free lexer for PostgreSQL procedural code enforcing verbatim round-trip."""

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

            # 4. Block comment: /* ... */ (supports nested block comments)
            if char == "/" and i + 1 < n and text[i + 1] == "*":
                depth = 1
                curr = i + 2
                while curr < n and depth > 0:
                    if curr + 1 < n and text[curr] == "/" and text[curr + 1] == "*":
                        depth += 1
                        curr += 2
                    elif curr + 1 < n and text[curr] == "*" and text[curr + 1] == "/":
                        depth -= 1
                        curr += 2
                    else:
                        curr += 1
                val = text[i:curr]
                tokens.append(Token(TokenType.COMMENT, val, start, start + len(val)))
                i = curr
                continue

            # 5. Dollar-quoted string: $tag$ ... $tag$
            if char == "$":
                dollar_match = _DOLLAR_TAG_PATTERN.match(text, i)
                if dollar_match:
                    tag = dollar_match.group(0)
                    close_idx = text.find(tag, i + len(tag))
                    if close_idx != -1:
                        val = text[i : close_idx + len(tag)]
                        i = close_idx + len(tag)
                    else:
                        val = text[i:]
                        i = n
                    tokens.append(
                        Token(TokenType.DOLLAR_QUOTED_STRING, val, start, start + len(val))
                    )
                    continue

                # Bind variable: $1, $2, etc.
                bind_match = _BIND_PATTERN.match(text, i)
                if bind_match:
                    val = bind_match.group(0)
                    tokens.append(Token(TokenType.BIND_VARIABLE, val, start, start + len(val)))
                    i += len(val)
                    continue

            # 6. Single-quoted string: '...' (with '' escape)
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

            # 7. Double-quoted identifier: "..."
            if char == '"':
                curr = i + 1
                while curr < n:
                    if text[curr] == '"':
                        if curr + 1 < n and text[curr + 1] == '"':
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

            # 8. Numeric literal
            if char.isdigit():
                num_match = _NUM_PATTERN.match(text, i)
                val = num_match.group(0) if num_match else char
                tokens.append(Token(TokenType.NUMBER, val, start, start + len(val)))
                i += len(val)
                continue

            # 9. Identifiers / Keywords
            ident_match = _IDENT_PATTERN.match(text, i)
            if ident_match:
                val = ident_match.group(0)
                is_kw = val.upper() in _PLPGSQL_KEYWORDS
                ttype = TokenType.KEYWORD if is_kw else TokenType.IDENTIFIER
                tokens.append(Token(ttype, val, start, start + len(val)))
                i += len(val)
                continue

            # 10. Multi-char operators or single chars
            if i + 1 < n and text[i : i + 2] in (":=", "!=", "<=", ">=", "<>", "||"):
                val = text[i : i + 2]
                tokens.append(Token(TokenType.OPERATOR, val, start, start + 2))
                i += 2
                continue

            if char in "(),.[]:=+-*/%<>^|&~":
                tokens.append(Token(TokenType.OPERATOR, char, start, start + 1))
                i += 1
                continue

            # 11. Fallback / Unknown
            tokens.append(Token(TokenType.UNKNOWN, char, start, start + 1))
            i += 1

        return tokens
