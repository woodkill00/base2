#!/usr/bin/env python3
"""Reproduce the single frozen synthetic WebM fixture, never arbitrary media."""
import argparse
import hashlib
from pathlib import Path

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument('source', type=Path)
parser.add_argument('output', type=Path)
args = parser.parse_args()
if not __debug__:
 raise SystemExit('Run the fixture constructor without Python optimization')
p=args.source
if p.stat().st_size != 93156:
 raise ValueError('fixture source size mismatch')
data=p.read_bytes()
assert hashlib.sha256(data).hexdigest()=='0d4c5c8403adc9032ebe21612c8eb0d20cd4f53f2d7267f51a8b30896198396d'
def vint(buf,pos, ident=False):
 n=9-buf[pos].bit_length()
 assert 1<=n<= (4 if ident else 8) and pos+n<=len(buf)
 v=int.from_bytes(buf[pos:pos+n],'big')
 marker=1<<(7*n)
 return (v if ident else v-marker),pos+n,not ident and v==2*marker-1
def rows(buf,outer=False):
 pos=0
 while pos<len(buf):
  t,j,_=vint(buf,pos,True)
  n,k,u=vint(buf,j)
  assert not u or outer and t==0x18538067
  end=len(buf) if u else k+n
  assert k<=end<=len(buf)
  yield t,buf[pos:end],buf[k:end],u
  pos=end
top=list(rows(data,True))
seg=list(rows(top[1][2]))

def exactly(rs,t):
 return next(x for x in rs if x[0]==t) if sum(x[0]==t for x in rs)==1 else (_ for _ in ()).throw(ValueError(t))
def el(t,body):
 n=len(body)
 w=next(i for i in range(1,4) if n<(1<<(7*i))-1)
 return t.to_bytes((t.bit_length()+7)//8,'big')+(n|(1<<(7*w))).to_bytes(w,'big')+body
def packet(buf,base):
 t,j,_=vint(buf,0)
 rel=int.from_bytes(buf[j:j+2],'big',signed=True)
 abspos=base+rel
 assert t in (1,2) and j==1 and 0<=abspos<2**15 and not buf[j+2]&6
 return buf[:j]+abspos.to_bytes(2,'big',signed=True)+buf[j+2:]
def make():
 assert [r[0] for r in top]==[0x1a45dfa3,0x18538067] and top[1][3]
 assert [r[0] for r in seg]==[0x114d9b74,0xec,0x1549a966,0x1654ae6b,0x1254c367]+[0x1f43b675]*4
 info=list(rows(exactly(seg,0x1549a966)[2]))
 exactly(info,0x4489)
 kept=b''.join(r[1] for r in info if r[0]!=0x4489)
 bodies=[]
 groups=0
 for cl in (r for r in seg if r[0]==0x1f43b675):
  children=list(rows(cl[2]))
  clk=int.from_bytes(exactly(children,0xe7)[2],'big')
  for t,_raw,body,_ in children:
   if t==0xe7:
    continue
   if t==0xa3:
    bodies.append(el(t,packet(body,clk)))
   else:
    assert t==0xa0
    gs=list(rows(body))
    assert [x[0] for x in gs]==[0xa1,0x9b,0x75a2]
    bodies.append(el(t,el(0xa1,packet(gs[0][2],clk))+gs[1][1]+gs[2][1]))
    groups+=1
 assert len(bodies)==151 and groups==1
 cluster=el(0x1f43b675,el(0xe7,bytes(1))+b''.join(bodies))
 return top[0][1]+bytes.fromhex('1853806701ffffffffffffff')+el(0x1549a966,kept)+exactly(seg,0x1654ae6b)[1]+exactly(seg,0x1254c367)[1]+cluster
out=make()
assert out==make()
assert len(out)==92952
assert hashlib.sha256(out).hexdigest()=='2c3715c91dbcc88771b00770f411cf680116cc1ccc2170f8ce29f3991ee7fbe0'
with args.output.open('xb') as output:
 output.write(out)
