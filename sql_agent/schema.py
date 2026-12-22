"""Read the database schema and find the tables relevant to a question.

The full schema has more than 60 tables. Sending all of it costs tokens and
distracts the model, so we rank tables with BM25 (keyword search), then add the
tables that the matching business notes mention and those needed for joins.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path

import sqlglot
from sqlglot import exp

from .db import connect

BUSINESS_NOTES = (Path(__file__).parent / "business_notes.md").read_text(encoding="utf-8")
SCHEMAS = ["sales", "production", "person", "humanresources", "purchasing"]
SKIPPED_COLUMNS = {"rowguid", "modifieddate"}
STOPWORDS = set("a an and are as at be by did do does each for from had has have how i in is it its list many me "
                "most much of on or our per show than that the their them there these this to was we were what when "
                "which who whose with give get find all name information table column key foreign primary lookup".split())

# has_*_privilege keeps out everything the agent's user is not allowed to read.
COLUMNS_SQL = """
SELECT n.nspname || '.' || c.relname, a.attname, format_type(a.atttypid, NULL),
       COALESCE(obj_description(c.oid), ''), COALESCE(col_description(c.oid, a.attnum), '')
FROM pg_class c
JOIN pg_namespace n ON n.oid = c.relnamespace
JOIN pg_attribute a ON a.attrelid = c.oid AND a.attnum > 0 AND NOT a.attisdropped
WHERE c.relkind = 'r' AND n.nspname = ANY(%s) AND has_column_privilege(c.oid, a.attnum, 'SELECT')
ORDER BY 1, a.attnum
"""
FOREIGN_KEYS_SQL = """
SELECT con.conrelid::regclass::text, a.attname, con.confrelid::regclass::text, fa.attname
FROM pg_constraint con
JOIN pg_attribute a ON a.attrelid = con.conrelid AND a.attnum = con.conkey[1]
JOIN pg_attribute fa ON fa.attrelid = con.confrelid AND fa.attnum = con.confkey[1]
WHERE con.contype = 'f' AND cardinality(con.conkey) = 1
"""
# Every column pair of every foreign key, including multi-column keys.
KEY_LINKS_SQL = """
SELECT con.conrelid::regclass::text || '.' || a.attname, con.confrelid::regclass::text || '.' || fa.attname
FROM pg_constraint con
CROSS JOIN LATERAL unnest(con.conkey, con.confkey) AS k(col, fcol)
JOIN pg_attribute a ON a.attrelid = con.conrelid AND a.attnum = k.col
JOIN pg_attribute fa ON fa.attrelid = con.confrelid AND fa.attnum = k.fcol
WHERE con.contype = 'f'
"""


@dataclass
class Table:
    name: str
    comment: str
    columns: list[tuple[str, str, str]] = field(default_factory=list)   # name, type, comment
    foreign_keys: dict[str, str] = field(default_factory=dict)          # column -> schema.table.column

    def to_prompt(self) -> str:
        lines = [f"TABLE {self.name}  -- {self.comment}"]
        for name, type_, _ in self.columns:
            if name in SKIPPED_COLUMNS:
                continue
            target = f" -> {self.foreign_keys[name]}" if name in self.foreign_keys else ""
            lines.append(f"  {name} {type_.replace('character varying', 'text').replace(' without time zone', '')}{target}")
        return "\n".join(lines)

    def to_document(self) -> str:
        short_name = self.name.split(".")[1]
        return " ".join([short_name] * 3 + [self.comment] * 2 + [f"{n} {c}" for n, _, c in self.columns
                                                                  if n not in SKIPPED_COLUMNS])


def tokenize(text: str) -> list[str]:
    words = re.findall(r"[a-z]+", text.lower())
    stem = lambda w: w[:-3] + "y" if w.endswith("ies") else w[:-1] if w.endswith("s") and not w.endswith("ss") else w
    return [stem(w) for w in words if w not in STOPWORDS and len(w) > 1]


class SchemaIndex:
    def __init__(self, tables: dict[str, Table], notes: str = BUSINESS_NOTES,
                 key_links: list[tuple[str, str]] | None = None):
        self.tables = tables
        self._links: dict[str, set[str]] = {}
        for column, target in key_links or []:
            self._links.setdefault(column, set()).add(target)
        self._notes = [(set(tokenize(line)), re.findall(r"[a-z]+\.[a-z]+", line)) for line in notes.splitlines()]
        self._docs = {name: Counter(tokenize(t.to_document())) for name, t in tables.items()}
        self._avg_len = sum(sum(d.values()) for d in self._docs.values()) / max(len(self._docs), 1)
        self._doc_freq = Counter(word for doc in self._docs.values() for word in doc)

    @classmethod
    def from_database(cls, notes: str = BUSINESS_NOTES) -> "SchemaIndex":
        tables: dict[str, Table] = {}
        with connect() as conn:
            for table, column, type_, table_comment, column_comment in conn.execute(COLUMNS_SQL, [SCHEMAS]):
                tables.setdefault(table, Table(table, table_comment)).columns.append((column, type_, column_comment))
            for table, column, target, target_column in conn.execute(FOREIGN_KEYS_SQL):
                if table in tables and target in tables:
                    tables[table].foreign_keys[column] = f"{target}.{target_column}"
            key_links = conn.execute(KEY_LINKS_SQL).fetchall()
        return cls(tables, notes, key_links)

    def _bm25(self, words: list[str], name: str, k1: float = 1.5, b: float = 0.75) -> float:
        doc, n = self._docs[name], len(self._docs)
        length = sum(doc.values())
        score = 0.0
        for word in set(words):
            tf, df = doc[word], self._doc_freq[word]
            if tf:
                idf = math.log(1 + (n - df + 0.5) / (df + 0.5))
                score += idf * tf * (k1 + 1) / (tf + k1 * (1 - b + b * length / self._avg_len))
        return score

    def _neighbors(self, name: str) -> set[str]:
        out = {target.rsplit(".", 1)[0] for target in self.tables[name].foreign_keys.values()}
        incoming = {t.name for t in self.tables.values()
                    if any(target.rsplit(".", 1)[0] == name for target in t.foreign_keys.values())}
        return (out | incoming) - {name}

    def _tables_from_notes(self, words: list[str], top_k: int = 2) -> list[str]:
        """Tables mentioned in the notes that share most words with the question.

        Finds what table names cannot: nothing in the schema is called "revenue".
        """
        matches = [(len(note_words & set(words)), names) for note_words, names in self._notes]
        matches = sorted((m for m in matches if m[0]), key=lambda m: -m[0])[:top_k]
        # "sales.salesorderheader.subtotal" also matches as schema.table, so keep known tables only
        return [name for _, names in matches for name in names if name in self.tables]

    def search(self, question: str, top_k: int = 6) -> list[str]:
        """Best tables for a question, plus those from the notes and those that connect two of them."""
        words = tokenize(question)
        scores = {name: self._bm25(words, name) for name in self.tables}
        best = [n for n in sorted(scores, key=lambda n: (-scores[n], n)) if scores[n] > 0][:top_k]
        bridges = []
        for i, a in enumerate(best[:4]):
            for b in best[i + 1:4]:
                if b not in self._neighbors(a):
                    shared = self._neighbors(a) & self._neighbors(b) - set(best)
                    bridges += sorted(shared, key=lambda n: (-scores[n], n))[:1]
        return list(dict.fromkeys(best + bridges + self._tables_from_notes(words)))

    def to_prompt(self, names: list[str]) -> str:
        return "\n\n".join(self.tables[n].to_prompt() for n in names)

    # ---------- Join check ----------

    def _key_roots(self, column: str, seen: frozenset = frozenset()) -> set[str]:
        """The key a column ultimately points to, following foreign keys to the end.

        sales.store.salespersonid -> sales.salesperson -> humanresources.employee
        -> person.person -> person.businessentity.businessentityid
        """
        targets = self._links.get(column, set()) - seen
        if not targets:
            return {column}
        return set().union(*(self._key_roots(t, seen | {column}) for t in targets))

    def join_problems(self, sql: str) -> list[str]:
        """Joins that compare two different kinds of id, like a product id with a subcategory id.

        Both columns must point, through foreign keys, to the same key. Only id columns
        on known tables are checked, so joins on names or computed values are left alone.
        """
        tree = sqlglot.parse_one(sql, read="postgres")
        aliases = {t.alias_or_name.lower(): f"{t.db}.{t.name}".lower() for t in tree.find_all(exp.Table) if t.db}

        def full_name(column: exp.Column) -> str | None:
            table = f"{column.db}.{column.table}".lower() if column.db else aliases.get(column.table.lower())
            if table in self.tables and column.name.lower().endswith("id"):
                return f"{table}.{column.name.lower()}"
            return None

        problems = []
        for eq in tree.find_all(exp.EQ):
            if not (isinstance(eq.left, exp.Column) and isinstance(eq.right, exp.Column)):
                continue
            a, b = full_name(eq.left), full_name(eq.right)
            if a and b and not self._key_roots(a) & self._key_roots(b):
                problems.append(f"{a} = {b}")
        return problems
