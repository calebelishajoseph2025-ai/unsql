"""Result monad and execution outcome enumerations (D-13)."""

from __future__ import annotations

from abc import ABC, abstractmethod
from enum import StrEnum
from typing import Generic, TypeVar

T_co = TypeVar("T_co", covariant=True)
E_co = TypeVar("E_co", covariant=True)


class ExecutionOutcome(StrEnum):
    """Four canonical execution terminal outcomes."""

    SUCCESS = "Success"
    FAILED = "Failed"
    CANCELLED = "Cancelled"
    UNKNOWN = "Unknown"

    @property
    def is_terminal(self) -> bool:
        """All execution outcomes are terminal states."""
        return True

    @property
    def is_successful(self) -> bool:
        """Whether the execution completed with confirmed success."""
        return self == ExecutionOutcome.SUCCESS

    @property
    def is_cancelled(self) -> bool:
        """Whether the execution was cleanly interrupted or cancelled."""
        return self == ExecutionOutcome.CANCELLED

    @property
    def is_indeterminate(self) -> bool:
        """Whether execution outcome is unobserved or unknown (requires human review)."""
        return self == ExecutionOutcome.UNKNOWN


class Result(ABC, Generic[T_co, E_co]):
    """Generic Result monad for explicit error propagation."""

    @property
    @abstractmethod
    def is_ok(self) -> bool:
        """Return True if result represents a success value."""
        ...

    @property
    @abstractmethod
    def is_err(self) -> bool:
        """Return True if result represents an error value."""
        ...

    @abstractmethod
    def unwrap(self) -> T_co:
        """Return contained value or raise ValueError if result is Failure."""
        ...

    @property
    @abstractmethod
    def value(self) -> T_co | None:
        """Return value if Success, else None."""
        ...

    @property
    @abstractmethod
    def error(self) -> E_co | None:
        """Return error if Failure, else None."""
        ...


class Success(Result[T_co, E_co], Generic[T_co, E_co]):
    """Successful computation carrying value of type T."""

    __slots__ = ("_value",)

    def __init__(self, value: T_co) -> None:
        self._value = value

    @property
    def is_ok(self) -> bool:
        return True

    @property
    def is_err(self) -> bool:
        return False

    def unwrap(self) -> T_co:
        return self._value

    @property
    def value(self) -> T_co:
        return self._value

    @property
    def error(self) -> None:
        return None

    def __repr__(self) -> str:
        return f"Success({self._value!r})"

    def __eq__(self, other: object) -> bool:
        if isinstance(other, Success):
            return bool(self._value == other._value)
        return False

    def __hash__(self) -> int:
        return hash(("Success", self._value))


class Failure(Result[T_co, E_co], Generic[T_co, E_co]):
    """Failed computation carrying error of type E."""

    __slots__ = ("_error",)

    def __init__(self, error: E_co) -> None:
        self._error = error

    @property
    def is_ok(self) -> bool:
        return False

    @property
    def is_err(self) -> bool:
        return True

    def unwrap(self) -> T_co:
        raise ValueError(f"Called unwrap on Failure: {self._error}")

    @property
    def value(self) -> None:
        return None

    @property
    def error(self) -> E_co:
        return self._error

    def __repr__(self) -> str:
        return f"Failure({self._error!r})"

    def __eq__(self, other: object) -> bool:
        if isinstance(other, Failure):
            return bool(self._error == other._error)
        return False

    def __hash__(self) -> int:
        return hash(("Failure", self._error))
