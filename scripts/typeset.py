"""Offline editorial typesetting. Input is UTF-8 JSON. No image input or network."""
import math
import re
from functools import lru_cache
from edition import FONTS as FONT_NAMES, track_minutes
from PIL import Image, ImageDraw, ImageFont

W, H, L, CX, CW = 1640, 2050, 96, 820, 682
R = W-L
RIGHT = R-CW
INK, SECOND = '#141516', '#414548'
THEMES = {'ink': ('#ffffff', '#203f65', '#e8eef5', '#bbcce1'),
          'sage': ('#faf6eb', '#245e4d', '#e8eddf', '#b7d1bd')}
FONTS = None
faces = dict(zip(('cn','kai','en'), FONT_NAMES))
S = 2


def set_fonts(directory):
    global FONTS
    missing = [name for name in FONT_NAMES if not (directory / name).is_file()]
    if missing:
        raise ValueError(f"缺少字体 {missing}。用 --fonts 指向已有字体目录，或用 --theme html 出文字读本。")
    FONTS = directory
    face.cache_clear()
    width.cache_clear()


@lru_cache(None)
def face(sz, w=480, family='cn'):
    f = ImageFont.truetype(str(FONTS/faces[family]), round(sz*S))
    if family == 'cn':
        f.set_variation_by_axes([w])
    return f

@lru_cache(8192)
def width(t,sz,w=480,fam='cn'):
    return face(sz,w,fam).getlength(t)/S

def label(x,y,t,sz=42,w=480,c=INK,fam='cn',align='l',room=None,track=0):
    length=width(t,sz,w,fam)+max(0,len(t)-1)*track
    if room is not None and length>room+1:
        raise ValueError(f'Text wider than slot ({length:.0f}>{room}): {t}')
    x-={'l':0,'c':.5,'r':1}[align]*length
    if x<0 or x+length>W or y-sz/2<0 or y+sz/2>H:
        raise ValueError(f'Off page: {t}')
    ft=face(sz,w,fam)
    base=y+sz*(.367 if fam=='cn' else .33 if fam=='kai' else .34)
    for chunk in (list(t) if track else [t]):
        d.text((round(x*S),round(base*S)),chunk,font=ft,anchor='ls',fill=c)
        x+=width(chunk,sz,w,fam)+track
    return length

def coords(*pos):
    return [round(t*S) for t in pos]

def line(x,y,x1,y1,c=INK,b=3):
    d.line(coords(x,y,x1,y1),fill=c,width=round(S*b))

def rect(x,y,w,h,fill=None,outline=None,b=3):
    d.rectangle(coords(x,y,x+w,y+h),fill=fill,outline=outline,width=round(S*b))

def circle(cx,cy,r,fill=None,outline=INK,b=3):
    d.ellipse(coords(cx-r,cy-r,cx+r,cy+r),fill=fill,outline=outline,width=round(b*S))

def polar(cx,cy,r,m):
    return (cx+r*math.sin(m*math.pi/30), cy-r*math.cos(m*math.pi/30))

def watch(cx,cy,minutes,scale=1):
    if len(minutes)!=2 or not 0<minutes[0]<minutes[1]<=60:
        raise ValueError('The two hands must be between 0 and 60, in increasing order')
    k=scale
    circle(cx,cy-159*k,28*k,None,INK,5*k)
    rect(cx-12*k,cy-158*k,24*k,26*k,BG,INK,4*k)
    rect(cx-23*k,cy-166*k,46*k,18*k,BG,INK,4*k)
    for i in range(-16,20,8):
        line(cx+i*k,cy-164*k,cx+i*k,cy-151*k,INK,2*k)
    circle(cx,cy,139*k,BG,INK,6*k)
    circle(cx,cy,127*k,None,INK,2*k)
    box=coords(cx-119*k,cy-119*k,cx+119*k,cy+119*k)
    d.pieslice(box,-90,minutes[1]*6-90,fill=PALE)
    d.pieslice(box,minutes[0]*6-90,minutes[1]*6-90,fill=MID)
    for m in range(60):
        line(*polar(cx,cy,(103 if m%5==0 else 112)*k,m),*polar(cx,cy,119*k,m),INK,(3.5 if m%5==0 else 1.6)*k)
    for m in [0,15,30,45]:
        label(*polar(cx,cy,82*k,m),str(m or 60),round(25*k),480,INK,'en','c')
    for m,col in zip(minutes,(NAVY,INK)):
        line(*polar(cx,cy,-17*k,m),*polar(cx,cy,100*k,m),col,5*k)
    circle(cx,cy,8*k,BG,INK,4*k)

