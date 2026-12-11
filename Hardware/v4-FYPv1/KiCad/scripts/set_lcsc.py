"""Set MPN / Manufacturer / LCSC fields on schematic symbols (2026-12-01: JLC Basic passives)."""
import re, glob, sys
UR="UNI-ROYAL(Uniroyal Elec)"; SAM="Samsung Electro-Mechanics"; YAG="Yageo"
P={}  # ref -> (MPN, Manufacturer, LCSC, new Value or None)
def g(refs,*v):
    for r in refs.split(','): P[r]=v
# passives -> JLC Basic (C12 has no Basic 47uF 0603: stocked Extended)
g('C1,C2','CL10A475KO8NNNC',SAM,'C19666',None)
g('C3,C4,C5,C6,C7,C14,C22','CL10A106MA8NRNC',SAM,'C96446',None)
g('C8','CL10A225KO8NNNC',SAM,'C23630',None)
g('C9,C10','CL10A105KB8NNNC',SAM,'C15849',None)
g('C11,C13,C15,C16,C17,C18,C19,C20,C21,C23','CC0603KRX7R9BB104',YAG,'C14663','100nF')
g('C12','CL10A476MQ8QRNC',SAM,'C730416',None)
g('R1','0603WAF1500T5E',UR,'C22808',None)
g('R2','0603WAF1503T5E',UR,'C22807',None)
g('R3,R8,R20','0603WAF0000T5E',UR,'C21189',None)
g('R7','0603WAF6800T5E',UR,'C23228',None)
g('R9','0603WAF470KT5E',UR,'C23164',None)
g('R10,R11','0603WAF4701T5E',UR,'C23162',None)
g('R12,R14','0603WAF330JT5E',UR,'C23140',None)
g('R13','0603WAF1003T5E',UR,'C25803',None)
g('R15,R16,R17,R18,R19','0603WAF4702T5E',UR,'C25819',None)
# everything else: unchanged MPN, LCSC number only
L={'D1':'C7519','D2':'C125098','D7':'C125098','D8':'C125098','D3':'C125099','IC1':'C7501206','IC2':'C2836813',
   'IC3':'C481886','J1':'C295747','J2':'C3020560','J3':'C114218','JS1':'C5155080','L1':'C337891','L2':'C337891',
   'MK1':'C3171810','MK2':'C3171810','MK3':'C3171810','MK4':'C3171810','SW3':'C116501','SW4':'C116501',
   'SW5':'C221660','U1':'C5291385'}
for r,c in L.items(): P[r]=(None,None,c,None)

def blocks(s):
    for m in re.finditer(r'\n\t\(symbol\n\t\t\(lib_id ', s):
        i=m.start()+1; d=0
        for j in range(i,len(s)):
            if s[j]=='(': d+=1
            elif s[j]==')':
                d-=1
                if d==0: yield i,j+1; break
def setprop(b,name,val):
    return re.sub(r'(\(property "%s" )"[^"]*"'%re.escape(name), lambda m:m.group(1)+'"%s"'%val, b, count=1)
seen=set()
for f in sorted(glob.glob('*.kicad_sch')):
    s=open(f,encoding='utf-8').read(); out=[]; last=0
    for i,j in blocks(s):
        b=s[i:j]; ref=re.search(r'\(property "Reference" "([^"]+)"',b).group(1)
        if ref in P:
            mpn,man,lcsc,val=P[ref]; seen.add(ref)
            if mpn: b=setprop(b,'MPN',mpn)
            if man: b=setprop(b,'Manufacturer',man)
            if val: b=setprop(b,'Value',val)
            if '(property "LCSC"' in b: b=setprop(b,'LCSC',lcsc)
            else:
                m=re.search(r'\n\t\t\(property "MPN" "[^"]*"\n\t\t\t\(at ([^)]*)\)(.*?\n\t\t\))',b,re.S)
                if not m: m=re.search(r'\n\t\t\(property "Description" "[^"]*"\n\t\t\t\(at ([^)]*)\)(.*?\n\t\t\))',b,re.S)
                new='\n\t\t(property "LCSC" "%s"\n\t\t\t(at %s)\n\t\t\t(effects\n\t\t\t\t(font\n\t\t\t\t\t(size 1.27 1.27)\n\t\t\t\t)\n\t\t\t\t(hide yes)\n\t\t\t)\n\t\t)'%(lcsc,m.group(1))
                b=b[:m.end()]+new+b[m.end():]
        out.append(s[last:i]); out.append(b); last=j
    out.append(s[last:]); open(f,'w',encoding='utf-8',newline='').write(''.join(out))
missing=set(P)-seen
print('updated',len(seen),'refs; missing:',sorted(missing))
