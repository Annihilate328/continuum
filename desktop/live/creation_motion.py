"""A constrained, non-scripted SVG timeline, rendered only in an image context."""
from base64 import b64encode
import re
import xml.etree.ElementTree as ET

from oversight import require

NAMESPACE = '{http://www.w3.org/2000/svg}'
TRANSFORMS = {'translate', 'rotate', 'scale', 'skewX', 'skewY'}
NUMERIC = set(('x y x1 y1 x2 y2 cx cy r rx ry width height opacity fill-opacity stroke-opacity '
               'stroke-dashoffset stroke-width font-size').split())
ATTRIBUTES = set(('id attributeName attributeType type values from to by dur begin repeatCount repeatDur '
                  'keyTimes keySplines calcMode additive accumulate fill restart end').split())
CLOCK = re.compile(r'([+-]?(?:\d+(?:\.\d*)?|\.\d+))(ms|s)?')


def seconds(value):
    match = CLOCK.fullmatch(value.strip())
    require(match, '动画时间需用秒或毫秒，不能依赖点击或外部事件。')
    result = float(match[1]) / (1000 if match[2] == 'ms' else 1)
    require(-3600 <= result <= 3600, '动画时长超出支持范围。')
    return result


def timeline(tree):
    spans = []
    for element in tree.iter():
        kind = element.tag.split('}')[-1].casefold()
        if kind not in ('animate', 'animatetransform'):
            continue
        require(element.tag in (NAMESPACE + 'animate', NAMESPACE + 'animateTransform')
                and not len(element) and set(element.attrib) <= ATTRIBUTES,
                '仅支持直接放在元素内的无脚本声明式动画。')
        name = element.get('attributeName')
        if kind == 'animatetransform':
            require(name == 'transform' and element.get('type') in TRANSFORMS,
                    '动画中含未支持的变换。')
        else:
            require(name in NUMERIC | {'d', 'points', 'fill', 'stroke'},
                    '仅支持几何、颜色和透明度等可视属性的动画。')
        for key in ('values', 'from', 'to', 'by'):
            value = element.get(key, '')
            if name in ('fill', 'stroke'):
                require(all(re.fullmatch(r'\s*(#[a-fA-F0-9]{3,8}|[a-zA-Z]+|rgba?\([0-9.,% ]+\))\s*', c)
                            for c in value.split(';') if c.strip()), '动画只能使用普通颜色。')
            else:
                allowed = (r'[MmZzLlHhVvCcSsQqTtAa0-9Ee+\-.,;\s]*' if name == 'd' else
                           r'[0-9Ee+\-.,;%\s]*')
                require(re.fullmatch(allowed, value), '动画值应为数字或本地路径数据。')
        require(any(element.get(key) for key in ('values', 'to', 'by')), '动画缺少目标值。')
        span = seconds(element.get('dur', ''))
        start = seconds(element.get('begin', '0s'))
        require(.05 <= span <= 300 and start <= 60, '动画单周期应为 0.05 至 300 秒。')
        for key in ('end', 'repeatDur'):
            if key in element.attrib and element.get(key) != 'indefinite':
                seconds(element.get(key))
        spans.append(span)
    require(len(spans) <= 512, '单个文件最多支持 512 项声明式动画。')
    if spans:
        # Nonuniform samples reduce aliasing when several movements have different periods.
        period = max(spans)
        return dict(animations=len(spans), seconds=period,
                    times=[round(period * t, 5) for t in (0, .21, .47, .76)])
    return None


def sheet(text, times):
    """Offset each animation clock. Keep every frame isolated as a data image."""
    result = []
    for offset in times:
        tree = ET.fromstring(text)
        for el in tree.iter():
            if el.tag in (NAMESPACE + 'animate', NAMESPACE + 'animateTransform'):
                el.set('begin', f"{seconds(el.get('begin', '0s')) - offset:.6f}s")
                # Limit playback to the phase where the image starts, independent of host startup time.
                el.set('fill', 'freeze')
                el.set('end', '0.001s')
        data = b64encode(ET.tostring(tree, encoding='utf-8')).decode('ascii')
        result.append('<img alt="" src="data:image/svg+xml;base64,' + data + '">')
    return ('<style>body{margin:0;display:grid;grid-template-columns:50vw 50vw;background:white}'
            'img{display:block;width:50vw;height:50vh;object-fit:contain}</style>' + ''.join(result))