# Keep a financial amount or count together even when the preceding line
# could fit only its thousands group. The legacy time tokens stay unchanged.
_UNIT = r'(?:个百分点|分钟|小时|秒钟|亿元|万元|美元|元(?:[/／](?:只|件|股|台))?|只|件|台|次|股|秒|日|月|年|[%％])'
_FIGURE = r'[+−-]?(?:\d{1,3}(?:,\d{3})+|\d+)(?:[:.]\d+)*'
_TOKENS = re.compile(r'“[^”]{1,5}”|[A-Za-z]+(?:[-.][A-Za-z]+)*|'
                     r'[+−-]?\d+(?:,\d{3})*[ ]?[/／][ ]?\d+(?:,\d{3})*|'
                     + _FIGURE + rf'(?:[ \u00A0]?{_UNIT})?|.')


def words(t,sz,bold=800,normal=470,fam='cn'):
    if t.count('**')%2:
        raise ValueError('Unmatched ** '+t)
    tokens=[]
    for n,run in enumerate(t.split('**')):
        weight=bold if n%2 else normal
        # A bold amount can have its unstyled unit just after the closing **.
        if tokens and re.fullmatch(_FIGURE, tokens[-1][0]):
            unit = re.match(rf'[ \u00A0]?{_UNIT}', run)
            if unit:
                prefix, previous_weight, _ = tokens.pop()
                joined = prefix + unit.group()
                tokens.append((joined, previous_weight, width(joined,sz,previous_weight,fam)))
                run = run[unit.end():]
        for s in _TOKENS.findall(run):
            tokens.append((s,weight,width(s,sz,weight,fam)))
    return tokens

def rows(t,box= CW,sz=46,first=0,fam='cn'):
    result=[]
    rem=words(t,sz,fam=fam)
    while rem:
        indent=first if len(result)<2 else 0
        limit=box-indent
        row=[]
        used=0
        while rem and used+rem[0][2]<=limit+.1:
            atom=rem.pop(0)
            if not row and atom[0].isspace():
                continue
            row.append(atom)
            used+=atom[2]
        while row and rem and (rem[0][0][0] in '，。？：；、！）】”’》…％' or row[-1][0] in '（【“‘《'):
            rem.insert(0,row.pop())
        while row and row[-1][0].isspace():
            row.pop()
        while rem and rem[0][0].isspace():
            rem.pop(0)
        if not row or len(result)>60:
            raise ValueError('Please break a long word in '+t)
        result.append((indent,row))
    return result

def prose(x,y,lines,box=CW,sz=46,lead=69,fam='cn',c=INK):
    for i,(indent,row) in enumerate(lines):
        u=x+indent
        extra=(box-indent-sum(w for _,_,w in row))/max(1,len(row)-1)
        spacing=extra if i<len(lines)-1 and extra<=sz*.21 else 0
        for s,w,n in row:
            label(u,y+i*lead+lead/2,s,sz,w,c,fam)
            u+=n+spacing

def inline(x,y,t,size,room,normal=510):
    parts=t.split('**')
    if len(parts)%2==0:
        raise ValueError('Unmatched ** '+t)
    for j,p in enumerate(parts):
        a=label(x,y,p,size,790 if j%2 else normal,NAVY if j%2 else INK,room=room)
        x+=a
        room-=a

