"""Custom lexer for Oracle PL/SQL procedural code (D-119, shared interface for Phase 18)."""

from __future__ import annotations

import re

from unsql.sql.lexers.base import BaseLexer, Token, TokenType

_PLSQL_KEYWORDS = {
    "ALL",
    "ALTER",
    "AND",
    "ANY",
    "AS",
    "ASC",
    "AUTONOMOUS_TRANSACTION",
    "BEGIN",
    "BODY",
    "BY",
    "CASE",
    "CHECK",
    "CLOSE",
    "COLLATE",
    "COLUMN",
    "COMMIT",
    "CONNECT",
    "CONSTANT",
    "CONSTRAINT",
    "CREATE",
    "CROSS",
    "CURRENT_USER",
    "CURSOR",
    "DECLARE",
    "DEFAULT",
    "DELETE",
    "DESC",
    "DISTINCT",
    "DROP",
    "ELSE",
    "ELSIF",
    "END",
    "EXCEPTION",
    "EXECUTE",
    "EXIT",
    "FETCH",
    "FOR",
    "FROM",
    "FUNCTION",
    "GOTO",
    "GRANT",
    "GROUP",
    "HAVING",
    "IF",
    "IMMEDIATE",
    "IN",
    "INDEX",
    "INNER",
    "INSERT",
    "INTERSECT",
    "INTO",
    "IS",
    "JOIN",
    "LEFT",
    "LIKE",
    "LOOP",
    "MINUS",
    "NOT",
    "NULL",
    "OF",
    "ON",
    "OPEN",
    "OR",
    "ORDER",
    "OTHERS",
    "OUT",
    "PACKAGE",
    "PRAGMA",
    "PRIMARY",
    "PROCEDURE",
    "RAISE",
    "RAW",
    "RECORD",
    "REF",
    "REFERENCES",
    "RETURN",
    "RETURNING",
    "REVOKE",
    "RIGHT",
    "ROLLBACK",
    "ROWID",
    "ROWNUM",
    "ROWTYPE",
    "SAVEPOINT",
    "SELECT",
    "SET",
    "START",
    "SUBTYPE",
    "TABLE",
    "THEN",
    "TO",
    "TRIGGER",
    "TYPE",
    "UNION",
    "UNIQUE",
    "UPDATE",
    "VALUES",
    "VIEW",
    "WHEN",
    "WHERE",
    "WHILE",
    "WITH",
}

_Q_QUOTE_OPEN = re.compile(r"[qQ]'([\[\(\{<#|!@$%^&*~_])")
_IDENT_PATTERN = re.compile(r"[a-zA-Z_][a-zA-Z0-9_#$]*")
_BIND_PATTERN = re.compile(r":[a-zA-Z_][a-zA-Z0-9_#$]*")
_NUM_PATTERN = re.compile(r"[0-9]+(?:\.[0-9]+)?")
_WS_PATTERN = re.compile(r"\s+")

_BRACKET_CLOSERS = {
    "[": "]",
    "{": "}",
    "(": ")",
    "<": ">",
}


class PLSQLLexer(BaseLexer):
    """Crash-free lexer for Oracle PL/SQL procedural code enforcing verbatim round-trip."""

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

            # 5. Oracle Q-Quote string literal: q'[...]' or Q'{...}'
            if (char in "qQ") and i + 2 < n and text[i + 1] == "'":
                q_match = _Q_QUOTE_OPEN.match(text, i)
                if q_match:
                    opener = q_match.group(1)
                    closer = _BRACKET_CLOSERS.get(opener, opener)
                    target = closer + "'"
                    end_idx = text.find(target, i + 3)
                    if end_idx == -1:
                        val = text[i:]
                        i = n
                    else:
                        val = text[i : end_idx + 2]
                        i = end_idx + 2
                    tokens.append(Token(TokenType.STRING_LITERAL, val, start, start + len(val)))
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

            # 7. Bind variable: :new, :old, :param
            if char == ":":
                bind_match = _BIND_PATTERN.match(text, i)
                if bind_match:
                    val = bind_match.group(0)
                    tokens.append(Token(TokenType.BIND_VARIABLE, val, start, start + len(val)))
                    i += len(val)
                    continue

                if i + 1 < n and text[i + 1] == "=":
                    tokens.append(Token(TokenType.OPERATOR, ":=", start, start + 2))
                    i += 2
                    continue

            # 8. Double-quoted identifier: "..."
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

            # 9. Numeric literal
            if char.isdigit():
                num_match = _NUM_PATTERN.match(text, i)
                val = num_match.group(0) if num_match else char
                tokens.append(Token(TokenType.NUMBER, val, start, start + len(val)))
                i += len(val)
                continue

            # 10. Identifiers / Keywords
            ident_match = _IDENT_PATTERN.match(text, i)
            if ident_match:
                val = ident_match.group(0)
                is_kw = val.upper() in _PLSQL_KEYWORDS
                ttype = TokenType.KEYWORD if is_kw else TokenType.IDENTIFIER
                tokens.append(Token(ttype, val, start, start + len(val)))
                i += len(val)
                continue

            # 11. Multi-character operators
            if i + 1 < n and text[i : i + 2] in ("!=", "<=", ">=", "<>", "||", "..", "=>"):
                val = text[i : i + 2]
                tokens.append(Token(TokenType.OPERATOR, val, start, start + 2))
                i += 2
                continue

            if char in "(),.[]:+-*/%<>^|&~":
                tokens.append(Token(TokenType.OPERATOR, char, start, start + 1))
                i += 1
                continue

            # 12. Fallback / Unknown
            tokens.append(Token(TokenType.UNKNOWN, char, start, start + 1))
            i += 1

        return tokens
