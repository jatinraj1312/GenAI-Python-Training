from dataclasses import dataclass, field, fields


@dataclass(frozen=True)
class Employee:
    employee_id: str
    name: str
    department: str
    role: str
    joining_date: str
    manager: str


FIELDS = tuple(f.name for f in fields(Employee))


class InputError(ValueError):
    """A corrective message safe to display to the uploader."""


@dataclass
class Row:
    number: int
    values: dict[str, str]
    errors: dict[str, str] = field(default_factory=dict)
    duplicate: bool = False
    recipient: str = ""
    email_error: str = ""
    fingerprint: str = ""
    id_error: str = ""
    type_warnings: dict[str,str] = field(default_factory=dict)

    def employee(self) -> Employee:
        if self.errors or self.duplicate:
            raise ValueError("An invalid row cannot become an employee.")
        return Employee(**self.values)


@dataclass
class Validation:
    rows: list[Row]
    blank: int
    warnings: list[str]

    @property
    def eligible(self) -> list[Row]:
        return [r for r in self.rows if not r.errors and not r.duplicate]

    def report(self) -> dict:
        valid = len(self.eligible)
        return {
            "status": "no eligible rows" if not valid else
                      "needs corrections" if valid < len(self.rows) else "valid",
            "total_records": len(self.rows), "valid_records": valid,
            "invalid_records": len(self.rows) - valid,
            "duplicate_records": sum(r.duplicate for r in self.rows),
            "blank_rows_skipped": self.blank, "warnings": self.warnings,
            "errors": [{"row": r.number, "fields": r.errors} for r in self.rows if r.errors],
        }

    def serialize(self) -> dict:
        # Field values and messages are strings; copy the mutable containers, not each leaf.
        return {
            "rows": [{"number": r.number, "values": r.values.copy(), "errors": r.errors.copy(),
                      "duplicate": r.duplicate, "recipient": r.recipient, "email_error": r.email_error,
                      "fingerprint": r.fingerprint, "id_error": r.id_error,
                      "type_warnings":r.type_warnings.copy()} for r in self.rows],
            "blank": self.blank, "warnings": self.warnings.copy(),
        }

    @classmethod
    def restore(cls, data: dict) -> "Validation":
        return cls([Row(**r) for r in data["rows"]], data["blank"], data["warnings"])