def art(x,y,block,h):
    kind,*v=block
    end=x+CW
    mid=x+CW/2
    if kind=='section':
        label(x,y+17,'SECTION '+v[0],28,500,NAVY,'en',track=4.5)
        label(x-2,y+91,v[1],61,850,room=CW+4)
    elif kind=='quotes':
        if len(v[0])!=2:
            raise ValueError('A text comparison needs two lines')
        line(x,y+3,end,y+3,INK,2)
        for j,(key,val) in enumerate(v[0]):
            yy=y+68+124*j
            label(x+4,yy,key,36,570,NAVY,room=159)
            inline(x+199,yy,val,47,CW-199)
            if j:
                line(x,y+124,end,y+124,MID,2)
        line(x,y+h-3,end,y+h-3,INK,2)
    elif kind=='line':
        for j,(time,act,dur) in enumerate(v[0]):
            yy=y+32+j*129
            pos=x+163
            if j+1<len(v[0]):
                line(pos,yy,pos,yy+129,INK,3)
            circle(pos,yy,11,BG if j not in [0,len(v[0])-1] else NAVY,NAVY,4)
            label(pos-35,yy,time,43,470,INK,'en','r',135)
            label(pos+37,yy,act,43,650 if not dur else 485,room=CW-200)
            if dur:
                label(pos+38,yy+53,dur,36,525,NAVY)
    elif kind=='formula':
        rect(x+2,y+3,CW-4,h-6,None,INK,2)
        label(mid,y+h/2,v[0],44,590,INK,'cn','c',CW-20)
    elif kind=='bars':
        headings,data,note=v
        dim=CW-16
        for n,(key,amounts,free) in enumerate(data):
            if len(amounts)!=len(headings) or min(amounts)<=0 or abs(sum(amounts)-sum(data[0][1]))>.00001 or set(free)-set(range(len(amounts))):
                raise ValueError('Compare the same total, with positive intervals and valid free indices')
            yy=y+178*n
            taken=sum(a for j,a in enumerate(amounts) if j not in free)
            label(x+8,yy+20,key,38,730)
            label(end-9,yy+20,f'占用 {taken:g} 分钟',37,580,NAVY,'cn','r')
            start=x+8
            for j,a in enumerate(amounts):
                wide=dim*a/sum(amounts)
                rect(start,yy+56,wide,106,BG if j in free else MID,INK,2.6)
                label(start+wide/2,yy+84,headings[j],32,550,SECOND,'cn','c',wide-5)
                label(start+wide/2,yy+131,str(a),39,500,NAVY if j not in free else INK,'en','c',wide-6)
                start+=wide
        label(mid,y+h-27,note,32,480,SECOND,'cn','c',CW)
    elif kind=='span':
        ts,labs,parts,captions=v
        if min(parts)<=0 or len(parts)!=2 or len(labs)!=3 or len(ts)!=3 or len(captions)!=2:
            raise ValueError('Use three timestamps, three names, two positive intervals and two captions')
        a=x+61
        b=end-59
        p=a+(b-a)*parts[0]/sum(parts)
        u=y+151
        rect(a,u-38,p-a,76,PALE,INK,3)
        rect(p,u-38,b-p,76,MID,INK,3)
        label((a+p)/2,u,captions[0],40,680,NAVY,'cn','c',p-a-10)
        label((p+b)/2,u,captions[1],40,680,INK,'cn','c',b-p-8)
        for j,(xx,name,time) in enumerate(zip((a,p,b),labs,ts)):
            high=(j!=1)
            edge=-1 if high else 1
            line(xx,u+edge*38,xx,u+edge*60,INK,2.6)
            label(xx,u+edge*89,time,37,520,INK,'en','c',146)
            label(xx,u+edge*137,name,34,520,NAVY,'cn','c',130)
    elif kind=='sheet':
        caption,fields,units=v
        if len(fields)!=len(units):
            raise ValueError('Each field needs a unit')
        rect(x+1,y+2,CW-2,h-4,None,INK,2.8)
        label(x+30,y+58,caption,46,800,room=385)
        label(end-29,y+57,'WORKSHEET',24,500,NAVY,'en','r',238,3)
        line(x+29,y+110,end-29,y+110,INK,2)
        for i,(key,unit) in enumerate(zip(fields,units)):
            yy=y+167+i*87
            a=label(x+28,yy,key,37,500,room=335)
            b=label(end-28,yy,unit,35,500,SECOND,'cn','r',155)
            line(x+50+a,yy+21,end-49-b,yy+21,SECOND,1.5)
    else:
        raise ValueError('Unknown block '+kind)

