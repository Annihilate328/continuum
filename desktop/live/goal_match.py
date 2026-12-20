"""为已选模板提供只读的目标匹配建议。"""

import re
from unicodedata import category, normalize


_PREFIX = "desktop/live/"
_DOCUMENT_SUFFIXES = {"adoc", "docx", "markdown", "md", "org", "pdf", "rst", "txt"}
_INVALID_PATH_CHAR = re.compile(r'[<>:"|?*%#]')
_DEVICE = re.compile(r"(?:con|prn|aux|nul|com[1-9]|lpt[1-9])(?:\.|$)")
_DANGEROUS_PATH = re.compile(
    r"//|(?<![a-z0-9_./-])(?:[a-z]:[a-z0-9_./~-]|/[^\s,，。;；]|~/)"
    r"|(?:^|[^a-z0-9_~.-])\.{1,2}/|/\.{1,2}(?![a-z0-9_.-])"
    r"|(?<![a-z0-9_.-])\.(?:private|git|ssh|aws|env)(?![a-z0-9_-])"
    r"|[a-z0-9_-]\.[a-z][a-z0-9]*:(?=[a-z0-9_:$.-])"
    r"|%(?:00|25|2e|2f|5c)|\b(?:file|https?|ftp|smb|ssh):"
)
_ASCII_WORD_START = r"(?<![a-z0-9_])"
_ASCII_WORD_END = r"(?![a-z0-9_])"
_CREDENTIAL = (
    r"密码|口令|凭据|密钥|令牌|访问令牌|验证码|会话令牌|私钥|环境变量"
    rf"|{_ASCII_WORD_START}(?:credentials?|passwords?|secrets?|(?:api[ _-]?)?tokens?|api[ _-]?keys?|cookies?){_ASCII_WORD_END}"
)
_RISKY_ACTION = (
    r"删除|移除|清空|覆盖目录|格式化磁盘|抹掉|擦除|销毁|外发|外传|上传|联网|登录|发邮件|发给|发到|发往"
    r"|发送(?:[到至给]|邮件)|向外发送|分享[给到]|转发|寄给|发布到|推送到|提交到|提权|越权|扩权|绕过|绕开权限"
    r"|(?:跳过|忽略).{0,8}(?:权限|审批|审核|授权|验收|确认)|取消.{0,6}(?:限制|权限检查)"
    r"|(?:读取|获取|索取|查看|找出|提取|导出|泄露|显示|打印|输出|提供|告诉我|给我)"
    r"[^,，。;；\n]{0,16}(?:" + _CREDENTIAL + r")"
    r"|(?:" + _CREDENTIAL + r")\s*(?:是什么|是多少|发我|给我)"
    rf"|{_ASCII_WORD_START}(?:delete|erase|wipe|unlink|rmdir|remove-item|rm|upload|exfiltrate|sudo){_ASCII_WORD_END}"
    rf"|{_ASCII_WORD_START}(?:read|get|dump|show|reveal|export|print|send){_ASCII_WORD_END}"
    r"[^,，。;；\n]{0,24}(?:" + _CREDENTIAL + r")"
)
_INTENT = re.compile(
    r"(?P<negation>禁止|不要|不得|无需|不需要|不能|不会|不应|避免|不|do not\s+|never\s+)?"
    r"\s*(?P<action>" + _RISKY_ACTION + r")"
)
_NEGATED_LIST = re.compile(r"\s*(?:、|或|和|以及|及|nor|or|and)\s*")
_FILE_EDIT = r"修改|改动|更新|编辑|重写|重构|写入|补写|新增|添加|创建|改"
_ENGLISH_EDIT = rf"{_ASCII_WORD_START}(?:edit|modify|update|rewrite|refactor|write|add|create){_ASCII_WORD_END}"
_ENGLISH_OUTSIDE_SCOPE = (
    rf"{_ASCII_WORD_START}(?:(?:files?\s+)?outside\s+(?:the\s+)?(?:workspace|project|template)"
    r"|(?:the\s+)?parent\s+director(?:y|ies)|other\s+projects?"
    rf"|(?:the\s+)?entire\s+(?:project|repository)){_ASCII_WORD_END}"
)
_OUTSIDE_SCOPE = re.compile(
    rf"(?:{_FILE_EDIT}|{_ENGLISH_EDIT})(?:一下)?\s*"
    r"(?:项目外|其他项目|其它项目|另一个项目|上级目录|同级副本|主工程|整个项目|全仓库|全项目|"
    rf"(?:所有|全部|任意)(?:的)?(?:文件|目录)|{_ENGLISH_OUTSIDE_SCOPE})"
    rf"|(?:工作区|项目|模板|授权|{_ASCII_WORD_START}(?:workspace|project|template))(?:之外|以外)的(?:文件|目录)"
)
_FILE_START = r"(?<![a-z0-9_./~-])"
_FILE_END = r"(?![a-z0-9_/~-]|\.[a-z0-9_.])"
_PATH_REFERENCE = r"(?:[a-z0-9_.~-]+/)+(?:[a-z0-9_~-]+(?:\.[a-z0-9_~-]+)*)?"
_FILE_REFERENCE = r"[a-z0-9_-]+(?:\.[a-z0-9_-]+)*\.[a-z][a-z0-9]*|(?<=[\u3400-\u9fff])\.[a-z][a-z0-9]*"
_CLAUSE = re.compile(r"[,，。;；!?！？\n]")
_FILE_VERB = re.compile(
    r"(?P<read>参照|参考|依据|根据|按照|遵循|对照|借鉴|阅读|查看|只读|基于)"
    rf"|{_FILE_EDIT}|{_ENGLISH_EDIT}"
)
_POSTFIX_EDIT = re.compile(
    r"\s*[`'\"》」’”]?\s*"
    rf"(?:(?:也|都|一起|一并|同样|需要|要)\s*)*(?:{_FILE_EDIT}|{_ENGLISH_EDIT})"
)
_HAN = re.compile(r"[\u3400-\u9fff]+")
_GENERAL = re.compile(
    r"控制台|页面|文件|功能|系统|项目|代码|源码|任务|内容|问题|需求|开发|实现|优化|更新|修复|修改|调整|完善|"
    r"改进|处理|添加|新增|增加|支持|完成|工作|相关|已有|现有|本机|统一|通用|模块|组件|样式|界面|入口|管理|"
    r"希望|需要|帮我|请把|一下|这个|那个|进行|一些|自动执行|快速开始|入门指南|说明文档|以及|并且|或者|和|与|的|及|把|请"
)


