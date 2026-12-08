"""Local BM25/character-ngram retrieval. No embedding endpoint or model download."""
import math
import re
import unicodedata
from collections import Counter

def tokens(text):
    return re.findall(r"\w+",unicodedata.normalize("NFKC",text).casefold())

def grams(text):
    return {w[i:i+3] for w in tokens(text) for i in range(len(w)-2)}

def rank(records,query,limit=20):
    q=set(tokens(query)); g=grams(query)
    if not q:
        return []
    docs=[Counter(tokens(r["text"]+" "+r["source"])) for r in records]
    avg=max(1,sum(sum(x.values()) for x in docs)/max(1,len(docs)))
    df={t:sum(t in x for x in docs) for t in q}
    scored=[]
    for record,doc in zip(records,docs):
        length=sum(doc.values());score=0.
        for t in q:
            f=doc[t]
            if f:
                idf=math.log(1+(len(docs)-df[t]+.5)/(df[t]+.5))
                score+=idf*(f*2.2)/(f+1.2*(.25+.75*length/avg))
        dg=grams(record["text"]+" "+record["source"])
        fuzzy=len(g & dg)/max(1,len(g))
        if score<=0 and (len(g)<3 or fuzzy<.6):
            continue
        score+=.35*fuzzy
        scored.append((score,record["at"],record["id"],record))
    return [r for _,_,_,r in sorted(scored,key=lambda x:x[:3],reverse=True)[:limit]]