def measure(b):
    kind,*v=b
    if kind in ['p','drop']:
        layout=rows(v[0][1:] if kind=='drop' else v[0],first=131 if kind=='drop' else 0)
        return max(2 if kind=='drop' else 1,len(layout))*69,layout
    if kind in ['rule','note']:
        layout=rows(v[-1],CW-65,45,0,'kai' if kind=='rule' else 'cn')
        return (92 if kind=='rule' else 133)+len(layout)*65,layout
    return {'section':131,'quotes':249,'line':64+(len(v[0])-1)*129,
            'formula':114,'bars':70+(len(v[1]) if kind=='bars' else 0)*178,
            'span':306,'sheet':148+(len(v[1]) if kind=='sheet' else 0)*87}[kind],None

def column(blocks,x,y,bottom,who):
    layout=[measure(b) for b in blocks]
    gaps=[.53 if block[0]=='section' else 1 for block in blocks[:-1]]
    gap=(bottom-y-sum(h for h,_ in layout))/max(1,sum(gaps))
    if (gap<23 and len(blocks)>1) or gap<0:
        raise ValueError(f'{who} too long by {math.ceil((23-gap)*max(1,sum(gaps)))}px. Edit copy or split page.')
    for i,(b,(h,r)) in enumerate(zip(blocks,layout)):
        k,*v=b
        if k in ['p','drop']:
            if k=='drop':
                label(x-2,y+69,v[0][0],119,610,INK)
            prose(x,y,r)
        elif k=='rule':
            rect(x,y,CW,h,PALE)
            label(x+32,y+44,'RULE',28,480,NAVY,'en',track=5)
            prose(x+32,y+67,r,CW-65,45,65,'kai')
        elif k=='note':
            rect(x+1,y+1,CW-2,h-2,None,INK,2.6)
            label(x+30,y+56,v[0],42,750,NAVY,room=CW-60)
            prose(x+32,y+100,r,CW-65,45,65)
        else:
            art(x,y,b,h)
        y+=h+(min(159,gap)*gaps[i] if i<len(gaps) else 0)

def compact_measure(block):
    kind,*a=block
    if kind in ('p','drop','rule','note'):
        side=kind in ('rule','note')
        typ='kai' if kind=='rule' else 'cn'
        para=rows(a[-1][1:] if kind=='drop' else a[-1],CW-50 if side else CW,35,102 if kind=='drop' else 0,typ)
        return 51*max(len(para),2 if kind=='drop' else 1)+{'rule':68,'note':100}.get(kind,0),para
    if kind=='table':
        cols,data,widths,focus=a
        return (len(data)+1)*56,None
    if kind=='transcript':
        lines=[(time,name,rows(sentence,CW-220,33)) for time,name,sentence in a[0]]
        return 56+sum(46*len(r)+22 for _,_,r in lines),lines
    if kind=='sums':
        return 60*len(a[0])+3,None
    if kind in ('section','quotes','track','flow'):
        return {'section':98,'quotes':159,'track':235,'flow':182}[kind],None
    return measure(block)

