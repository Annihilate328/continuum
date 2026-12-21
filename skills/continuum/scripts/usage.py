"""Measure one Codex turn without retaining prompts, tool outputs or account-wide data."""
TOKENS = ("inputTokens", "cachedInputTokens", "outputTokens", "reasoningOutputTokens", "totalTokens")
GROUP_TOKENS = ("totalTokens", "inputTokens", "outputTokens", "cachedInputTokens")
COSTS = ("estimatedUsageCreditsMicros", "estimatedUsageUsdMicros", "nativeUsageUsdMicros")


def count(value):
    return type(value) is int and 0 <= value < 2 ** 63


def label(value):
    return isinstance(value, str) and 0 < len(value) <= 160 and value.isprintable() and value.strip() == value


def counters(raw):
    if not isinstance(raw, dict) or not all(count(raw.get(k)) for k in TOKENS):
        return None
    if (raw["cachedInputTokens"] > raw["inputTokens"] or
            raw["reasoningOutputTokens"] > raw["outputTokens"] or
            raw["totalTokens"] != raw["inputTokens"] + raw["outputTokens"]):
        return None
    return {k: raw[k] for k in TOKENS}


def thread_usage(raw, thread):
    """Keep only an exact thread match. Absence of a cost field is not a zero charge."""
    data = raw.get("threadUsage") if isinstance(raw, dict) else None
    if not isinstance(data, dict) or data.get("threadId") != thread:
        return None
    groups = data.get("groups")
    if not isinstance(groups, list) or len(groups) > 128:
        return None
    result = {k: data[k] for k in COSTS if count(data.get(k))}
    result["groups"] = []
    for row in groups:
        if not isinstance(row, dict):
            return None
        clean = {k: row[k] for k in ("model", "reasoningEffort", "speed") if label(row.get(k))}
        for key in GROUP_TOKENS:
            if row.get(key) is not None:
                if not count(row[key]):
                    return None
                clean[key] = row[key]
        result["groups"].append(clean)
    return result


def difference(after, before, keys):
    if not isinstance(after, dict) or not isinstance(before, dict):
        return {}
    return {k: after[k] - before[k] for k in keys
            if count(after.get(k)) and count(before.get(k)) and after[k] >= before[k]}


def aligned(data, total):
    if not data or not total:
        return False
    groups = data["groups"]
    for row in groups:
        size = row.get("totalTokens")
        if not count(size):
            return False
        inputs = row.get("inputTokens", size - row.get("outputTokens", 0))
        if (not row.get("cachedInputTokens", 0) <= inputs <= size
                or row.get("outputTokens", size - inputs) != size - inputs):
            return False
    for key in GROUP_TOKENS:
        known = [row[key] for row in groups if key in row]
        subtotal = sum(known)
        if subtotal > total[key] or (len(known) == len(groups) and subtotal != total[key]):
            return False
    return True


def route_delta(before, after, usage):
    """Use a single changing model group only when the trace and both snapshots agree."""
    groups = {}
    for data, sign in ((before, -1), (after, 1)):
        for row in data["groups"]:
            if not label(row.get("model")) or not count(row.get("totalTokens")):
                return None
            key = row["model"], row.get("reasoningEffort"), row.get("speed")
            delta = groups.setdefault(key, dict.fromkeys(GROUP_TOKENS, 0))
            for name in tuple(delta):
                if name in row:
                    delta[name] += sign * row[name]
                else:
                    del delta[name]  # Missing components are unknown, never zero.
    changed = [key for key, delta in groups.items() if any(delta.values())]
    if len(changed) != 1 or any(usage[k] != v for k, v in groups[changed[0]].items()):
        return None
    model, effort, speed = changed[0]
    return dict(model=model, effort=effort, speed=speed)


