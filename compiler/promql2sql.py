import re
import sys

LOOKBACK_MS = 300_000
UNITS = {"ms": 1, "s": 1000, "m": 60_000, "h": 3_600_000, "d": 86_400_000, "w": 604_800_000, "y": 31_536_000_000}
AGGS = {"sum", "avg", "min", "max", "count"}
RANGE_FUNCS = {"rate", "irate", "increase", "delta", "avg_over_time", "sum_over_time", "min_over_time",
               "max_over_time", "count_over_time", "last_over_time", "predict_linear"}
INSTANT_FUNCS = {"abs", "ceil", "floor", "clamp_min", "clamp_max"}
CMP = {"==", "!=", ">", "<", ">=", "<="}
ARITH = {"+", "-", "*", "/"}
PREC = {"==": 1, "!=": 1, ">": 1, "<": 1, ">=": 1, "<=": 1, "+": 2, "-": 2, "*": 3, "/": 3}
TOKEN = re.compile(r"""\s*(?:
    (?P<dur>(?:\d+(?:ms|s|m|h|d|w|y))+)(?![A-Za-z0-9_])
  | (?P<num>(?:\d+\.?\d*(?:[eE][+-]?\d+)?|\.\d+))
  | (?P<str>"(?:[^"\\]|\\.)*"|'(?:[^'\\]|\\.)*')
  | (?P<id>[A-Za-z_:][A-Za-z0-9_:]*)
  | (?P<op>=~|!~|==|!=|>=|<=|[-+*/%^(){}\[\],=<>])
)""", re.X)


class Unsupported(Exception):
    pass


def duration_ms(text):
    return sum(int(n) * UNITS[u] for n, u in re.findall(r"(\d+)(ms|s|m|h|d|w|y)", text))


def tokenize(src):
    out, pos = [], 0
    src = src.strip()
    while pos < len(src):
        m = TOKEN.match(src, pos)
        if not m or m.end() == pos:
            raise Unsupported(f"cannot tokenize at: {src[pos:pos + 20]!r}")
        kind = m.lastgroup
        out.append((kind, m.group(kind)))
        pos = m.end()
    out.append(("end", ""))
    return out