def compact_art(x,y,block,h,r):
    k,*v=block
    end=x+CW
    if k in ('p','drop'):
        if k=='drop':
            label(x-2,y+50,v[0][0],92,665)
        prose(x,y,r,CW,35,51)
    elif k=='section':
        label(x,y+14,'SECTION '+v[0],23,460,NAVY,'en',room=410,track=4)
        label(x-2,y+66,v[1],49,850,room=CW+6)
    elif k in ('rule','note'):
        if k=='rule':
            rect(x,y,CW,h,PALE)
            label(x+25,y+32,'RULE',22,500,NAVY,'en',track=4.3)
            prose(x+25,y+47,r,CW-50,35,51,'kai')
        else:
            rect(x+1,y+2,CW-2,h-4,None,INK,2)
            label(x+25,y+45,v[0],35,790,NAVY,room=CW-50)
            prose(x+25,y+74,r,CW-50,35,51)
    elif k=='quotes':
        if len(v[0])!=2:
            raise ValueError('Two lines needed for a textual comparison')
        line(x,y+1,end,y+1,INK,2.5)
        for i,(key,s) in enumerate(v[0]):
            yy=y+40+79*i
            label(x+8,yy,key,32,570,NAVY,room=156)
            inline(x+180,yy,s,39,CW-183)
        line(x,y+79,end,y+79,MID,2)
        line(x,y+h-2,end,y+h-2,INK,2.5)
    elif k=='table':
        head,data,widths,focus=v
        for i,row in enumerate([head,*data]):
            current=x
            yy=y+i*56
            lit=i>0 and i-1==focus
            if lit:
                rect(x,yy,CW,56,PALE)
            for j,(t,span) in enumerate(zip(row,widths)):
                pos=current+(9 if not j else span-10)
                label(pos,yy+28,t,32 if i else 31,735 if lit or i==0 else 510,NAVY if lit or i==0 else INK,'cn','l' if not j else 'r',span-15)
                current+=span
            if i<len(data):
                line(x,yy+56,end,yy+56,INK if i==0 else MID,1.75 if not i else 1.25)
        line(x,y+1,end,y+1,INK,2.6)
        line(x,y+h-1,end,y+h-1,INK,2.6)
    elif k=='track':
        stamps,stages,free,legend=v
        ticks=track_minutes(stamps, stages, free)
        edges=[x+51+(CW-102)*(j-ticks[0])/(ticks[-1]-ticks[0]) for j in ticks]
        for j,xx in enumerate(edges):
            cap=2*min([51]+[abs(xx-u)/2-3 for u in edges if u!=xx])
            label(xx,y+26,stamps[j],28,520,INK,'en','c',cap)
            line(xx,y+51,xx,y+69,INK,2.4)
        for i,(key,t) in enumerate(stages):
            p,q=edges[i:i+2]
            rect(p,y+68,q-p,104,BG if i in free else MID,INK,2.6)
            label((p+q)/2,y+96,key,31,610,INK,'cn','c',q-p-9)
            label((p+q)/2,y+144,str(t),36,620,NAVY,'en','c',q-p-9)
        label(x+CW/2,y+211,legend,29,490,SECOND,'cn','c',CW)
    elif k=='transcript':
        line(x,y+1,end,y+1,INK,2.5)
        label(x+6,y+27,v[1],28,530,NAVY,room=CW-10,track=2)
        yy=y+55
        for i,(time,name,para) in enumerate(r):
            line(x,yy,end,yy,INK if not i else MID,1.5)
            label(x+6,yy+34,time,30,580,NAVY,'en',room=106)
            label(x+118,yy+34,name,32,740,INK,room=96)
            prose(x+219,yy+11,para,CW-220,33,46)
            yy+=len(para)*46+22
        line(x,y+h-1,end,y+h-1,INK,2.5)
    elif k=='flow':
        left,right,top,low=v
        for j,t in enumerate([left,right]):
            mid=x+67 if j==0 else end-67
            circle(mid,y+90,62,PALE if not j else BG,INK,2.5)
            label(mid,y+90,t,35,700,INK,'cn','c',110)
        for j,t in enumerate([top,low]):
            z=y+(64 if not j else 119)
            st,en=(x+149,end-149) if not j else (end-149,x+149)
            line(st,z,en,z,NAVY if not j else INK,2.8)
            for sgn in [-1,1]:
                line(en,z,en-16 if not j else en+16,z+sgn*9,NAVY if not j else INK,3)
            label(x+CW/2,y+(24 if not j else 159),t,31,585,NAVY if not j else INK,'cn','c',CW-241)
    elif k=='sums':
        line(x,y+1,end,y+1,INK,2.5)
        for i,(key,value) in enumerate(v[0]):
            yy=y+31+60*i
            label(x+9,yy,key,33,670,NAVY,room=161)
            label(end-7,yy,value,34,550,INK,'cn','r',CW-192)
            if i!=len(v[0])-1:
                line(x,yy+30,end,yy+30,MID,1.3)
        line(x,y+h-1,end,y+h-1,INK,2.5)
    else:
        art(x,y,block,h)

