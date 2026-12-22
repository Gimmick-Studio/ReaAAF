"""Small REAPER .rpp reader/writer helpers."""


def tokenize(line):
    """Split an RPP line. REAPER quotes with ", ' or ` and has no escapes."""
    out, i, n = [], 0, len(line)
    while i < n:
        c = line[i]
        if c in " \t":
            i += 1
            continue
        if c in "\"'`":
            j = line.find(c, i + 1)
            if j < 0:
                j = n
            out.append(line[i + 1:j])
            i = j + 1
        else:
            j = i
            while j < n and line[j] not in " \t":
                j += 1
            out.append(line[i:j])
            i = j
    return out


class Node(object):
    __slots__ = ("name", "args", "entries")

    def __init__(self, name, args):
        self.name = name
        self.args = args
        self.entries = []  # list of list(tokens) or Node, in file order

    def lines(self, key=None):
        for e in self.entries:
            if isinstance(e, list) and e and (key is None or e[0] == key):
                yield e

    def get(self, key, default=None):
        for e in self.lines(key):
            return e[1:]
        return default

    def children(self, name=None):
        for e in self.entries:
            if isinstance(e, Node) and (name is None or e.name == name):
                yield e


def parse(text):
    root = Node("ROOT", [])
    stack = [root]
    for raw in text.splitlines():
        s = raw.strip()
        if not s:
            continue
        if s.startswith("<"):
            toks = tokenize(s[1:])
            node = Node(toks[0] if toks else "", toks[1:])
            stack[-1].entries.append(node)
            stack.append(node)
        elif s == ">":
            if len(stack) > 1:
                stack.pop()
        else:
            # skip opaque base64 / binary lines quickly
            if stack[-1].name in ("VST", "JS", "AU", "CLAP", "DX", "LV2", "VIDEO_EFFECT"):
                continue
            stack[-1].entries.append(tokenize(s))
    projects = list(root.children("REAPER_PROJECT"))
    if not projects:
        raise ValueError("not a REAPER project")
    return projects[0]


def quote(s):
    s = str(s)
    for q in ('"', "'", "`"):
        if q not in s:
            return q + s + q
    return '"' + s.replace('"', "'") + '"'


def fnum(v):
    return ("%.14f" % v).rstrip("0").rstrip(".") if v != int(v) else "%d" % int(v)