class Parser:
    def __init__(self, src):
        self.toks = tokenize(src)
        self.i = 0

    def peek(self):
        return self.toks[self.i]

    def take(self, value=None):
        kind, text = self.toks[self.i]
        if value is not None and text != value:
            raise Unsupported(f"expected {value!r}, found {text!r}")
        self.i += 1
        return kind, text

    def parse(self):
        node = self.expr(0)
        if self.peek()[0] != "end":
            raise Unsupported(f"unexpected token {self.peek()[1]!r}")
        return node

    def expr(self, min_prec):
        left = self.unary()
        while True:
            kind, text = self.peek()
            if kind == "id" and text in ("and", "or", "unless"):
                raise Unsupported(f"set operator {text}")
            if text in ("%", "^"):
                raise Unsupported(f"operator {text}")
            if kind != "op" or text not in PREC or PREC[text] < min_prec:
                return left
            self.take()
            mod = {"bool": False, "on": None, "ignoring": None}
            while self.peek()[0] == "id" and self.peek()[1] in ("bool", "on", "ignoring", "group_left", "group_right"):
                word = self.take()[1]
                if word == "bool":
                    raise Unsupported("bool modifier")
                if word in ("group_left", "group_right"):
                    raise Unsupported("many-to-one matching")
                mod[word] = self.label_list()
            right = self.expr(PREC[text] + 1)
            left = ("bin", text, left, right, mod["on"], mod["ignoring"])

    def unary(self):
        kind, text = self.peek()
        if kind == "op" and text == "-":
            self.take()
            return ("bin", "*", ("num", -1.0), self.unary(), None, None)
        if kind == "op" and text == "+":
            self.take()
            return self.unary()
        return self.postfix(self.primary())

    def postfix(self, node):
        while True:
            kind, text = self.peek()
            if kind == "op" and text == "[":
                self.take()
                dkind, dtext = self.take()
                if dkind not in ("dur", "num"):
                    raise Unsupported("range")
                if self.peek()[1] != "]":
                    raise Unsupported("subquery")
                self.take("]")
                if node[0] != "sel":
                    raise Unsupported("subquery")
                ms = duration_ms(dtext) if dkind == "dur" else int(float(dtext) * 1000)
                node = ("sel", node[1], node[2], ms)
            elif kind == "id" and text in ("offset", "@"):
                raise Unsupported("offset modifier")
            else:
                return node

    def label_list(self):
        self.take("(")
        names = []
        while self.peek()[1] != ")":
            names.append(self.take()[1])
            if self.peek()[1] == ",":
                self.take()
        self.take(")")
        return names

    def matchers(self):
        self.take("{")
        out = []
        while self.peek()[1] != "}":
            name = self.take()[1]
            op = self.take()[1]
            if op not in ("=", "!=", "=~", "!~"):
                raise Unsupported(f"matcher {op}")
            value = self.take()[1]
            out.append((name, op, bytes(value[1:-1], "utf-8").decode("unicode_escape")))
            if self.peek()[1] == ",":
                self.take()
        self.take("}")
        return out

    def primary(self):
        kind, text = self.take()
        if kind == "num":
            return ("num", float(text))
        if kind == "dur":
            return ("num", duration_ms(text) / 1000.0)
        if kind == "op" and text == "(":
            node = self.expr(0)
            self.take(")")
            return node
        if kind == "op" and text == "{":
            raise Unsupported("selector without metric name")
        if kind != "id":
            raise Unsupported(f"unexpected token {text!r}")
        if text in AGGS:
            by = without = None
            if self.peek()[1] in ("by", "without"):
                word = self.take()[1]
                names = self.label_list()
                by, without = (names, None) if word == "by" else (None, names)
            self.take("(")
            arg = self.expr(0)
            if self.peek()[1] == ",":
                raise Unsupported(f"aggregation parameter for {text}")
            self.take(")")
            if self.peek()[1] in ("by", "without"):
                word = self.take()[1]
                names = self.label_list()
                by, without = (names, None) if word == "by" else (None, names)
            return ("agg", text, arg, by, without)
        if self.peek()[1] == "(":
            if text not in RANGE_FUNCS and text not in INSTANT_FUNCS:
                raise Unsupported(f"function {text}")
            self.take("(")
            args = []
            while self.peek()[1] != ")":
                args.append(self.expr(0))
                if self.peek()[1] == ",":
                    self.take()
            self.take(")")
            return ("call", text, args)
        ms = self.matchers() if self.peek()[1] == "{" else []
        return ("sel", text, ms, None)


