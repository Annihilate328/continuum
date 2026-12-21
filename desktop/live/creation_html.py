"""Render declarative HTML in isolated, script-disabled frames. Only the outer sampler runs."""
from base64 import b64encode
import html
from html.parser import HTMLParser
import json
import re
import secrets

import creation_motion


class StaticMarkup(HTMLParser):
    TAGS = set(('html body main article section aside header footer div span p figure figcaption '
                'h1 h2 h3 h4 h5 h6 b i u strong small em s mark blockquote pre code '
                'ul ol li dl dt dd br hr table thead tbody tfoot tr th td button label '
                'nav a address details summary sup sub time style input select option textarea '
                'fieldset legend progress meter').split())
    GRAPHICS = set(('svg g defs symbol use desc title path rect line circle ellipse polygon polyline '
                    'lineargradient radialgradient stop clippath mask pattern marker text tspan textpath '
                    'filter femorphology feflood fecomposite femerge femergenode feoffset '
                    'fegaussianblur fecolormatrix feblend fedropshadow '
                    'animate animatetransform').split())
    ATTRS = set(('id class style title lang dir rowspan colspan open hidden role aria-label aria-labelledby '
                 'type for name value checked selected disabled min max step placeholder').split())
    SKIP = {'script', 'iframe', 'template', 'object', 'noscript', 'foreignobject'}
    UNSUPPORTED = {'img', 'video', 'audio', 'canvas', 'link', 'embed', 'image', 'set', 'animatemotion'}

    def __init__(self):
        super().__init__()
        self.out = []
        self.hidden = None
        self.style = False
        self.omitted = set()

    def css(self, text):
        rest = re.sub(r"""url\(\s*['"]?#[\w.:-]+['"]?\s*\)""", '', text, flags=re.I)
        if re.search(r'@import|url\s*\(|image-set|<|\\|expression\s*\(', rest, re.I):
            self.omitted.add('外部或未支持的样式')
            return ''
        return text

    def handle_starttag(self, tag, attrs):
        if self.hidden:
            return
        if tag in self.SKIP:
            self.hidden = tag
        if tag not in self.TAGS | self.GRAPHICS:
            if tag in self.SKIP | self.UNSUPPORTED:
                self.omitted.add(tag)
            elif tag.startswith('fe'):
                self.omitted.add('未支持的滤镜')
            return
        values = dict(attrs)
        if tag == 'input' and values.get('type', 'text') not in ('checkbox', 'radio', 'text', 'button', 'range'):
            self.omitted.add(tag)
            return
        if tag in ('animate', 'animatetransform') and values.get('attributename') not in (
                creation_motion.NUMERIC | {'transform', 'd', 'points', 'fill', 'stroke'}):
            self.omitted.add(tag)
            return
        self.style = tag == 'style'
        self.out.append('<' + tag)
        for key, val in attrs:
            val = val or ''
            if (key.startswith('on') or not re.fullmatch(r'[a-z][a-z0-9:_-]*', key)
                    or key in ('src', 'srcset', 'base', 'xml:base', 'formaction', 'ping', 'nonce')):
                self.omitted.add('活动属性')
                continue
            if key in ('href', 'xlink:href') and not (tag in ('use', 'textpath', 'lineargradient',
                    'radialgradient', 'pattern') and re.fullmatch(r'#[\w.:-]+', val)):
                if tag != 'a':
                    self.omitted.add('外部引用')
                continue
            if key in self.ATTRS or key.startswith(('aria-', 'data-')) or tag in self.GRAPHICS:
                if key == 'style' or tag in self.GRAPHICS:
                    val = self.css(val)
                self.out.append(' ' + key + '="' + html.escape(val) + '"')
        self.out.append('>')

    def handle_endtag(self, tag):
        if self.hidden:
            if self.hidden == tag:
                self.hidden = None
            return
        if tag in self.TAGS | self.GRAPHICS:
            self.out.append('</' + tag + '>')
        self.style = False

    def handle_data(self, data):
        if not self.hidden:
            self.out.append(self.css(data) if self.style else html.escape(data))


