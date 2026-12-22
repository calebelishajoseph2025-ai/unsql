"""Custom procedural language lexers (D-119)."""

from __future__ import annotations

from unsql.sql.lexers.base import BaseLexer, Token, TokenType
from unsql.sql.lexers.plpgsql import PLpgSQLLexer
from unsql.sql.lexers.plsql import PLSQLLexer
from unsql.sql.lexers.sqlite_trigger import SQLiteTriggerLexer

__all__ = [
    "BaseLexer",
    "PLSQLLexer",
    "PLpgSQLLexer",
    "SQLiteTriggerLexer",
    "Token",
    "TokenType",
]
