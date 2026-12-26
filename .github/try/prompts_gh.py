import sys,json,time,urllib.request
Q=json.load(open(sys.argv[1],encoding='utf8')); R={}
for i,p in Q.items():
    t=time.time(); b={'messages':[{'role':'user','content':p}],'temperature':.1,'max_tokens':200,'chat_template_kwargs':{'enable_thinking':False}}
    try: R[i]=dict(raw=json.loads(urllib.request.urlopen(urllib.request.Request('http://127.0.0.1:8080/v1/chat/completions',json.dumps(b).encode(),{'Content-Type':'application/json'}),timeout=1500).read())['choices'][0]['message']['content'],sec=round(time.time()-t,1))
    except Exception as e: R[i]=dict(error=repr(e)[:300])
    json.dump(R,open(sys.argv[2],'w',encoding='utf8'),ensure_ascii=False)
