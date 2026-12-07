"""Typed I-V overlay extension. No arbitrary commands from the browser."""
import math
import re

UNITS={'A','mA','µA','nA','pA'}
def finite(x):
    return type(x) in (int,float) and math.isfinite(x) and abs(x)<=1e100

def validate(p):
    if not isinstance(p,dict) or p.get('mode')!='iv_overlay' or p.get('unit') not in UNITS:
        raise ValueError('Invalid I-V overlay')
    series=p.get('series')
    if not isinstance(series,list) or not 1<=len(series)<=32:
        raise ValueError('Select 1–32 curves')
    total=0
    for s in series:
        if not isinstance(s,dict) or not isinstance(s.get('label'),str) or not 1<=len(s['label'])<=180 or any(ord(c)<32 or c in '\\%$' for c in s['label']):
            raise ValueError('Invalid curve label')
        if not isinstance(s.get('color'),str) or not re.fullmatch(r'#[0-9A-Fa-f]{6}',s['color']):
            raise ValueError('Invalid color')
        pts=s.get('points')
        if not isinstance(pts,list) or not 1<=len(pts)<=100000:
            raise ValueError('Invalid curve points')
        total+=len(pts)
        for r in pts:
            if not isinstance(r,list) or len(r)!=4 or not all(finite(x) for x in r[:3]) or not (r[3] is None or finite(r[3]) and r[3]>=0):
                raise ValueError('Invalid I-V point')
    if total>100000: raise ValueError('Too many I-V points')
    b=p.get('bounds')
    if not isinstance(b,dict) or any(not finite(b.get(k)) for k in ('xmin','xmax','ymin','ymax')) or b['xmin']>=b['xmax'] or b['ymin']>=b['ymax']:
        raise ValueError('Invalid axis bounds')
    for k,lo,hi in [('font',14,42),('stroke',1,8)]:
        if not finite(p.get(k)) or not lo<=p[k]<=hi: raise ValueError('Invalid '+k)
    if p.get('legend') not in ('left','right','none') or any(type(p.get(k)) is not bool for k in ('markers','errors')):
        raise ValueError('Invalid style')
    return p

def send(p,connect):
    p=validate(p)
    op=connect()
    warnings=[]
    def optional(label,fn):
        try: return fn()
        except Exception as e: warnings.append(label+': '+str(e))
    w=op.new_sheet('w',lname='I-V Overlay Data')
    g=op.new_graph(template='line',lname='I-V Overlay')
    gl=g[0]
    legend_indices=[]
    for i,s in enumerate(p['series']):
        c=i*4; pts=s['points']
        w.from_list(c,[r[0] for r in pts],lname='Voltage',units='V',axis='X')
        w.from_list(c+1,[r[1] for r in pts],lname=s['label'],units=p['unit'],axis='Y')
        w.from_list(c+2,[r[2] for r in pts],lname=s['label']+' (input current)',units='A')
        has_sd=any(r[3] is not None for r in pts)
        complete_sd=all(r[3] is not None for r in pts)
        if has_sd:
            w.from_list(c+3,[r[3] if r[3] is not None else float('nan') for r in pts],lname=s['label']+' SD',units=p['unit'],axis='E')
        idx=len(gl.plot_list())+1
        kwargs={'coly':c+1,'colx':c,'type':'y' if p['markers'] else 'l'}
        if p['errors'] and complete_sd:
            kwargs['colyerr']=c+3
        elif p['errors'] and has_sd:
            warnings.append(s['label']+': incomplete SD; error bars omitted')
        a=gl.add_plot(w,**kwargs)
        legend_indices.append(idx)
        def style(a=a,s=s):
            a.color=s['color']
            a.set_cmd('-w '+str(round(p['stroke']*750)),'-d 0')
            if p['markers']: a.symbol_size=4
        optional('Curve style '+str(i+1),style)
    gl.rescale()
    b=p['bounds']
    gl.axis('x').title='Voltage (V)'
    gl.axis('y').title='Current ('+p['unit']+')'
    gl.set_xlim(b['xmin'],b['xmax'])
    gl.set_ylim(b['ymin'],b['ymax'])
    for key,val in [('x.opposite',1),('y.opposite',1),('x.showgrids',0),('y.showgrids',0)]:
        optional(key,lambda key=key,val=val:gl.set_int(key,val))
    f=round(p['font']*.75)
    def fonts():
        g.activate()
        op.lt_exec('layer.x.label.font=font("Times New Roman"); layer.y.label.font=font("Times New Roman"); XB.font=font("Times New Roman"); YL.font=font("Times New Roman"); XB.fsize='+str(f+3)+'; YL.fsize='+str(f+3)+'; layer.x.label.fsize='+str(f)+'; layer.y.label.fsize='+str(f)+';')
    optional('Fonts',fonts)
    def legend():
        g.activate()
        lg=gl.label('Legend')
        if p['legend']=='none':
            if lg: lg.remove()
            return
        if not lg:
            op.lt_exec('legend -r;')
            lg=gl.label('Legend')
        if not lg: raise RuntimeError('Legend not available')
        lg.text='\n'.join(r'\l('+str(i)+') %('+str(i)+', @L)' for i in legend_indices)
        lg.set_int('showframe',0)
        lg.set_int('fsize',f)
        lg.set_float('x', b['xmin']+lg.get_float('dx')/2 if p['legend']=='left' else b['xmax']-lg.get_float('dx')/2)
        lg.set_float('y',b['ymax']-lg.get_float('dy')/2)
    optional('Legend',legend)
    return {'connected':True,'graph':g.name,'warnings':warnings[:20],'curves':len(p['series'])}