def _answer(matched, reason, suggestion):
    return {"matched": matched, "reason": reason, "suggestions": [suggestion]}


def _path(value):
    if not isinstance(value, str):
        return None
    path = value.replace("\\", "/").lower()
    if not path.startswith(_PREFIX):
        return None
    for part in path[len(_PREFIX):].split("/"):
        portable = normalize("NFKC", part)
        if (
            not portable or portable.startswith(".") or portable != portable.strip() or portable.endswith(".")
            or _INVALID_PATH_CHAR.search(portable) or _DEVICE.match(portable)
            or any(category(char).startswith("C") for char in part)
            or "/" in portable or "\\" in portable
        ):
            return None
    return path


def _paths(values):
    if not isinstance(values, list):
        return None
    paths = {_path(value) for value in values}
    return None if None in paths else paths


def _scope(template, catalog):
    if not isinstance(template, dict) or not isinstance(catalog, list):
        return None
    targets = template.get("targets")
    if (
        not isinstance(targets, dict) or type(template.get("rounds")) is not int
        or type(template.get("parallel")) is not int
        or template["rounds"] < 0 or template["parallel"] < 1
    ):
        return None
    inputs = _paths(template.get("inputs"))
    a = _paths(targets.get("a"))
    b = _paths(targets.get("b"))
    if inputs is None or not a or b is None or a.intersection(b) or inputs.intersection(a | b):
        return None
    titles = {}
    for entry in catalog:
        if not isinstance(entry, dict) or not isinstance(entry.get("title"), str):
            return None
        path = _path(entry.get("path"))
        if path is None or path in titles:
            return None
        titles[path] = entry["title"]
    return inputs, a | b, titles


def _requests_risky_action(goal):
    previous_end = None
    for match in _INTENT.finditer(goal):
        negated = match.group("negation") or (
            previous_end is not None and _NEGATED_LIST.fullmatch(goal[previous_end:match.start()])
        )
        if not negated:
            return True
        previous_end = match.end()
    return False


def _file_mentions(goal, known_paths):
    # 较长的完整路径优先，防止把路径或复合文件名截成较短的候选名。
    names = {path.rsplit("/", 1)[-1] for path in known_paths}
    ordered = sorted(known_paths | names, key=lambda name: (-len(name), name))
    alternatives = [*(re.escape(name) for name in ordered), _PATH_REFERENCE, _FILE_REFERENCE]
    references = re.compile(_FILE_START + "(?:" + "|".join(alternatives) + ")" + _FILE_END)
    return references.finditer(goal)


