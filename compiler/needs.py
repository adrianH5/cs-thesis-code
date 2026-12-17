from promql2sql import AGGS, CMP, Compiler, Parser, Unsupported

MERGEABLE = {"sum", "min", "max", "count", "avg"}


class Needs:
    def __init__(self, catalog, label_map=None, drop_labels=("job",)):
        self.c = Compiler(catalog, label_map=label_map, drop_labels=drop_labels)
        self.catalog = catalog

    def analyze(self, promql):
        self.out = []
        node = self.c.fold(Parser(promql).parse())
        self.walk(node, None, None, None)
        return self.out

    def keys_of(self, node):
        kind = node[0]
        if kind == "num":
            return None
        if kind == "sel":
            if node[1] not in self.catalog:
                raise Unsupported(f"unknown metric {node[1]}")
            return list(self.catalog[node[1]])
        if kind == "call":
            return self.keys_of(node[2][0])
        if kind == "agg":
            keys = self.keys_of(node[2])
            if node[3] is not None:
                wanted = self.c.labels(node[3])
                return [k for k in keys if k in wanted]
            if node[4] is not None:
                removed = self.c.labels(node[4])
                return [k for k in keys if k not in removed]
            return []
        if kind == "bin":
            left, right = self.keys_of(node[2]), self.keys_of(node[3])
            if left is None:
                return right
            if right is None:
                return left
            if node[1] in CMP:
                return left
            if node[4] is not None:
                return self.c.labels(node[4])
            skip = set(self.c.labels(node[5])) if node[5] is not None else set()
            return [k for k in left if k not in skip]
        raise Unsupported(kind)

    def walk(self, node, required, agg, fn):
        kind = node[0]
        if kind == "num":
            return
        if kind == "sel":
            keys = list(self.catalog[node[1]])
            filters = []
            for label, _, _ in node[2]:
                if label in self.c.drop:
                    continue
                column = self.c.col(label)
                if column in keys:
                    filters.append(column)
            wanted = set(keys) if required is None else (set(required) & set(keys))
            needed = [k for k in keys if k in wanted or k in filters or k == "process"]
            self.out.append({"table": node[1], "series_key": keys, "needed": needed,
                             "dropped": [k for k in keys if k not in needed], "filters": sorted(set(filters)),
                             "window_ms": node[3], "function": fn, "aggregation": agg})
            return
        if kind == "call":
            self.walk(node[2][0], required, agg, node[1] if fn is None else fn)
            return
        if kind == "agg":
            out = self.keys_of(node)
            inner = out if required is None else [k for k in out if k in required]
            if node[1] not in MERGEABLE:
                inner = None
            self.walk(node[2], inner, node[1] if agg is None else agg, fn)
            return
        if kind == "bin":
            left, right = node[2], node[3]
            if left[0] == "num" or right[0] == "num":
                self.walk(left, required, agg, fn)
                self.walk(right, required, agg, fn)
                return
            lk, rk = self.keys_of(left), self.keys_of(right)
            if node[4] is not None:
                match = self.c.labels(node[4])
            else:
                skip = set(self.c.labels(node[5])) if node[5] is not None else set()
                match = [k for k in lk if k not in skip]
            if required is None:
                lreq = None
                rreq = None if node[4] is None and node[5] is None else match
            else:
                lreq = list(set(required) | set(match))
                rreq = list(set(required) | set(match))
            if node[1] in CMP and required is None:
                lreq = None
            self.walk(left, lreq, agg, fn)
            self.walk(right, rreq if rreq is not None else None, agg, fn)
            return
        raise Unsupported(kind)


def plan(catalog, queries, label_map=None):
    needs = Needs(catalog, label_map=label_map)
    tables, rejected = {}, []
    for q in queries:
        try:
            items = needs.analyze(q)
        except Unsupported as e:
            rejected.append({"promql": q, "reason": str(e)})
            continue
        for it in items:
            t = tables.setdefault(it["table"], {"series_key": it["series_key"], "needed": set(), "max_window_ms": 0,
                                                "queries": 0, "functions": set()})
            t["needed"] |= set(it["needed"])
            t["queries"] += 1
            t["max_window_ms"] = max(t["max_window_ms"], it["window_ms"] or 300_000)
            if it["function"]:
                t["functions"].add(it["function"])
    out = {}
    for name, t in tables.items():
        needed = [k for k in t["series_key"] if k in t["needed"]]
        out[name] = {"series_key": t["series_key"], "needed": needed,
                     "dropped": [k for k in t["series_key"] if k not in needed],
                     "max_window_ms": t["max_window_ms"], "selectors": t["queries"],
                     "functions": sorted(t["functions"])}
    return out, rejected
