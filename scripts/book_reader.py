"""Create an offline reader from the same JSON and typeset PNGs."""
from base64 import b64encode
import re
from html import escape

CSS = """
*{box-sizing:border-box}body{margin:auto;background:#ecece9;color:#16191b;font-family:Georgia,"Noto Serif SC","SimSun",serif}main{width:min(820px,100%);margin:auto;padding-bottom:2em}header{padding:26px 0 14px}h1{font-size:clamp(23px,4vw,32px);margin:10px 0 0;line-height:1.55;letter-spacing:.025em;text-wrap:balance}small{font:600 13px/1.6 system-ui;letter-spacing:2px;color:#475967}a{color:inherit}label,a{cursor:pointer}nav{display:flex;justify-content:space-between;gap:8px;align-items:center;position:sticky;top:0;z-index:2;background:#ecece9f5;padding:10px 0;flex-wrap:wrap}nav>span{display:flex;align-items:center;gap:6px}label,nav a{font:500 14px/1.5 system-ui;padding:6px 12px;text-decoration:none;border:1px solid #b0b3b3;border-radius:2px}nav a{border-color:transparent;padding:6px 9px}nav a:hover,nav a:focus-visible{text-decoration:underline}input{position:absolute;opacity:0;width:1px;height:1px}input:focus-visible+input+nav label[for=ink],#sage:focus-visible~nav label[for=sage]{outline:3px solid #9e692d}#ink:checked~nav label[for=ink]{background:#203f65;color:white;border-color:#203f65}#sage:checked~nav label[for=sage]{background:#245e4d;color:white;border-color:#245e4d}
#ink:checked~article .sage,#sage:checked~article .ink{display:none}
figure{margin:8px 0 28px;scroll-margin-top:70px}img{width:100%;height:auto;display:block;box-shadow:0 2px 5px #0001}details{color:#273642;font:16px/1.85 system-ui}summary{padding:11px 3px;cursor:pointer;font-size:14px}p{margin:.4em 0 .9em}details>div{background:white;padding:1.2em 1.4em}h2{font-size:1.16em;margin:1em 0 .3em}h2:first-child{margin-top:0}blockquote{background:#e8eef5;padding:.6em 1em;color:#203f65;margin:1em 0}#sage:checked~article blockquote{background:#e8eddf;color:#245e4d}footer{display:flex;justify-content:space-between;font:14px/1.5 system-ui;color:#435568}
@media(max-width:855px){header,nav,footer,summary{padding-left:14px;padding-right:14px}summary{padding-left:14px}}@media(max-width:420px){label{font-size:13px;padding:6px 8px}nav a{padding:6px 5px}}
@media print{body{background:white}header,nav,footer,details{display:none}figure{margin:0;break-after:page}figure:last-child{break-after:auto}img{max-height:95vh;object-fit:contain;box-shadow:none}}

h1{font-size:clamp(21px,3.6vw,31px)}details>div{font-size:17px}h2{font-family:"Noto Serif SC",SimSun,serif;line-height:1.4;margin:1.4em 0 .65em}small{letter-spacing:1px}table{border-collapse:collapse;width:100%;margin:.8em 0 1.25em;font-variant-numeric:tabular-nums}th,td{font-size:.95em;text-align:right;border-bottom:1px solid #c8cdd2;padding:6px 3px;line-height:1.6}th{border-top:1.5px solid;border-bottom:1.5px solid}th:first-child,td:first-child{text-align:left}tr:last-child td{border-bottom:1.5px solid}tr.key{background:#e8eef5;font-weight:600}#sage:checked~article .key{background:#e8eddf}td:nth-child(2):nth-last-child(2){white-space:nowrap;padding-inline:6px}td:last-child:nth-child(3){padding-left:10px;text-align:left}summary{font-size:15px;color:#1f3d60;font-weight:550}input:focus-visible~nav{outline-offset:-2px}.separate{border-top:1px solid #abb5bf;margin-top:1.4em;padding-top:.7em}#sage:checked~article summary{color:#245e4d}.guide{padding:.5em 1em;border-left:2px solid #7a8a9b;margin:1em 0}nav span:first-child{margin-right:4px}
@media(max-width:500px){details>div{padding:1.1em .85em}th,td{font-size:14px;padding:5px 2px}summary{padding-inline:12px}nav>span{gap:4px}h1{line-height:1.4}}"""

def txt(s):
    return re.sub(r'\*\*(.+?)\*\*',r'<b>\1</b>',escape(str(s)))

def tab(rows,heading=None,highlight=-1):
    head=('<thead><tr>'+''.join(f'<th>{txt(s)}</th>' for s in heading)+'</tr></thead>') if heading else ''
    tr=[]
    for n,row in enumerate(rows):
        cls=' class="key"' if n==highlight else ''
        tr.append('<tr'+cls+'>'+''.join('<td>'+txt(t)+'</td>' for t in row)+'</tr>')
    return '<div class="scroll-table" tabindex="0"><table>'+head+'<tbody>'+''.join(tr)+'</tbody></table></div>'

