"""Base classes and token representations for custom procedural lexers (D-119)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from enum import StrEnum


class TokenType(StrEnum):
    """Categorized token types for procedural database languages."""

    KEYWORD = "keyword"
    IDENTIFIER = "identifier"
    STRING_LITERAL = "string_literal"
    DOLLAR_QUOTED_STRING = "dollar_quoted_string"
    COMMENT = "comment"
    SEMICOLON = "semicolon"
    DELIMITER = "delimiter"
    OPERATOR = "operator"
    WHITESPACE = "whitespace"
    BIND_VARIABLE = "bind_variable"
    NUMBER = "number"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class Token:
    """Immutable representation of a lexical token with source span."""

    token_type: TokenType
    value: str
    start: int
    end: int

    def __post_init__(self) -> None:
        if self.end < self.start:
            raise ValueError(f"Invalid token span: start={self.start}, end={self.end}")


class BaseLexer(ABC):
    """Abstract base lexer guaranteeing crash-free tokenization and verbatim text reconstruction."""

    @abstractmethod
    def tokenize(self, text: str) -> list[Token]:
        """Scan input string into a list of Tokens.

        Invariant:
            "".join(t.value for t in tokenize(text)) == text
            Must never raise an unhandled exception on arbitrary input.
        """
