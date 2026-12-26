import json,os,subprocess,numpy as np
a,n=int(os.environ['S']),int(os.environ['OF']); T=json.load(open('/tmp/t.json',encoding='utf8')); idx=list(range(len(T)))[a::n]; idx.sort(key=lambda i:len(T[i]))
from sentence_transformers import SentenceTransformer
m=SentenceTransformer('BAAI/bge-m3'); m.max_seq_length=512
V=m.encode([T[i] for i in idx],batch_size=16,normalize_embeddings=True); np.savez('/tmp/v.npz',i=np.array(idx),v=V.astype(np.float16)); print(V.shape)