class TurnMeter:
    """A fresh baseline is valid only for a newly created, empty thread."""

    def __init__(self, thread, previous=None, *, fresh=False):
        if not label(thread) or (fresh and previous is not None):
            raise ValueError("check thread baseline")
        if previous is not None and previous.get("thread") != thread:
            raise ValueError("wrong baseline thread")
        self.thread = thread
        self.previous = previous or {}
        if fresh:
            self.previous = dict(total=dict.fromkeys(TOKENS, 0),
                                 billing=dict(dict.fromkeys(COSTS, 0), groups=[]))
        self.turn = self.total = self.rerouted = self.started_at = None
        self.invalid = False

    def bind(self, turn):
        identity = turn["id"]
        if not label(identity) or identity == self.previous.get("turn") or self.turn not in (None, identity):
            raise ValueError("overlapping or repeated turn")
        started = turn.get("startedAt")
        if started is not None:
            if not count(started) or self.started_at not in (None, started):
                raise ValueError("invalid or conflicting turn start")
            self.started_at = started
        self.turn = identity

    def feed(self, method, params):
        if params.get("threadId") != self.thread:
            return
        if method == "turn/started":
            self.bind(params["turn"])
        if not self.turn or params.get("turnId") != self.turn:
            return
        if method == "model/rerouted":
            first, last = params.get("fromModel"), params.get("toModel")
            if not label(first) or not label(last):
                self.invalid = True
            else:
                if self.rerouted and self.rerouted["target"] != first:
                    self.invalid = True
                self.rerouted = dict(source=first, target=last)
        if method == "thread/tokenUsage/updated":
            data = params.get("tokenUsage")
            newer = counters(data.get("total")) if isinstance(data, dict) else None
            if not newer or (self.total and any(newer[k] < self.total[k] for k in TOKENS)):
                self.invalid = True
            self.total = newer

    def finish(self, turn, billing=None):
        if not self.turn or self.turn != turn.get("id") or turn.get("status") not in (
                "completed", "failed", "interrupted"):
            raise ValueError("missing terminal event for this turn")
        after = thread_usage(billing, self.thread)
        before = self.previous.get("billing")
        previous = self.previous.get("total")
        last_count = previous["totalTokens"] if previous else self.previous.get("last_count")
        # Repeated reports may span several turns. Remember the old count
        # across a gap, but never use it as a baseline for a later delta.
        current = self.total
        if self.invalid or (current and current["totalTokens"] == last_count):
            current = None
        tokens = counters(difference(current, previous, TOKENS))
        checkpoint = dict(thread=self.thread, turn=self.turn, total=current, billing=after)
        if current is None and last_count is not None:
            checkpoint["last_count"] = last_count
        elapsed = turn.get("durationMs")
        sample = dict(turn=self.turn, status=turn["status"], tokens=tokens, costs={},
                      route=None, rerouted=self.rerouted, duration_ms=elapsed if count(elapsed) else None)
        if tokens and aligned(before, self.previous["total"]):
            checkpoint["baseline"] = before
            if aligned(after, self.total):
                settle(checkpoint, sample, after)
        return checkpoint, sample


def settle(checkpoint, sample, after):
    """Consume at most one pending baseline. Never carry a later bill backwards."""
    if (checkpoint["turn"] != sample["turn"] or sample["costs"] or sample["route"]
            or "baseline" not in checkpoint):
        raise ValueError("check pending accounting")
    before = checkpoint.pop("baseline")
    if aligned(after, checkpoint["total"]):
        checkpoint["billing"] = after
        sample["costs"] = difference(after, before, COSTS)
        route = route_delta(before, after, sample["tokens"])
        if route and (not sample["rerouted"] or route["model"] == sample["rerouted"]["target"]):
            sample["route"] = route


def compare(request, sample):
    actual, rerouted = sample["route"], sample["rerouted"]
    if not request.get("model"):
        return "unknown"
    if rerouted and rerouted["target"] != request["model"]:
        return "different"
    if not actual:
        return "unknown"
    if actual["model"] != request["model"]:
        return "different"
    if not actual.get("effort") or not request.get("effort"):
        return "model_only"
    return "matched" if actual["effort"] == request["effort"] else "different"


def accumulate(totals, sample, *, replaces=None):
    """The caller serializes and de-duplicates by thread and turn before adding."""
    if replaces is None:
        totals["turns"] = totals.get("turns", 0) + 1
        if sample["status"] != "completed":
            totals["incomplete"] = totals.get("incomplete", 0) + 1
        if sample["rerouted"]:
            totals["rerouted"] = totals.get("rerouted", 0) + 1
    else:
        totals["comparison"][replaces] -= 1
        if not totals["comparison"][replaces]:
            del totals["comparison"][replaces]
    if sample["route"]:
        totals["attributed"] = totals.get("attributed", 0) + 1
    if "comparison" in sample:
        items = totals.setdefault("comparison", {})
        key = sample["comparison"]
        items[key] = items.get(key, 0) + 1
    for key, data in (("tokens", sample["tokens"] if replaces is None else None), ("costs", sample["costs"])):
        if data:
            values = totals.setdefault(key, {})
            for name, value in data.items():
                values[name] = values.get(name, 0) + value
                counts = totals.setdefault("coverage", {})
                counts[name] = counts.get(name, 0) + 1