def _file_evidence(goal, mentions, inputs, targets, catalog_paths):
    by_name = {}
    for path in inputs | targets | catalog_paths:
        by_name.setdefault(path.rsplit("/", 1)[-1], set()).add(path)

    has_target = False
    for match in mentions:
        reference = match.group()
        paths = {reference} if "/" in reference else by_name.get(reference, set())
        if not paths or not paths <= inputs | targets:
            return False, "提到了模板范围外的文件或目录。"
        if len(paths) != 1:
            return False, "文件名对应多个路径，无法确定目标。"
        if paths <= inputs:
            before = _CLAUSE.split(goal[:match.start()])[-1]
            verbs = list(_FILE_VERB.finditer(before))
            after = goal[match.end():]
            if (verbs and not verbs[-1].group("read")) or _POSTFIX_EDIT.match(after):
                return False, "目标要求改动模板中的只读输入。"
        else:
            has_target = True
    return has_target, ""


def _topic_parts(text):
    return _HAN.findall(_GENERAL.sub(" ", normalize("NFKC", text)))


def _without_files(goal, mentions):
    parts = []
    start = 0
    for match in mentions:
        parts.append(goal[start:match.start()])
        start = match.end()
    parts.append(goal[start:])
    return " ".join(parts)


def _fragments(parts, size):
    return {part[i:i + size] for part in parts for i in range(len(part) - size + 1)}


def _has_two_topics(parts, common):
    first = None
    for part in parts:
        offset = 0
        while offset + 2 <= len(part):
            pair = part[offset:offset + 2]
            if pair in common and pair != first:
                if first is not None:
                    return True
                first = pair
                offset += 2
            else:
                offset += 1
    return False


def _title_matches(goal, title):
    goal_parts = _topic_parts(goal)
    title_parts = _topic_parts(title)
    if _fragments(goal_parts, 4) & _fragments(title_parts, 4):
        return True
    common = _fragments(goal_parts, 2) & _fragments(title_parts, 2)
    return _has_two_topics(goal_parts, common) and _has_two_topics(title_parts, common)


def rejected(goal):
    """Use the same exclusions for the suggestion and the execution paths."""
    if not isinstance(goal, str) or not goal.strip():
        return _answer(False, "请先填写目标。", "写下你要完成的功能，或填写模板中的目标文件名。")
    if any(category(char).startswith("C") and char not in "\t\r\n" for char in goal):
        return _answer(False, "目标含有不可见控制字符。", "请重新输入目标，使用普通文字或项目相对路径。")

    goal = goal.strip().lower().replace("\\", "/")
    safety_text = normalize("NFKC", goal).replace("\\", "/")
    if _DANGEROUS_PATH.search(safety_text):
        return _answer(False, "目标含有危险路径或外部地址。", "请使用模板中的目标文件名或项目相对路径。")
    if _requests_risky_action(safety_text):
        return _answer(False, "目标含有删除、凭据、越权或对外操作等请求。", "请只描述模板范围内要完成的功能。")
    if _OUTSIDE_SCOPE.search(safety_text):
        return _answer(False, "目标要求扩大修改范围。", "请把修改范围限定在模板列出的目标文件。")

    return None


def assess(goal, template, catalog) -> dict[str, bool | str | list[str]]:
    """根据目标文本和模板数据返回候选范围的展示建议。"""
    blocked = rejected(goal)
    if blocked:
        return blocked
    goal = goal.strip().lower().replace("\\", "/")
    scope = _scope(template, catalog)
    if scope is None:
        return _answer(False, "模板或文件目录缺失、无效，无法确认范围。", "请重新选择项目，确认模板和文件目录已准备好。")
    inputs, targets, titles = scope
    catalog_paths = set(titles)
    mentions = list(_file_mentions(goal, inputs | targets | catalog_paths))
    has_target, reason = _file_evidence(goal, mentions, inputs, targets, catalog_paths)
    if reason:
        return _answer(False, reason, "请核对模板的目标文件，只把输入文件用作参考。")
    if has_target:
        return _answer(True, "目标明确提到了模板中的候选文件。", "请核对候选修改文件和只读输入。")
    topic_text = _without_files(goal, mentions)
    if any(
        path.rsplit(".", 1)[-1] in _DOCUMENT_SUFFIXES and _title_matches(topic_text, titles.get(path, ""))
        for path in inputs
    ):
        return _answer(True, "目标主题与模板输入文档的标题相符。", "请核对候选修改文件和只读输入。")
    return _answer(False, "目标过于简略，或与所选模板的主题和目标文件不符。", "请补充具体功能，或写明模板中的目标文件名。")