# Inert srcdoc documents share no navigation, script or resource privilege with the sampler.
# Capture equal-size viewports so CSS layout and animation origins survive downscaling.
SAMPLER = r"""
const source = new TextDecoder().decode(Uint8Array.from(atob('PAYLOAD'), c=>c.charCodeAt(0)));
async function frame(index) {
  const f = document.createElement('iframe');
  f.sandbox = 'allow-same-origin';
  f.style.cssText = 'border:0;position:absolute;width:1200px;height:900px;transform-origin:0 0;left:'+
    (index%2)*600+'px;top:'+Math.floor(index/2)*450+'px';
  const loaded = new Promise(resolve=>f.onload=resolve);
  f.srcdoc = source;
  document.body.append(f);
  await loaded;
  return f;
}
async function sample(){
  const first=await frame(0), doc=first.contentDocument;
  const spans=doc.getAnimations().map(a=>a.effect.getComputedTiming().duration);
  for(const el of doc.querySelectorAll('animate,animateTransform')){
    try{spans.push(el.getSimpleDuration()*1000)}catch{}
  }
  const period=Math.max(0,...spans.filter(v=>Number.isFinite(v)&&v>0&&v<=300000));
  const times=period?[0,.21,.47,.76].map(t=>Math.round(t*period)):[0];
  for(const [i,ms] of times.entries()){
    const f=i?await frame(i):first, d=f.contentDocument;
    for(const svg of d.querySelectorAll('svg')){
      svg.pauseAnimations();svg.setCurrentTime(ms/1000);
    }
    for(const a of d.getAnimations()){a.pause();a.currentTime=ms}
    if(period)f.style.transform='scale(.5)';
  }
  const switches=[];
  const selector='input[type=checkbox],input[type=radio]:not(:checked),details>summary';
  if(doc.querySelector(selector)){
    const probe=await frame(0), d=probe.contentDocument;
    for(const el of [...d.querySelectorAll(selector)].slice(0,3)){
      if(el.disabled)continue;
      const checked=()=>el.tagName==='SUMMARY'?el.parentElement.open:el.checked;
      const running=()=>d.getAnimations().filter(a=>a.playState==='running').length;
      const state=()=>[Number(checked()),running()];
      const before=state();
      el.click();const after=state();
      if(el.type!=='radio')el.click();
      switches.push(el.type==='radio'?[before,after]:[before,after,state()]);
    }
    probe.remove();
  }
  document.body.dataset.observation=JSON.stringify([times,switches,doc.querySelectorAll('svg').length]);
}
sample();
"""


def page(text, notes):
    markup = StaticMarkup()
    markup.feed(text)
    markup.close()
    if markup.omitted:
        notes.append('未载入 ' + '、'.join(sorted(markup.omitted)) + '，画面可能不完整。')
    inner = ('<!doctype html><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" '
             'content="default-src \'none\'; style-src \'unsafe-inline\'; base-uri \'none\'; form-action \'none\'">'
             + ''.join(markup.out))
    payload = b64encode(inner.encode()).decode('ascii')
    nonce = secrets.token_hex(16)
    return ('<!doctype html><meta charset="utf-8"><meta http-equiv="Content-Security-Policy" '
            'content="default-src \'none\'; frame-src \'self\'; base-uri \'none\'; form-action \'none\'; '
            f'style-src \'unsafe-inline\'; script-src \'nonce-{nonce}\'">'
            '<style>body{margin:0;overflow:hidden}</style><body>'
            f'<script nonce="{nonce}">' + SAMPLER.replace('PAYLOAD', payload) + '</script>')


def observation(raw):
    match = re.search(rb'<body data-observation="([\d,.\[\]]+)">', raw)
    if not match:
        return None
    times, switches, count = json.loads(match[1])
    layout = '左上、右上、左下、右下依次' if len(times) == 4 else '首屏'
    note = f'浏览器隔离渲染，{layout}取样于 {times} 毫秒，含 {count} 个内联 SVG。未执行作品脚本或加载外部资源。'
    if switches:
        note += ('另在副本依次切换最多三个原生控件，记录切换前、后、再次切换后的[选中或展开值,运行中 CSS 动画数]'
                 '（单选只点一次）' + json.dumps(switches, separators=(',', ':')) + '。不证明播放位置或脚本行为。')
    return note