class Compiler:
    def __init__(self, catalog, dialect="sqlite", label_map=None, drop_labels=("job",)):
        self.catalog = catalog
        self.dialect = dialect
        self.label_map = label_map or {}
        self.drop = set(drop_labels)
        self.t = ":t" if dialect == "sqlite" else "$t"

    def compile(self, promql):
        self.ctes, self.n, self.needs = [], 0, []
        node = self.fold(Parser(promql).parse())
        if node[0] == "num":
            raise Unsupported("scalar result")
        name, keys = self.vec(node)
        with_clause = "WITH " + ",\n".join(self.ctes)
        return f"{with_clause}\nSELECT {self.cols(keys)}{', ' if keys else ''}value FROM {name};", keys

    def fold(self, node):
        if node[0] == "bin":
            left, right = self.fold(node[2]), self.fold(node[3])
            if left[0] == "num" and right[0] == "num" and node[1] in ARITH:
                a, b = left[1], right[1]
                return ("num", {"+": a + b, "-": a - b, "*": a * b, "/": a / b}[node[1]])
            return ("bin", node[1], left, right, node[4], node[5])
        if node[0] == "call":
            return ("call", node[1], [self.fold(a) for a in node[2]])
        if node[0] == "agg":
            return ("agg", node[1], self.fold(node[2]), node[3], node[4])
        return node

    def fresh(self):
        self.n += 1
        return f"c{self.n}"

    def cols(self, keys, alias=None):
        p = f"{alias}." if alias else ""
        return ", ".join(f'{p}"{k}"' for k in keys)

    def col(self, label):
        return self.label_map.get(label, (label, None))[0]

    def labels(self, names):
        return [self.col(n) for n in names if n not in self.drop]

    def lit(self, value):
        return "'" + value.replace("'", "''") + "'"

    def where(self, table, matchers):
        conds, used = [], []
        columns = self.catalog[table]
        for label, op, value in matchers:
            if label in self.drop:
                continue
            column, mapping = self.label_map.get(label, (label, None))
            if column not in columns:
                conds.append("1=0" if (op in ("=", "=~") and value != "") else "1=1")
                continue
            used.append(column)
            if mapping is not None:
                if op in ("=~", "!~"):
                    hits = [v for k, v in mapping.items() if re.fullmatch(value, k)]
                    inner = f'"{column}" IN ({", ".join(str(h) for h in hits)})' if hits else "1=0"
                    conds.append(inner if op == "=~" else f"NOT ({inner})")
                else:
                    target = mapping.get(value)
                    inner = f'"{column}" = {target}' if target is not None else "1=0"
                    conds.append(inner if op == "=" else f"NOT ({inner})")
            elif op == "=":
                conds.append(f'"{column}" = {self.lit(value)}')
            elif op == "!=":
                conds.append(f'"{column}" <> {self.lit(value)}')
            else:
                if self.dialect == "sqlite":
                    inner = f'"{column}" REGEXP {self.lit("^(?:" + value + ")$")}'
                else:
                    inner = f'regexp_full_match("{column}", {self.lit(value)})'
                conds.append(inner if op == "=~" else f"NOT ({inner})")
        return " AND ".join(conds) if conds else "1=1", used

    def table(self, sel):
        name = sel[1]
        if name not in self.catalog:
            raise Unsupported(f"unknown metric {name}")
        keys = list(self.catalog[name])
        cond, used = self.where(name, sel[2])
        return name, keys, cond, used

    def note(self, table, keys, filters, window_ms, kind, cond="1=1"):
        self.needs.append({"table": table, "series_key": list(keys), "filter_columns": sorted(set(filters)),
                           "window_ms": window_ms, "kind": kind, "where": cond})

    def vec(self, node):
        kind = node[0]
        if kind == "sel":
            if node[3] is not None:
                raise Unsupported("range vector outside a function")
            return self.instant(node)
        if kind == "call":
            return self.call(node)
        if kind == "agg":
            return self.agg(node)
        if kind == "bin":
            return self.binary(node)
        raise Unsupported(f"node {kind}")

    def instant(self, sel):
        table, keys, cond, used = self.table(sel)
        self.note(table, keys, used, LOOKBACK_MS, "latest", cond)
        name, k = self.fresh(), self.cols(keys)
        self.ctes.append(f"""{name} AS (
  SELECT {k}, value FROM (
    SELECT {k}, value, row_number() OVER (PARTITION BY {k} ORDER BY remote_timestamp DESC) AS rn
    FROM "{table}"
    WHERE {cond} AND remote_timestamp > {self.t} - {LOOKBACK_MS} AND remote_timestamp <= {self.t})
  WHERE rn = 1)""")
        return name, keys

    def window(self, sel):
        if sel[0] != "sel" or sel[3] is None:
            raise Unsupported("function needs a range vector")
        table, keys, cond, used = self.table(sel)
        d = sel[3]
        src = (f'FROM "{table}" WHERE {cond} AND remote_timestamp > {self.t} - {d} '
               f"AND remote_timestamp <= {self.t}")
        self.window_cond = cond
        return table, keys, used, d, src

    def call(self, node):
        fn, args = node[1], node[2]
        if fn in INSTANT_FUNCS:
            child, keys = self.vec(args[0])
            if fn in ("clamp_min", "clamp_max"):
                if len(args) != 2 or args[1][0] != "num":
                    raise Unsupported(f"{fn} needs a number")
                expr = f"{'max' if fn == 'clamp_min' else 'min'}(value, {args[1][1]!r})"
                if self.dialect != "sqlite":
                    expr = f"{'greatest' if fn == 'clamp_min' else 'least'}(value, {args[1][1]!r})"
            else:
                expr = f"{fn}(value)"
            name = self.fresh()
            self.ctes.append(f"{name} AS (SELECT {self.cols(keys)}{', ' if keys else ''}{expr} AS value FROM {child})")
            return name, keys
        table, keys, used, d, src = self.window(args[0])
        k = self.cols(keys)
        name = self.fresh()
        if fn in ("rate", "increase", "delta"):
            self.note(table, keys, used, d, "extrapolated", self.window_cond)
            counter = fn != "delta"
            resets = "sum(CASE WHEN v < pv THEN pv ELSE 0 END)" if counter else "0"
            clamp = ("CASE WHEN inc > 0 AND v1 >= 0 AND span * v1 / inc < to_start "
                     "THEN span * v1 / inc ELSE to_start END") if counter else "to_start"
            div = f" / {d / 1000.0!r}" if fn == "rate" else ""
            self.ctes.append(f"""{name}_w AS (
  SELECT {k}, value AS v, remote_timestamp AS ts,
         lag(value) OVER (PARTITION BY {k} ORDER BY remote_timestamp) AS pv,
         row_number() OVER (PARTITION BY {k} ORDER BY remote_timestamp) AS r_first,
         row_number() OVER (PARTITION BY {k} ORDER BY remote_timestamp DESC) AS r_last
  {src}),
{name}_a AS (
  SELECT {k}, count(*) AS n,
         max(CASE WHEN r_first = 1 THEN v END) AS v1, max(CASE WHEN r_first = 1 THEN ts END) AS t1,
         max(CASE WHEN r_last = 1 THEN v END) AS v2, max(CASE WHEN r_last = 1 THEN ts END) AS t2,
         {resets} AS resets
  FROM {name}_w GROUP BY {k} HAVING count(*) >= 2),
{name}_b AS (
  SELECT {k}, v1, v2 - v1 + resets AS inc, (t2 - t1) / 1000.0 AS span,
         (t2 - t1) / 1000.0 / (n - 1) AS gap,
         (t1 - ({self.t} - {d})) / 1000.0 AS to_start, ({self.t} - t2) / 1000.0 AS to_end
  FROM {name}_a),
{name}_c AS (
  SELECT {k}, v1, inc, span,
         CASE WHEN to_start >= 1.1 * gap THEN gap / 2 ELSE to_start END AS to_start,
         CASE WHEN to_end >= 1.1 * gap THEN gap / 2 ELSE to_end END AS to_end
  FROM {name}_b),
{name} AS (
  SELECT {k}, inc * (span + {clamp} + to_end) / span{div} AS value
  FROM {name}_c)""")
        elif fn == "irate":
            self.note(table, keys, used, d, "last_two", self.window_cond)
            on = " AND ".join(f'a."{c}" = b."{c}"' for c in keys)
            self.ctes.append(f"""{name}_w AS (
  SELECT {k}, value AS v, remote_timestamp AS ts,
         row_number() OVER (PARTITION BY {k} ORDER BY remote_timestamp DESC) AS rn
  {src}),
{name} AS (
  SELECT {self.cols(keys, 'a')},
         (CASE WHEN a.v < b.v THEN a.v ELSE a.v - b.v END) / ((a.ts - b.ts) / 1000.0) AS value
  FROM {name}_w a JOIN {name}_w b ON {on} AND a.rn = 1 AND b.rn = 2)""")
        elif fn == "predict_linear":
            if len(args) != 2 or args[1][0] != "num":
                raise Unsupported("predict_linear needs a number")
            self.note(table, keys, used, d, "regression", self.window_cond)
            self.ctes.append(f"""{name}_s AS (
  SELECT {k}, count(*) AS n, sum(x) AS sx, sum(value) AS sy, sum(x * value) AS sxy, sum(x * x) AS sxx
  FROM (SELECT {k}, value, (remote_timestamp - {self.t}) / 1000.0 AS x {src}) AS q
  GROUP BY {k} HAVING count(*) >= 2),
{name} AS (
  SELECT {k}, (sy - slope * sx) / n + slope * {args[1][1]!r} AS value
  FROM (SELECT *, (sxy - sx * sy / n) / (sxx - sx * sx / n) AS slope FROM {name}_s) AS q)""")
        elif fn == "last_over_time":
            self.note(table, keys, used, d, "latest", self.window_cond)
            self.ctes.append(f"""{name} AS (
  SELECT {k}, value FROM (
    SELECT {k}, value, row_number() OVER (PARTITION BY {k} ORDER BY remote_timestamp DESC) AS rn {src}) AS q
  WHERE rn = 1)""")
        else:
            self.note(table, keys, used, d, "window_aggregate", self.window_cond)
            op = fn[:-len("_over_time")]
            expr = ("count(*) * 1.0" if self.dialect == "sqlite" else "count(*)::DOUBLE") if op == "count" else f"{op}(value)"
            self.ctes.append(f"{name} AS (SELECT {k}, {expr} AS value {src} GROUP BY {k})")
        return name, keys

    def agg(self, node):
        op, by, without = node[1], node[3], node[4]
        child, keys = self.vec(node[2])
        if by is not None:
            wanted = self.labels(by)
            out = [c for c in keys if c in wanted]
        elif without is not None:
            removed = self.labels(without)
            out = [c for c in keys if c not in removed]
        else:
            out = []
        for need in self.needs:
            need.setdefault("group_by", [])
        self.last_group = out
        expr = ("count(*) * 1.0" if self.dialect == "sqlite" else "count(*)::DOUBLE") if op == "count" else f"{op}(value)"
        name = self.fresh()
        if out:
            self.ctes.append(f"{name} AS (SELECT {self.cols(out)}, {expr} AS value FROM {child} GROUP BY {self.cols(out)})")
        else:
            self.ctes.append(f"{name} AS (SELECT {expr} AS value FROM {child} HAVING count(*) > 0)")
        return name, out

    def binary(self, node):
        op, left, right, on, ignoring = node[1], node[2], node[3], node[4], node[5]
        sql_op = "=" if op == "==" else ("<>" if op == "!=" else op)
        name = self.fresh()
        if left[0] == "num" or right[0] == "num":
            vec_node, num, num_left = (right, left[1], True) if left[0] == "num" else (left, right[1], False)
            child, keys = self.vec(vec_node)
            pair = (f"{num!r}", "value") if num_left else ("value", f"{num!r}")
            sep = ", " if keys else ""
            if op in CMP:
                self.ctes.append(f"{name} AS (SELECT {self.cols(keys)}{sep}value FROM {child} WHERE {pair[0]} {sql_op} {pair[1]})")
            else:
                self.ctes.append(f"{name} AS (SELECT {self.cols(keys)}{sep}{pair[0]} {sql_op} {pair[1]} AS value FROM {child})")
            return name, keys
        lname, lkeys = self.vec(left)
        rname, rkeys = self.vec(right)
        if on is not None:
            match = [c for c in self.labels(on)]
            if any(c not in lkeys or c not in rkeys for c in match):
                raise Unsupported("on() label missing on one side")
            out = match
        else:
            skip = set(self.labels(ignoring)) if ignoring is not None else set()
            lm, rm = [c for c in lkeys if c not in skip], [c for c in rkeys if c not in skip]
            if set(lm) != set(rm):
                raise Unsupported("label sets differ and need on() or group_left")
            match, out = lm, lm
        if op in CMP:
            out = lkeys
        cond = " AND ".join(f'l."{c}" = r."{c}"' for c in match) or "1=1"
        sep = ", " if out else ""
        if op in CMP:
            self.ctes.append(f"{name} AS (SELECT {self.cols(out, 'l')}{sep}l.value AS value FROM {lname} l JOIN {rname} r ON {cond} "
                             f"WHERE l.value {sql_op} r.value)")
        else:
            self.ctes.append(f"{name} AS (SELECT {self.cols(out, 'l')}{sep}l.value {sql_op} r.value AS value "
                             f"FROM {lname} l JOIN {rname} r ON {cond})")
        return name, out


def sqlite_catalog(db):
    reserved = {"value", "local_timestamp", "remote_timestamp"}
    catalog = {}
    for (name,) in db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
        columns = [r[1] for r in db.execute(f'PRAGMA table_info("{name}")')]
        labels = [c for c in columns if c not in reserved and c != "process"]
        catalog[name] = ["process"] + labels
    return catalog


if __name__ == "__main__":
    import sqlite3
    db = sqlite3.connect(sys.argv[1])
    sql, keys = Compiler(sqlite_catalog(db), label_map={"instance": ("process", {"p1": 1, "p2": 2})}).compile(sys.argv[2])
    print(sql)
