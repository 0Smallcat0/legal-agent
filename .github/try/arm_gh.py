# in a checkout of the page: every question through app.quick_step; model = the same 9B behind llama-server
import sys,os,json,time,urllib.request
sys.path.insert(0,'.'); Q=json.load(open(sys.argv[1],encoding='utf8')); out=sys.argv[2]
import app
from legal_agent.dialogue import cards
app.bank_mod.warm_up(); app.prepared_mod.prepared(); raw={}
class M: model_id='Qwen/Qwen3.5-9B'
def pick(p):
    b={'messages':[{'role':'user','content':p}],'temperature':.1,'max_tokens':260,'chat_template_kwargs':{'enable_thinking':False}}
    r=json.loads(urllib.request.urlopen(urllib.request.Request('http://127.0.0.1:8080/v1/chat/completions',json.dumps(b).encode(),{'Content-Type':'application/json'}),timeout=1500).read())
    raw['t']=r['choices'][0]['message']['content']; yield raw['t']
m=M(); m.pick=pick; app._SPACE_LLM=m; read=cards.pool
def pool(found,latest=''):
    c=read(found,latest); raw['pool']=[[k.situation,k.text] for k in c.values()]; raw['vec']=found.vec is not None; return c
cards.pool=pool; R={}
for i,q in Q.items():
    raw.clear(); t=time.time(); last=None
    try:
        for step in app.quick_step(q,[],app.SessionState()): last=step
        top,_,tail=last[2].partition(app._TAIL)
        R[i]=dict(q=q,top=top,tail=tail[:8000],text=last[1].last_answer,shown=last[5],raw=raw.get('t'),pool=raw.get('pool'),vec=raw.get('vec'),sec=round(time.time()-t,1))
    except Exception as e: R[i]=dict(q=q,error=repr(e)[:300])
    json.dump(R,open(out,'w',encoding='utf8'),ensure_ascii=False)
print(len(R),'errors',sum('error' in r for r in R.values()),'no embedding',sum(r.get('vec') is False for r in R.values()),'sec',sorted(r.get('sec',0) for r in R.values()),flush=True)