def render(b):
    k,*v=b
    if k=='section':
        return '<h2>'+txt(v[0])+'　'+txt(v[1])+'</h2>'
    if k in ('p','drop','formula'):
        return '<p>'+txt(v[0])+'</p>'
    if k=='rule':
        return '<blockquote>'+txt(v[0])+'</blockquote>'
    if k=='note':
        return '<div class="guide"><b>'+txt(v[0])+'</b><p>'+txt(v[1])+'</p></div>'
    if k=='track':
        stamps,stages,free,legend=v
        arr=[[stamps[i]+'–'+stamps[i+1],key,str(t)+' 分钟','可离开' if i in free else '需在场'] for i,(key,t) in enumerate(stages)]
        return tab(arr,['时段','环节','时长','在场情况']) + '<p>'+txt(legend)+'</p>'
    if k=='table':
        return tab(v[1],v[0],v[3])
    if k=='transcript':
        return '<small>'+txt(v[1])+'</small>'+tab(v[0])
    if k=='flow':
        return '<p><b>'+txt(v[0])+' → '+txt(v[1])+'</b>　'+txt(v[2])+'<br><b>'+txt(v[1])+' → '+txt(v[0])+'</b>　'+txt(v[3])+'</p>'
    if k in ('sums','quotes','line'):
        return tab(v[0])
    if k=='sheet':
        return '<b>'+txt(v[0])+'</b>'+tab([[s,'____ '+unit] for s,unit in zip(v[1],v[2])])
    if k=='span':
        return '<p>'+' → '.join(txt(t)+' '+txt(lab) for t,lab in zip(v[0],v[1]))+'</p><p>'+' ／ '.join(txt(c) for c in v[3])+'</p>'
    if k=='bars':
        return tab([[key]+[str(a)+('（可离开）' if i in free else '') for i,a in enumerate(nums)] for key,nums,free in v[1]],['分钟']+v[0]) + '<p>'+txt(v[2])+'</p>'
    raise ValueError('Unrecognized block '+k)


def copy_text(book):
    parts = ['# 配文', '', book['post'], '', '# 替代文字', '']
    for i, page in enumerate(book['pages'], 1):
        parts.extend([f"**第 {i} 页**　{page['alt']}", ''])
    return '\n'.join(parts)


def write_reader(book, dest, themes):
    def photo(path, kind, alt):
        data = b64encode(path.read_bytes()).decode('ascii')
        return f'<img alt="{escape(alt)}" width="1640" height="2050" src="data:image/png;base64,{data}" class="{kind}">'

    labels = {'ink': '白纸深蓝', 'sage': '暖纸绿字'}
    default = next(iter(themes), None)
    buttons, switches, nav, pages = [], [], [], []
    for k in themes:
        checked = ' checked' if k == default else ''
        buttons.append(f'<input type="radio" name="theme" id="{k}"{checked}>')
        switches.append(f'<label for="{k}">{labels[k]}</label>')
    if not themes:
        switches.append('<small>文字审阅稿　·　未生成图片</small>')
    for n, page in enumerate(book['pages'], 1):
        nav.append(f'<a href="#p{n}">{n:02d} '+txt(page.get('topic', ''))+'</a>')
        media = ''.join(photo(src / f'{n:02}.png', kind, page['alt']) for kind, src in themes.items())
        title = '<br>'.join(txt(t) for t in page.get('title', []))
        body = (f'<h2>{title}</h2>' if title else '')
        body += ''.join(render(b) for b in page['left'] + page['right'])
        body += '<div class="separate"><small>'+txt(book['foot'])+'</small></div>'
        if media:
            content = f'{media}<details><summary>第 {n} 页　·　展开大字版与表格</summary><div>{body}</div></details>'
        else:
            content = f'<section><small>第 {n} 页</small>{body}<p>拟用替代文字　{txt(page["alt"])}</p></section>'
        pages.append(f'<figure id="p{n}">{content}</figure>')
    post = re.sub(r'(\d+\s*(?:分钟|小时|秒钟))',r'<span style="white-space:nowrap">\1</span>',txt(book['post']))
    extra = """
    body{overflow-wrap:anywhere}section{background:#fff;padding:clamp(16px,4vw,38px);font-size:18px;line-height:1.75}
    section h2{font-size:1.45em}section small{display:block}section p{margin-bottom:1em}
    .scroll-table{max-width:100%;overflow-x:auto;overscroll-behavior-inline:contain}
    .scroll-table :is(td,th){white-space:normal;overflow-wrap:normal;word-break:normal}
    .scroll-table :is(td,th):not(:first-child){min-width:4em}
    .scroll-table table{font-variant-numeric:tabular-nums}
    @media(max-width:500px){.scroll-table :is(td,th){font-size:16px;padding-inline:6px}
    .scroll-table :is(td,th):first-child{min-width:4.5em}details>div{font-size:18px}}
    input:focus-visible+nav{outline:2px solid #203f65}
    figure{scroll-margin-top:120px}nav>span{flex-wrap:wrap}nav{max-height:115px;overflow:auto}
    """
    dest.write_text(f'''<!doctype html><html lang="zh-Hans"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><title>{escape(book['running'])}</title>
<style>{CSS}{extra}</style></head><body><main id="top"><header><small>{txt(book['series'])}　／　双栏图解手册</small><h1>{post}</h1></header>
{''.join(buttons)}<nav aria-label="选择配色和翻页"><span>{''.join(switches)}</span><span>{''.join(nav)}</span></nav>
<article>{''.join(pages)}</article><footer><span>{txt(book['series'])}　·　{txt(book['date'])}</span><a href="#top">回到标题 ↑</a></footer></main></body></html>''',encoding='utf8')

