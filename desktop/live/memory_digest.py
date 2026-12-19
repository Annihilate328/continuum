"""Compact verified results selected by the caller for the current project."""


def _excerpt(text, limit):
    text = " ".join(text.split())
    if len(text) > limit:
        return text[:limit - 1] + "…"
    return text


def compact(records):
    """Return a bounded excerpt of each selected result in selection order."""
    if not isinstance(records, list) or len(records) > 3:
        raise ValueError("摘录输入须为至多三项的列表")

    required_fields = {"event", "task", "summary", "limits"}
    excerpts = []
    seen_events = set()
    for record in records:
        if not isinstance(record, dict) or not required_fields <= record.keys():
            raise ValueError("摘录条目须为包含必需字段的字典")

        event = record["event"]
        task = record["task"]
        summary = record["summary"]
        limits = record["limits"]

        if not isinstance(event, int) or isinstance(event, bool) or event <= 0:
            raise ValueError("事件编号须为正整数")
        if event in seen_events:
            raise ValueError("事件编号不能重复")
        if not isinstance(task, str) or not task or task != task.strip():
            raise ValueError("任务编号须为无首尾空白的非空字符串")
        if not isinstance(summary, str) or not isinstance(limits, str):
            raise ValueError("摘要和限制须为字符串")

        summary_excerpt = _excerpt(summary, 180)
        if not summary_excerpt:
            raise ValueError("摘要清理空白后不能为空")

        seen_events.add(event)
        excerpts.append({
            "event": event,
            "task": task,
            "summary": summary_excerpt,
            "limits": _excerpt(limits, 120),
        })

    return excerpts