def install(hub):
    if getattr(hub,'_iv_overlay_installed',False): return
    old=hub.send_plot
    hub.send_plot=lambda p: send(p,hub.connect_origin) if isinstance(p,dict) and p.get('mode')=='iv_overlay' else old(p)
    old_handler=hub.Handler
    class Handler(old_handler):
        def do_GET(self):
            if self.host() and self.path.split('?',1)[0]=='/api/origin/status':
                return self.respond(200,{'connected':hub.origin_engaged,'hub_version':'1.1.2','detach_supported':True,'iv_overlay':True})
            return super().do_GET()
    hub.Handler=Handler
    hub._iv_overlay_installed=True

def self_test():
    import copy
    p={'mode':'iv_overlay','unit':'nA','series':[{'label':'Dark','color':'#444444','points':[[-1,-1,-1e-9,.1],[1,1,1e-9,.1]]},{'label':'LED','color':'#1263db','points':[[-2,-2,-2e-9,None],[2,2,2e-9,None]]}],'bounds':{'xmin':-2,'xmax':2,'ymin':-3,'ymax':3},'font':30,'stroke':3.5,'legend':'left','markers':False,'errors':True}
    assert validate(p) is p
    for field,val in [('unit','bad'),('stroke',float('nan')),('series',[]),('bounds',{'xmin':1,'xmax':0,'ymin':-1,'ymax':1})]:
        q=copy.deepcopy(p);q[field]=val
        try: validate(q)
        except ValueError: pass
        else: raise AssertionError(field)
    q=copy.deepcopy(p);q['series'][0]['label']='bad\nlabel'
    try: validate(q)
    except ValueError: pass
    else: raise AssertionError('label')
    class Mock:
        def __init__(self): self.calls=[];self.plots=[];self.name='GraphTest';self.text=''
        def __getitem__(self,i): return self
        def __getattr__(self,k):
            def f(*a,**kw):
                self.calls.append((k,a,kw))
                if k=='add_plot': self.plots.append(kw)
                if k=='plot_list': return self.plots
                if k=='get_float': return 1.0
                return self
            return f
    mock=Mock()
    out=send(p,lambda:mock)
    assert out['curves']==2 and not out['warnings']
    assert mock.plots[0]['colyerr']==3 and 'colyerr' not in mock.plots[1]
    assert mock.plots[1]['colx']==4 and mock.plots[1]['coly']==5