def compact_column(blocks,x,y,bottom,where,notes):
    layout=[compact_measure(b) for b in blocks]
    weights=[]
    for a,b in zip(blocks,blocks[1:]):
        weights.append(.52 if a[0]=='section' else 1.43 if b[0]=='section' else .72 if a[0]==b[0]=='p' else 1)
    spare=bottom-y-sum(h for h,_ in layout)
    gap=spare/sum(weights) if weights else spare
    if spare<0 or (weights and gap<17):
        raise ValueError(f'{where} too long by {math.ceil(17*sum(weights)-spare)}px. Shorten text or split here.')
    if gap>55:
        notes.append(f"{where} 栏间距较大，检查是否可以合并页面")
    for i,(block,(h,lines)) in enumerate(zip(blocks,layout)):
        compact_art(x,y,block,h,lines)
        y+=h+(min(85,gap)*weights[i] if i<len(weights) else 0)

def page(book,p,n,total,theme,notes):
    global d,BG,NAVY,PALE,MID,L,R,CW,RIGHT
    mode=book.get("layout","dense")
    if mode not in ("dense","classic"):
        raise ValueError("Choose dense or classic layout")
    compact=(mode=="dense")
    L,CW=(88,694) if compact else (96,682)
    R=W-L
    RIGHT=R-CW
    BG,NAVY,PALE,MID=THEMES[theme]
    canvas=Image.new('RGB',(S*W,S*H),BG)
    d=ImageDraw.Draw(canvas)
    if compact:
        if 'title' in p:
            line(L,59,R,59,INK,6.5)
            icon=p.get('watch')
            if icon:
                watch(R-131,212,icon,.71)
            if len(p['title'])!=2:
                raise ValueError('Use exactly two title lines, or omit title')
            for j,t in enumerate(p['title']):
                inline(L-3,144+120*j,t,91,W-2*L-(287 if icon else 0),normal=690)
            line(L,346,R,346,INK,2)
            top=382
        else:
            label(L,69,book['running'],29,540,INK,track=3.3,room=R-L-150)
            label(R,69,str(n),30,450,INK,'en','r')
            top=126
        bottom=1939
        line(CX,top,CX,bottom,INK,2.1)
        for key,x in [('left',L),('right',RIGHT)]:
            compact_column(p[key],x,top,bottom,f'P{n} {key}',notes)
        line(L,1970,R,1970,SECOND,1.5)
        label(L,2005,book['foot'],25,500,SECOND,room=972)
        label(R,2005,book['series']+'   /   '+book['date']+f'    ·    {n} / {total}',25,500,NAVY,'cn','r',463)
        return canvas.resize((W,H),Image.Resampling.LANCZOS)
    if 'title' in p:
        line(L,80,R,80,INK,8)
        icon=p.get('watch')
        if icon:
            watch(R-170,305,icon)
        if len(p['title'])!=2:
            raise ValueError('Use exactly two title lines, or omit title')
        for j,t in enumerate(p['title']):
            inline(L-5,200+151*j,t,117,W-2*L-(349 if icon else 0),normal=680)
        line(L,481,R,481,INK,2)
        top=538
    else:
        label(L,92,book['running'],33,560,INK,track=4,room=R-L-170)
        label(R,92,str(n),35,440,INK,'en','r')
        top=171
    bottom=1899
    line(CX,top,CX,bottom,INK,2.2)
    for key,x in [('left',L),('right',RIGHT)]:
        column(p[key],x,top,bottom,f'P{n} {key}')
    line(L,1950,R,1950,SECOND,1.5)
    label(L,1992,book['foot'],29,500,SECOND,room=934)
    label(R,1992,book['series']+'   /   '+book['date']+f'    ·    {n} / {total}',28,500,NAVY,'cn','r',490)
    return canvas.resize((W,H),Image.Resampling.LANCZOS)

def render_book(book, dest, theme):
    notes = []
    total = len(book["pages"])
    proofs = dest / "proof"
    proofs.mkdir(parents=True)
    for i, data in enumerate(book["pages"], 1):
        img = page(book, data, i, total, theme, notes)
        img.save(dest / f"{i:02}.png")
        for w, h in [(390, 488), (820, 1025)]:
            img.resize((w, h), Image.Resampling.LANCZOS).save(proofs / f"{i:02}-{w}.png")
    return notes
